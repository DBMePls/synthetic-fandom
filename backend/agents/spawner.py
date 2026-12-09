from __future__ import annotations

import random
import re
import uuid
from collections.abc import Mapping, Sequence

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
    rng: random.Random | Any,
) -> tuple[list[str], list[str]]:
    if not available_platforms:
        return [], []
    if len(available_platforms) == 1:
        chosen_platforms = [available_platforms[0]]
    else:
        # ~75% single-platform locals, ~25% cross-platform bridges
        if rng.random() < 0.75:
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
) -> list[User]:
    """Generate a diverse cohort of 3-Layer Soul sim users weighted by active StorySignals."""
    if count <= 0:
        return []

    gen = rng if rng is not None else random
    active_registry = registry if registry is not None else get_registry()
    available_platforms = active_registry.list_ids()

    if count >= 3:
        wildcard_count = max(1, round(count * 0.15))
    else:
        wildcard_count = 1 if gen.random() < 0.15 else 0
    signal_count = max(0, count - wildcard_count)

    used_handles = {u.handle.lower() for u in existing_users}
    sorted_handles = sorted(used_handles)
    if len(sorted_handles) <= 60:
        sample_handles = sorted_handles
    else:
        sample_handles = sorted(gen.sample(sorted_handles, k=60))
    prefix_counts: dict[str, int] = {}
    for h in used_handles:
        root = re.split(r"[_0-9]+", h)[0]
        if len(root) >= 3:
            prefix_counts[root] = prefix_counts.get(root, 0) + 1
    overused_roots = sorted(k for k, cnt in prefix_counts.items() if cnt >= 2)[:15]
    sample_styles = [
        u.style_fingerprint
        for u in existing_users
        if u.account_role == "sim" and u.style_fingerprint.strip()
    ][:8]

    parts: list[str] = [
        f"Generate exactly {count} distinct simulated online readers for a serialized fiction work.",
        f"- {signal_count} readers should be organically attracted by the active story signals below.",
        f"- {wildcard_count} readers should be orthogonal wildcard readers who arrived unexpectedly.",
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
            "- identity_anchor: 1 concise sentence in plain everyday language capturing reading taste, media habits, and emotional/social instincts (what gets them hooked, amused, attached, stubborn, or impatient). Explicitly forbid literary-criticism metalanguage inside identity_anchor (no terms like 'narrative shortcuts', 'dramatic irony', 'pacing beats', 'thematic execution', 'character work', or 'moral simplification'). Do NOT define readers by niche technical professions, day jobs, or workplace routines, and never invent unrelated workplace jargon hooks.",
            "- style_fingerprint: 1 concise descriptor of casual modern internet writing mechanics ONLY (casing, minimal punctuation, rhythm). Explicitly FORBID assigning semicolons, em-dashes, parentheticals, polished punctuation, dense formal punctuation, tight analytical, or polite capitalization. Distribute writing mechanics realistically across the cohort: lazy all-lowercase with minimal or omitted end punctuation (~35%), clipped blunt one-liners or short casual bursts (~25%), messy run-on typing with sparse commas or trailing periods (~15%), occasional all-caps emphasis or dry deadpan brevity (~10%), and clean standard multi-sentence prose as a small minority (~15%). Never prescribe multi-clause academic essay structures or paragraph templates, and never include slang or catchphrases.",
            "- temperament: continuous floats 0.0-1.0 for stubbornness, friction, irony_shield, effort; spread widely across the cohort.",
            "- current_lenses: 0 to 3 concise, story-relevant reader focuses in plain everyday wording (character dynamics, pacing, stakes, theories, tone, casual enjoyment—NOT unrelated real-world trades or technical hobbies).",
            "- Roughly 15-20% of readers should carry an abstract recurring output habit (such as visual concepts, structural breakdowns, or transformative riffs) without rigid role labels.",
            "- Handle diversity: generate authentic anonymous internet pseudonyms—eclectic mixes of lowercase single-word or two-word handles, mundane objects or verbs, short 3-8 character tags, quirky usernames, and subtle numeric suffixes. Explicitly FORBID FirstName_LastInitial_Year, FirstName_LastName, or LinkedIn/Facebook-style real-name handle+display pairs (real-looking full names must be rare, under 10% of the cohort). Make display_name mostly minimal, playful, lowercase, single-word, or mismatched from the handle (NOT merely the handle converted into Title Case). Also avoid sci-fi, cryptography, laboratory, or technical-buzzword handle naming that biases models toward technical jargon, and avoid repeating existing handle patterns.",
        ]
    )
    if sample_handles:
        parts.append(f"Existing handles to avoid resembling: {', '.join(sample_handles)}")
    if overused_roots:
        parts.append(
            f"Overused handle name roots to avoid repeating: {', '.join(overused_roots)}"
        )
    if sample_styles:
        parts.append(
            "Sample existing style_fingerprints (explore unoccupied mechanical styles):\n"
            + "\n".join(f"  - {s}" for s in sample_styles)
        )

    result = await router.generate_structured(
        "\n".join(parts),
        response_model=_SpawnCohortResponse,
        role="structured_json",
        temperature=0.85,
        tracker=tracker,
    )
    if not result.ok or result.parsed is None:
        return []

    spawned: list[User] = []
    for spec in result.parsed.users[:count]:
        handle = _sanitize_and_deduplicate_handle(spec.handle, used_handles)
        platforms, spaces = _assign_platforms_and_spaces(
            available_platforms, default_spaces_by_platform, rng=gen
        )
        temperament = spec.temperament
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
        )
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
            activity_drive=round(spec.activity_drive, 3),
            identity_anchor=spec.identity_anchor.strip(),
            style_fingerprint=spec.style_fingerprint.strip(),
            temperament=temperament,
            reading_state=reading_state,
            current_lenses=[s.strip() for s in spec.current_lenses if s.strip()][:3],
            personal_history=[],
            active_platforms=platforms,
            active_spaces=spaces,
        )
        spawned.append(user)

    return spawned
