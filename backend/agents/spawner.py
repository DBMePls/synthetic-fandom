from __future__ import annotations

import random
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.agents.llm_router import LLMRouter, TickUsageTracker
from backend.core.dynamics import initialize_newcomer_reading_state
from backend.core.models import Project, StorySignals, User, UserTemperament
from backend.platforms.registry import CartridgeRegistry, get_registry


class _SpawnedUserSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handle: str
    display_name: str
    identity_anchor: str
    style_fingerprint: str
    temperament: UserTemperament
    current_lenses: list[str] = Field(default_factory=list, max_length=3)
    activity_drive: float = Field(default=0.5, ge=0.1, le=0.95)
    has_recurring_output_habit: bool = False


class _SpawnCohortResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    users: list[_SpawnedUserSpec]


def _sanitize_and_deduplicate_handle(raw_handle: str, used_handles: set[str]) -> str:
    cleaned = raw_handle.strip().lstrip("@")
    ascii_clean = cleaned.encode("ascii", errors="ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9_]+", "_", ascii_clean).strip("_")[:24].strip("_")
    base = slug if slug else "reader"

    candidate = base
    counter = 2
    while candidate in used_handles:
        suffix = f"_{counter}"
        candidate = f"{base[: 24 - len(suffix)]}{suffix}"
        counter += 1
    used_handles.add(candidate)
    return candidate


def _assign_platforms_and_spaces(
    available_platforms: Sequence[str],
    default_spaces_by_platform: Mapping[str, Sequence[str]],
    *,
    platform_counts: Mapping[str, int] | None = None,
    rng: random.Random | Any,
) -> tuple[list[str], list[str]]:
    if not available_platforms:
        return [], []
    if len(available_platforms) == 1:
        chosen_platforms = [available_platforms[0]]
    else:
        # ~75% single-platform locals (balanced across platforms), ~25% cross-platform bridges
        if rng.random() < 0.75:
            if platform_counts is not None:
                min_cnt = min(platform_counts.get(pid, 0) for pid in available_platforms)
                least = [
                    pid
                    for pid in available_platforms
                    if platform_counts.get(pid, 0) == min_cnt
                ]
                chosen_platforms = [rng.choice(least)]
            else:
                chosen_platforms = [rng.choice(available_platforms)]
        else:
            bridge_count = min(len(available_platforms), 2)
            chosen_platforms = sorted(rng.sample(list(available_platforms), k=bridge_count))

    spaces: list[str] = []
    for pid in chosen_platforms:
        for sid in default_spaces_by_platform.get(pid, ()):
            if sid not in spaces:
                spaces.append(sid)
    return chosen_platforms, spaces


_HANDLE_SHAPE_OPTIONS: tuple[tuple[str, float], ...] = (
    ("short 3-6 letter lowercase nickname or single clipped word (not a two-word compound)", 0.20),
    ("underscore-separated handle combining two casual parts (e.g. word_word or word_tag)", 0.20),
    ("single ordinary word + 2-4 digits (not a compound adjective+noun)", 0.18),
    ("playful phonetic or keyboard-feel lowercase handle (4-9 chars, e.g. repeated letters or clipped syllables)", 0.14),
    ("short lowercase tag with initials or single-letter prefix/suffix + digits", 0.10),
    ("dry single-word verb, sound, or abstract noun (no household-object compound)", 0.10),
    ("compact two-word lowercase handle", 0.08),
)

_MECHANICS_SLOT_OPTIONS: tuple[tuple[str, float], ...] = (
    ("casual all-lowercase with light punctuation", 0.32),
    ("direct conversational sentences with occasional short punchy remarks", 0.26),
    ("loose run-on typing with sparse commas and informal phrasing", 0.16),
    ("dry matter-of-fact tone with plain capitalization", 0.12),
    ("clean standard multi-sentence prose with normal punctuation", 0.14),
)


@dataclass(frozen=True)
class _SlotBlueprint:
    handle_shape: str
    temperament: UserTemperament
    activity_drive: float
    attention: float
    attention_posture: str
    mechanics_slot: str
    is_wildcard: bool
    has_habit: bool


def _partition_chunks(total: int, max_chunk: int = 6) -> list[int]:
    if total <= 0:
        return []
    cap = max(1, max_chunk)
    if total <= cap:
        return [total]
    n_chunks = (total + cap - 1) // cap
    base, rem = divmod(total, n_chunks)
    return [base + (1 if i < rem else 0) for i in range(n_chunks)]


def _bimodal_unit(rng: random.Random | Any) -> float:
    raw = rng.betavariate(0.65, 0.65)
    return round(max(0.05, min(0.95, raw)), 2)


def _sample_slot_blueprints(
    chunk_n: int,
    wildcard_n: int,
    *,
    rng: random.Random | Any,
) -> list[_SlotBlueprint]:
    shape_labels = [s for s, _ in _HANDLE_SHAPE_OPTIONS]
    shape_weights = [w for _, w in _HANDLE_SHAPE_OPTIONS]
    mech_labels = [m for m, _ in _MECHANICS_SLOT_OPTIONS]
    mech_weights = [w for _, w in _MECHANICS_SLOT_OPTIONS]

    wildcard_flags = [True] * min(wildcard_n, chunk_n) + [False] * max(0, chunk_n - wildcard_n)
    rng.shuffle(wildcard_flags)

    slots: list[_SlotBlueprint] = []
    for idx in range(chunk_n):
        handle_shape = rng.choices(shape_labels, weights=shape_weights, k=1)[0]
        mechanics_slot = rng.choices(mech_labels, weights=mech_weights, k=1)[0]
        temp = UserTemperament(
            stubbornness=_bimodal_unit(rng),
            friction=_bimodal_unit(rng),
            irony_shield=_bimodal_unit(rng),
            effort=_bimodal_unit(rng),
        )
        drive = round(max(0.15, min(0.92, 0.15 + 0.77 * rng.betavariate(0.8, 0.8))), 2)
        att = round(max(0.15, min(0.95, 0.15 + 0.80 * rng.betavariate(0.75, 0.75))), 2)
        if att < 0.32:
            posture = "skimmer"
        elif att < 0.68:
            posture = "casual reader"
        else:
            posture = "close detail reader"
        slots.append(
            _SlotBlueprint(
                handle_shape=handle_shape,
                temperament=temp,
                activity_drive=drive,
                attention=att,
                attention_posture=posture,
                mechanics_slot=mechanics_slot,
                is_wildcard=wildcard_flags[idx],
                has_habit=(rng.random() < 0.18),
            )
        )
    return slots


def _compute_overused_roots(used_handles: set[str]) -> list[str]:
    prefix_counts: dict[str, int] = {}
    for h in used_handles:
        root = re.split(r"[_0-9]+", h)[0]
        if len(root) >= 3:
            prefix_counts[root] = prefix_counts.get(root, 0) + 1
    return sorted(k for k, cnt in prefix_counts.items() if cnt >= 2)[:15]


async def spawn_user_cohort(
    router: LLMRouter,
    *,
    project: Project,
    signals: StorySignals,
    count: int,
    current_chapter_num: int,
    current_sim_day: int,
    checkpoint_k: int | None,
    existing_users: Sequence[User],
    default_spaces_by_platform: Mapping[str, Sequence[str]],
    registry: CartridgeRegistry | None = None,
    tracker: TickUsageTracker | None = None,
    rng: random.Random | None = None,
    chunk_size: int = 6,
) -> list[User]:
    """Generate a diverse cohort of 3-Layer Soul sim users in small orthogonal chunks."""
    if count <= 0:
        return []

    gen = rng if rng is not None else random
    active_registry = registry if registry is not None else get_registry()
    available_platforms = active_registry.list_ids()

    if count >= 3:
        total_wildcards = max(1, round(count * 0.15))
    else:
        total_wildcards = 1 if gen.random() < 0.15 else 0

    chunks = _partition_chunks(count, max_chunk=chunk_size)
    chunk_wildcards = [0] * len(chunks)
    rem_wc = total_wildcards
    c_idx = 0
    while rem_wc > 0 and chunks:
        if chunk_wildcards[c_idx] < chunks[c_idx]:
            chunk_wildcards[c_idx] += 1
            rem_wc -= 1
        c_idx = (c_idx + 1) % len(chunks)

    used_handles = {u.handle.lower() for u in existing_users}
    platform_counts: Counter[str] = Counter(
        pid
        for u in existing_users
        if u.account_role == "sim" and not u.is_dormant
        for pid in u.active_platforms
    )
    recent_styles = [
        u.style_fingerprint
        for u in existing_users
        if u.account_role == "sim" and u.style_fingerprint.strip()
    ][:8]

    spawned: list[User] = []

    for chunk_n, chunk_wc in zip(chunks, chunk_wildcards):
        signal_count = max(0, chunk_n - chunk_wc)
        slots = _sample_slot_blueprints(chunk_n, chunk_wc, rng=gen)

        sorted_handles = sorted(used_handles)
        if len(sorted_handles) <= 60:
            sample_handles = sorted_handles
        else:
            sample_handles = sorted(gen.sample(sorted_handles, k=60))
        overused_roots = _compute_overused_roots(used_handles)

        slot_lines: list[str] = []
        for idx, slot in enumerate(slots, 1):
            role_label = "orthogonal wildcard" if slot.is_wildcard else "signal-attracted"
            t = slot.temperament
            habit_label = "yes (visual/riff/breakdown habit)" if slot.has_habit else "no"
            slot_lines.append(
                f"  {idx}. role={role_label} | handle_shape={slot.handle_shape} | "
                f"temp(stub={t.stubbornness:.2f}, fric={t.friction:.2f}, irony={t.irony_shield:.2f}, effort={t.effort:.2f}) | "
                f"attention={slot.attention_posture} | mechanics={slot.mechanics_slot} | habit={habit_label}"
            )

        parts: list[str] = [
            f"Generate exactly {chunk_n} distinct simulated online readers for a serialized fiction work.",
            f"- {signal_count} readers should be organically attracted by the active story signals below.",
            f"- {chunk_wc} readers should be orthogonal wildcard readers who arrived unexpectedly.",
            "",
            "Active Story Signals:",
            f"- tone_maturity: {signals.tone_maturity}",
            f"- volatility_potential: {signals.volatility_potential}",
            f"- pacing_tempo: {signals.pacing_tempo}",
            f"- hook_categories: {', '.join(signals.hook_categories) or 'none'}",
            f"- demographic_attractors: {signals.demographic_attractors or {}}",
        ]
        if project.work_type == "fanfiction" and project.fandom_context.strip():
            parts.append(
                f"<CANON_FANDOM_CONTEXT>\n{project.fandom_context}\n</CANON_FANDOM_CONTEXT>"
            )

        parts.extend(
            [
                "",
                "Structural Persona Requirements (strictly abstract; NO fandom clichés, NO catchphrases, NO slang):",
                "- identity_anchor: 1 concise sentence in plain everyday language capturing reading taste, media habits, and emotional/social instincts matching the slot's temperament and attention posture. Do NOT define readers by niche technical professions, day jobs, or workplace routines, and avoid literary-criticism metalanguage.",
                "- style_fingerprint: 1 concise descriptor of grounded everyday internet typing mechanics matching the assigned mechanics slot (avoid semicolons, em-dashes, or polished punctuation, and NEVER lock a user into a rigid 1-note gimmick like repeating single-word ALL-CAPS tags, forced catchphrase templates, or identical sentence structures).",
                "- current_lenses: 0 to 3 concise, story-relevant reader focuses in plain everyday wording.",
                "- Handle diversity: generate authentic anonymous internet pseudonyms matching each slot's exact handle_shape. Avoid FirstName_LastInitial_Year, FirstName_LastName, or real-name pairs, and make display_name minimal, playful, lowercase, or mismatched from the handle.",
                "",
                f"Assigned orthogonal slot blueprints (generate exactly {chunk_n} users matching slots 1..{chunk_n} in order):",
                *slot_lines,
            ]
        )
        if sample_handles:
            parts.append(f"Existing handles to avoid resembling: {', '.join(sample_handles)}")
        if overused_roots:
            parts.append(
                f"Overused handle name roots to avoid repeating: {', '.join(overused_roots)}"
            )
        if recent_styles:
            parts.append(
                "Sample existing style_fingerprints (explore unoccupied mechanical styles):\n"
                + "\n".join(f"  - {s}" for s in recent_styles[:8])
            )

        result = await router.generate_structured(
            "\n".join(parts),
            response_model=_SpawnCohortResponse,
            role="structured_json",
            temperature=0.90,
            tracker=tracker,
        )
        if not result.ok or result.parsed is None:
            continue

        for spec, slot in zip(result.parsed.users[:chunk_n], slots):
            handle = _sanitize_and_deduplicate_handle(spec.handle, used_handles)
            platforms, spaces = _assign_platforms_and_spaces(
                available_platforms,
                default_spaces_by_platform,
                platform_counts=platform_counts,
                rng=gen,
            )
            for pid in platforms:
                platform_counts[pid] += 1
            temperament = slot.temperament
            if platforms and all(
                float(
                    active_registry.get(pid).temperament_modifiers.get("effort_delta", 0.0)
                )
                < 0.0
                for pid in platforms
            ):
                temperament = temperament.model_copy(
                    update={"effort": min(temperament.effort, 0.65)}
                )
            reading_state = initialize_newcomer_reading_state(
                current_chapter_num=current_chapter_num,
                checkpoint_k=checkpoint_k,
                visibility=project.dynamics.visibility,
                rng=gen,
            ).model_copy(update={"attention": slot.attention})
            style_fp = spec.style_fingerprint.strip() or slot.mechanics_slot
            if style_fp and style_fp not in recent_styles:
                recent_styles.append(style_fp)
                if len(recent_styles) > 10:
                    recent_styles = recent_styles[-10:]
            user = User(
                id=uuid.uuid4().hex,
                project_id=project.id,
                handle=handle,
                display_name=spec.display_name.strip() or handle,
                account_role="sim",
                joined_chapter=current_chapter_num,
                joined_sim_day=current_sim_day,
                is_dormant=False,
                is_mod_spaces=[],
                reputation_score=0.0,
                activity_drive=slot.activity_drive,
                identity_anchor=spec.identity_anchor.strip(),
                style_fingerprint=style_fp,
                temperament=temperament,
                reading_state=reading_state,
                current_lenses=[s.strip() for s in spec.current_lenses if s.strip()][:3],
                personal_history=[],
                active_platforms=platforms,
                active_spaces=spaces,
            )
            spawned.append(user)

    return spawned
