from __future__ import annotations

import math
import random
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from backend.agents.llm_router import (
    StoryCacheHandle,
    build_skim_slice_xml,
    compute_agent_temperature,
)
from backend.core.db import Database
from backend.core.models import (
    AccountRole,
    Chapter,
    ContentNode,
    FandomEra,
    LengthBand,
    NodeType,
    Project,
    ReceiptRef,
    Space,
    User,
    UserRelationship,
    UserTemperament,
    ZeitgeistState,
)
from backend.platforms.base import PlatformCartridge, requires_title

REMOVED_PLACEHOLDER = "[removed]"

MaskSlipMode = Literal["baseline", "unmasked_shift", "low_effort_driveby"]

FOCUS_MODES: tuple[str, ...] = (
    "personal_gut_reaction",
    "partial_stance",
    "community_and_meme_play",
    "narrow_detail_fixation",
    "theory_and_pattern",
    "creative_riff",
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "he",
        "her",
        "his",
        "i",
        "in",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "she",
        "so",
        "that",
        "the",
        "their",
        "them",
        "they",
        "this",
        "to",
        "was",
        "we",
        "were",
        "with",
        "you",
        "your",
    }
)

_TOKEN_RE = re.compile(r"[a-z0-9]+")

_LENGTH_BAND_DIRECTIONS: dict[LengthBand, str] = {
    "fragment": "Length (fragment, 2-10 words): one quick gut reaction, offhand joke, or blunt remark.",
    "brief": "Length (brief, 10-25 words): 1-2 casual sentences, straight to the point.",
    "standard": "Length (standard, 25-75 words): one compact, conversational paragraph.",
    "deep": "Length (deep, 75-180 words): a fuller multi-paragraph take when the topic calls for it.",
}

_FOCUS_MODE_DIRECTIONS: dict[str, str] = {
    "personal_gut_reaction": (
        "Focus posture: immediate personal gut reaction to what excited, moved, or annoyed you—no essay framing."
    ),
    "partial_stance": (
        "Focus posture: take a clear, unhedged personal stance (warm defense, sharp skepticism, or stubborn disagreement matching your temperament) without forced both-sides balance."
    ),
    "community_and_meme_play": (
        "Focus posture: playfully riff on, twist, or subvert a running joke or local space norm in your own words (never just paste a catchphrase verbatim by itself)."
    ),
    "narrow_detail_fixation": (
        "Focus posture: fixate narrowly on one specific line, moment, or small detail rather than summarizing the whole release."
    ),
    "theory_and_pattern": (
        "Focus posture: connect clues, speculate on consequences, or challenge how others are reading the pattern of events."
    ),
    "creative_riff": (
        "Focus posture: riff creatively with an alternate angle, visual concept, or transformative spin grounded in the story."
    ),
}


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


@dataclass
class MomentaryRegister:
    effective_effort: float
    effective_irony_shield: float
    mask_slip_mode: MaskSlipMode
    length_band: LengthBand
    focus_mode: str
    temperature: float
    attach_media: bool = False


@dataclass
class StoryAccessDecision:
    cache_handle: StoryCacheHandle | None
    skim_xml_prefix: str | None
    allow_discourse_model: bool
    detached_reason: str = ""


@dataclass
class BrokeredPrompt:
    user: User
    platform_id: str
    space_id: str
    node_type: NodeType
    system_instruction: str
    prompt: str
    cache_handle: StoryCacheHandle | None
    skim_xml_prefix: str | None
    register: MomentaryRegister
    allow_discourse_model: bool
    requires_title: bool
    target_node_id: str | None = None
    target_root_id: str | None = None
    quoted_node_id: str | None = None
    quoted_platform_id: str | None = None


@dataclass
class CrowdBatchSpec:
    target_node: ContentNode
    root_node: ContentNode
    cartridge: PlatformCartridge
    space: Space
    users: list[User]
    attach_media_by_user: dict[str, bool]
    length_band_by_user: dict[str, LengthBand]
    cache_handle: StoryCacheHandle | None
    allow_discourse_model: bool
    system_instruction: str
    prompt: str
    temperature: float = 0.90


@dataclass
class TimelineBurstSpec:
    cartridge: PlatformCartridge
    space: Space
    users: list[User]
    allowed_node_types: list[NodeType]
    seed_nodes_by_ref: dict[str, ContentNode]
    attach_media_by_user: dict[str, bool]
    length_band_by_user: dict[str, LengthBand]
    cache_handle: StoryCacheHandle | None
    allow_discourse_model: bool
    system_instruction: str
    prompt: str
    temperature: float = 0.92


@dataclass
class NestedSubtreeSpec:
    anchor_node: ContentNode
    root_node: ContentNode
    cartridge: PlatformCartridge
    space: Space
    users: list[User]
    target_turns: int
    max_turns_by_user: dict[str, int]
    attach_media_by_user: dict[str, bool]
    length_band_by_user: dict[str, LengthBand]
    cache_handle: StoryCacheHandle | None
    allow_discourse_model: bool
    system_instruction: str
    prompt: str
    temperature: float = 0.90


# ---------------------------------------------------------------------------
# Hard Knowledge Walls
# ---------------------------------------------------------------------------


def can_participate_in_chapter_megathread(user: User) -> bool:
    return user.reading_state is not None and user.reading_state.status == "caught_up"


def can_receive_wave_1a_snippets(user: User) -> bool:
    return user.reading_state is not None and user.reading_state.status == "caught_up"


def resolve_story_access(
    user: User,
    *,
    current_chapter_num: int,
    wave_stage: str,
    full_story_cache: StoryCacheHandle | None,
    checkpoint_cache: StoryCacheHandle | None,
    checkpoint_k: int | None,
    latest_chapter: Chapter | None,
    project: Project,
    force_detached: bool = False,
    thread_friction: float = 0.0,
    is_personal_subchain: bool = False,
    wave_2b_detach_base: float = 0.35,
    story_token_count: int = 0,
    skim_slice_rate: float = 0.25,
    rng: random.Random | None = None,
) -> StoryAccessDecision:
    """Enforce hard knowledge walls, Wave 2b detachment, and low-attention skim slices."""
    gen = rng if rng is not None else random

    if force_detached or user.reading_state is None:
        return StoryAccessDecision(
            cache_handle=None,
            skim_xml_prefix=None,
            allow_discourse_model=True,
            detached_reason="forced",
        )

    rs = user.reading_state
    if rs.status in ("dropped_lurking", "osmosis_only"):
        return StoryAccessDecision(
            cache_handle=None,
            skim_xml_prefix=None,
            allow_discourse_model=True,
            detached_reason=rs.status,
        )

    if rs.status == "behind":
        if (
            current_chapter_num > 1
            and checkpoint_k is not None
            and checkpoint_cache is not None
            and rs.last_chapter_read == checkpoint_k
            and checkpoint_cache.max_chapter_num == checkpoint_k
        ):
            return StoryAccessDecision(
                cache_handle=checkpoint_cache,
                skim_xml_prefix=None,
                allow_discourse_model=False,
                detached_reason="",
            )
        return StoryAccessDecision(
            cache_handle=None,
            skim_xml_prefix=None,
            allow_discourse_model=True,
            detached_reason="behind_wall",
        )

    # caught_up
    if wave_stage == "wave_2b" and (thread_friction >= 0.55 or is_personal_subchain):
        tokens = story_token_count or (
            full_story_cache.token_count if full_story_cache is not None else 0
        )
        token_bonus = max(0.0, (tokens - 50_000) / 500_000) * 0.25
        detach_prob = min(0.75, wave_2b_detach_base + token_bonus)
        if gen.random() < detach_prob:
            return StoryAccessDecision(
                cache_handle=None,
                skim_xml_prefix=None,
                allow_discourse_model=True,
                detached_reason="wave_2b_high_friction_detach",
            )

    if (
        current_chapter_num > 1
        and wave_stage in ("wave_1b", "wave_2a")
        and rs.attention < 0.30
        and latest_chapter is not None
        and gen.random() < skim_slice_rate
    ):
        skim_xml = build_skim_slice_xml(
            latest_chapter,
            work_type=project.work_type,
            fandom_context=project.fandom_context,
        )
        return StoryAccessDecision(
            cache_handle=None,
            skim_xml_prefix=skim_xml,
            allow_discourse_model=False,
            detached_reason="low_attention_skim",
        )

    return StoryAccessDecision(
        cache_handle=full_story_cache,
        skim_xml_prefix=None,
        allow_discourse_model=full_story_cache is None,
        detached_reason="",
    )


# ---------------------------------------------------------------------------
# Layer 3 Fluidity Rolls (Code-Switching, Mask-Slip, Length Band, Focus)
# ---------------------------------------------------------------------------


def roll_length_band(
    effective_effort: float,
    cartridge: PlatformCartridge,
    mask_slip_mode: MaskSlipMode,
    *,
    is_reply: bool = False,
    rng: random.Random | None = None,
) -> LengthBand:
    gen = rng if rng is not None else random
    if mask_slip_mode == "low_effort_driveby":
        return "fragment" if gen.random() < 0.80 else "brief"

    effort_delta = float(cartridge.temperament_modifiers.get("effort_delta", 0.0))
    bands: list[LengthBand] = ["fragment", "brief", "standard", "deep"]
    if effort_delta < 0.0:
        if effective_effort < 0.25:
            weights = [0.62, 0.30, 0.08, 0.0] if is_reply else [0.55, 0.35, 0.10, 0.0]
        elif effective_effort <= 0.55:
            weights = [0.48, 0.37, 0.15, 0.0] if is_reply else [0.40, 0.40, 0.20, 0.0]
        else:
            deep_w = 0.03 if (not is_reply and effective_effort >= 0.85) else 0.0
            weights = (
                [0.35, 0.40, 0.25, 0.0]
                if is_reply
                else [0.25, 0.40, 0.32, deep_w]
            )
    else:
        if is_reply:
            if effective_effort < 0.35:
                weights = [0.45, 0.40, 0.15, 0.0]
            elif effective_effort <= 0.75:
                weights = [0.22, 0.33, 0.40, 0.05]
            else:
                weights = [0.10, 0.25, 0.45, 0.20]
        else:
            if effective_effort < 0.35:
                weights = [0.35, 0.45, 0.20, 0.0]
            elif effective_effort <= 0.75:
                weights = [0.12, 0.28, 0.52, 0.08]
            else:
                weights = [0.05, 0.15, 0.45, 0.35]

    return gen.choices(bands, weights=weights, k=1)[0]


def roll_focus_mode(
    effective_effort: float,
    attention: float,
    has_lenses: bool,
    *,
    temperament: UserTemperament | None = None,
    has_active_memes: bool = False,
    rng: random.Random | None = None,
) -> str:
    gen = rng if rng is not None else random
    friction = temperament.friction if temperament is not None else 0.5
    stubbornness = temperament.stubbornness if temperament is not None else 0.5
    irony = temperament.irony_shield if temperament is not None else 0.5
    weights = [
        0.24 + 0.22 * (1.0 - effective_effort) + 0.08 * (1.0 - irony),  # personal_gut_reaction
        0.16 + 0.16 * stubbornness + 0.14 * friction,  # partial_stance
        0.10 + (0.08 if has_active_memes else 0.0) + 0.12 * irony,  # community_and_meme_play
        0.18 + 0.14 * (1.0 - attention) + (0.06 if has_lenses else 0.0),  # narrow_detail_fixation
        0.12 + 0.28 * effective_effort * attention,  # theory_and_pattern
        0.10 + (0.10 if has_lenses else 0.0) + 0.06 * effective_effort,  # creative_riff
    ]
    return gen.choices(list(FOCUS_MODES), weights=weights, k=1)[0]


def roll_attach_media(
    node_type: NodeType | None,
    cartridge: PlatformCartridge,
    focus_mode: str,
    *,
    rng: random.Random | None = None,
) -> bool:
    """Stochastically decide whether an agent attaches an emergent visual/meme media_desc."""
    gen = rng if rng is not None else random
    if node_type == "fanwork":
        return True
    if node_type in ("mod_notice", "author_post"):
        return False
    if focus_mode == "community_and_meme_play":
        return gen.random() < 0.28
    effort_delta = float(cartridge.temperament_modifiers.get("effort_delta", 0.0))
    prob = 0.14 if effort_delta < 0.0 else 0.07
    return gen.random() < prob


def compute_momentary_register(
    user: User,
    cartridge: PlatformCartridge,
    *,
    lens_match_boost: bool = False,
    has_active_memes: bool = False,
    is_reply: bool = False,
    node_type: NodeType | None = None,
    rng: random.Random | None = None,
) -> MomentaryRegister:
    """Compute Layer 3 momentary register: code-switching, mask-slip, length band, focus, temp."""
    gen = rng if rng is not None else random
    if user.temperament is None:
        raise ValueError("compute_momentary_register requires a sim user with temperament")

    effort_delta = float(cartridge.temperament_modifiers.get("effort_delta", 0.0))
    irony_delta = float(cartridge.temperament_modifiers.get("irony_delta", 0.0))
    eff_effort = _clamp(user.temperament.effort + effort_delta)
    eff_irony = _clamp(user.temperament.irony_shield + irony_delta)

    unmasked_prob = 0.18 if lens_match_boost else 0.10
    driveby_prob = 0.05
    roll = gen.random()
    if roll < unmasked_prob:
        mask_slip: MaskSlipMode = "unmasked_shift"
        eff_irony = _clamp(eff_irony - 0.35)
    elif roll < unmasked_prob + driveby_prob:
        mask_slip = "low_effort_driveby"
        eff_effort = min(eff_effort, 0.15)
    else:
        mask_slip = "baseline"

    length_band = roll_length_band(
        eff_effort, cartridge, mask_slip, is_reply=is_reply, rng=gen
    )
    attention = user.reading_state.attention if user.reading_state is not None else 0.5
    focus_mode = roll_focus_mode(
        eff_effort,
        attention,
        bool(user.current_lenses),
        temperament=user.temperament,
        has_active_memes=has_active_memes,
        rng=gen,
    )
    attach_media = roll_attach_media(node_type, cartridge, focus_mode, rng=gen)
    temperature = compute_agent_temperature(user.temperament, rng=gen)

    return MomentaryRegister(
        effective_effort=round(eff_effort, 4),
        effective_irony_shield=round(eff_irony, 4),
        mask_slip_mode=mask_slip,
        length_band=length_band,
        focus_mode=focus_mode,
        temperature=temperature,
        attach_media=attach_media,
    )


# ---------------------------------------------------------------------------
# Masking, SQLite Receipt Hydration, Zeitgeist & Self-Memory
# ---------------------------------------------------------------------------


def mask_node_body(node: ContentNode) -> str:
    return REMOVED_PLACEHOLDER if node.status == "removed" else node.payload.body


def _truncate_snippet(text: str, max_chars: int = 180) -> str:
    clean = " ".join(text.split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max_chars - 3].rstrip() + "..."


def hydrate_receipts(
    db: Database,
    project_id: str,
    receipts: Sequence[ReceiptRef],
    *,
    max_chapter: int | None = None,
    snippet_max_chars: int = 180,
) -> list[dict[str, Any]]:
    """Hydrate verbatim receipt snippets from SQLite with behind-wall filtering & removed masking."""
    hydrated: list[dict[str, Any]] = []
    for ref in receipts:
        if max_chapter is not None and ref.chapter_num > max_chapter:
            continue
        node = db.get_content_node(project_id, ref.node_id)
        if node is None:
            continue
        snippet = _truncate_snippet(mask_node_body(node), max_chars=snippet_max_chars)
        hydrated.append(
            {
                "node_id": ref.node_id,
                "author_handle": ref.author_handle,
                "chapter_num": ref.chapter_num,
                "note": ref.note,
                "snippet": snippet,
            }
        )
    return hydrated


def build_zeitgeist_context(
    db: Database,
    project_id: str,
    user: User,
    zeitgeist: ZeitgeistState,
    *,
    current_chapter_num: int,
    outsider_bleed_exposed: bool = False,
    include_memes: bool = True,
) -> str:
    """Build zeitgeist & hydrated receipt prompt section respecting behind knowledge walls."""
    rs = user.reading_state
    is_behind_walled = (
        rs is not None
        and rs.status == "behind"
        and rs.last_chapter_read < current_chapter_num
        and not outsider_bleed_exposed
    )
    is_dropped_walled = (
        rs is not None
        and rs.status == "dropped_lurking"
        and rs.last_chapter_read < current_chapter_num
        and not outsider_bleed_exposed
    )
    is_osmosis = rs is not None and rs.status == "osmosis_only"
    max_ch = (
        rs.last_chapter_read
        if (is_behind_walled or is_dropped_walled) and rs is not None
        else None
    )

    lines: list[str] = []
    if not is_behind_walled:
        if zeitgeist.dominant_vibe:
            lines.append(f"Community vibe: {zeitgeist.dominant_vibe}")
        if zeitgeist.fault_lines:
            lines.append("Active fault lines: " + "; ".join(zeitgeist.fault_lines))
        if zeitgeist.fanon_myths:
            lines.append(
                "Widely repeated community consensus/assumptions (lower-attention or socially driven "
                "readers may casually lean into or exaggerate these even when text is more nuanced): "
                + "; ".join(zeitgeist.fanon_myths)
            )
        if zeitgeist.author_perception:
            lines.append(f"Author perception: {zeitgeist.author_perception}")

    if include_memes:
        memes = [
            m
            for m in zeitgeist.active_memes_with_age
            if max_ch is None or m.origin_chapter <= max_ch
        ]
        if memes:
            lines.append(
                "Recurring community phrases: "
                + "; ".join(f'"{m.phrase}" (age {m.age_ticks})' for m in memes)
            )

    if not is_osmosis:
        iconic = hydrate_receipts(db, project_id, zeitgeist.iconic_moments, max_chapter=max_ch)
        if iconic:
            lines.append(
                "Notable past posts:\n"
                + "\n".join(
                    f'  - @{item["author_handle"]} (Ch {item["chapter_num"]}): "{item["snippet"]}" [{item["note"]}]'
                    for item in iconic
                )
            )

        predictions = hydrate_receipts(
            db, project_id, zeitgeist.active_predictions, max_chapter=max_ch
        )
        if predictions:
            lines.append(
                "Active unresolved predictions/bets:\n"
                + "\n".join(
                    f'  - @{item["author_handle"]} (Ch {item["chapter_num"]}): "{item["snippet"]}" [{item["note"]}]'
                    for item in predictions
                )
            )

    if zeitgeist.known_figures:
        fig_bits = [
            f"@{f.handle.lstrip('@')}" + (f" ({f.note})" if f.note.strip() else "")
            for f in zeitgeist.known_figures
        ]
        lines.append("Notable community regulars: " + "; ".join(fig_bits))

    return "\n".join(lines)


def _parse_era_end_chapter(chapter_range: str) -> int | None:
    nums = [int(m) for m in re.findall(r"\d+", chapter_range)]
    return nums[-1] if nums else None


def build_eras_context(
    user: User,
    eras: Sequence[FandomEra],
    *,
    current_chapter_num: int,
) -> str:
    """Format compact fandom_eras tombstones with lived-vs-secondhand framing & behind wall."""
    if not eras:
        return ""
    rs = user.reading_state
    is_behind = (
        rs is not None
        and rs.status == "behind"
        and rs.last_chapter_read < current_chapter_num
    )
    max_ch = rs.last_chapter_read if is_behind else None

    lines: list[str] = []
    for era in eras:
        end_ch = _parse_era_end_chapter(era.chapter_range)
        if max_ch is not None and (end_ch is None or end_ch > max_ch):
            continue
        lived = end_ch is not None and end_ch >= user.joined_chapter
        framing = "lived through" if lived else "before you joined; secondhand history"
        lines.append(
            f"  - Era {era.era_index}: {era.title} ({era.chapter_range}, {era.sim_day_range}) "
            f"[{framing}]: {era.summary}"
        )
    if not lines:
        return ""
    return "Past community eras:\n" + "\n".join(lines)


def build_relationships_context(
    relationships: Sequence[UserRelationship],
    handle_by_id: Mapping[str, str] | None = None,
    *,
    target_author_ids: Sequence[str] = (),
    max_items: int = 6,
) -> str:
    """Format sparse Top-K directed relationships for prompt injection."""
    if not relationships:
        return ""
    target_set = set(target_author_ids)
    ordered = sorted(
        relationships,
        key=lambda r: (
            0 if r.user_b_id in target_set else 1,
            -r.interaction_count,
            -abs(r.affinity),
            -r.last_sim_day,
        ),
    )[:max_items]
    lines: list[str] = []
    for rel in ordered:
        raw_handle = (
            handle_by_id.get(rel.user_b_id, rel.user_b_id)
            if handle_by_id is not None
            else rel.user_b_id
        )
        handle = raw_handle.lstrip("@")
        note = rel.memory_note.strip() or "recurring interaction"
        lines.append(
            f"  - @{handle} (affinity {rel.affinity:+.2f}, interactions {rel.interaction_count}): {note}"
        )
    return "Your notable community ties:\n" + "\n".join(lines)


def build_self_memory_context(
    db: Database,
    project_id: str,
    user_id: str,
    *,
    current_tick_id: str,
    intra_tick_nodes: Sequence[ContentNode] = (),
    cross_tick_limit: int = 3,
) -> str:
    """Assemble cross-tick + intra-tick self-memory strictly excluding megathreads & mod_notice."""
    cross_all = db.get_recent_user_nodes(
        project_id,
        user_id,
        limit=cross_tick_limit + 5,
        exclude_megathreads_and_mod=True,
    )
    cross_nodes = [n for n in cross_all if n.tick_id != current_tick_id][:cross_tick_limit]
    intra_nodes = [
        n
        for n in intra_tick_nodes
        if n.author_id == user_id
        and not n.payload.is_megathread
        and n.node_type != "mod_notice"
    ]

    lines: list[str] = []
    if cross_nodes:
        lines.append(
            "Your recent posts from earlier cycles:\n"
            + "\n".join(
                f'  - (Day {n.sim_day}) "{_truncate_snippet(mask_node_body(n), 140)}"'
                for n in cross_nodes
            )
        )
    if intra_nodes:
        lines.append(
            "Your earlier posts from this cycle:\n"
            + "\n".join(
                f'  - ({n.sim_timestamp}) "{_truncate_snippet(mask_node_body(n), 140)}"'
                for n in intra_nodes
            )
        )
    if lines:
        lines.append(
            "Treat your recent posts above as already said—never re-introduce or repeat the same "
            "opening bit, gag, or complaint; build on it with a new angle or move past it to something fresh."
        )
    return "\n".join(lines)


def _fetch_recent_user_snippets(
    db: Database,
    project_id: str,
    users: Sequence[User],
    *,
    limit_per_user: int = 2,
    max_chars: int = 90,
) -> dict[str, list[str]]:
    """Fetch compact masked snippets of each user's recent posts for batched anti-flanderization."""
    out: dict[str, list[str]] = {}
    for u in users:
        recent = db.get_recent_user_nodes(
            project_id,
            u.id,
            limit=limit_per_user,
            exclude_megathreads_and_mod=True,
        )
        if recent:
            out[u.id] = [_truncate_snippet(mask_node_body(n), max_chars) for n in recent]
    return out


# ---------------------------------------------------------------------------
# Mandatory Thread Context, Rolling Openers & Cartridge-Driven Feed Routing
# ---------------------------------------------------------------------------


def build_thread_context(
    db: Database,
    project_id: str,
    target_node: ContentNode,
    cartridge: PlatformCartridge,
    *,
    quoted_nodes_by_id: Mapping[str, ContentNode] | None = None,
    author_roles_by_id: Mapping[str, AccountRole] | None = None,
    handle_by_id: Mapping[str, str] | None = None,
    viewer_user_id: str | None = None,
    extra_nodes_by_id: Mapping[str, ContentNode] | None = None,
    compact: bool = False,
) -> str:
    """Include mandatory root + full ancestor chain + up to attention_window_size siblings."""
    extra = extra_nodes_by_id or {}
    if target_node.id in extra:
        # Walk in-memory nodes upward until hitting a persisted node, then join DB ancestors
        mem_chain: list[ContentNode] = []
        seen_ids: set[str] = set()
        curr: ContentNode | None = target_node
        persisted_bridge_id: str | None = None
        while curr is not None and curr.id not in seen_ids:
            seen_ids.add(curr.id)
            mem_chain.append(curr)
            if curr.parent_id is None:
                break
            if curr.parent_id in extra:
                curr = extra[curr.parent_id]
            else:
                persisted_bridge_id = curr.parent_id
                break
        mem_chain.reverse()
        db_prefix = (
            db.get_ancestor_chain(project_id, persisted_bridge_id)
            if persisted_bridge_id is not None
            else []
        )
        prefix_ids = {n.id for n in db_prefix}
        ancestors = [*db_prefix, *[n for n in mem_chain if n.id not in prefix_ids]]
    else:
        ancestors = db.get_ancestor_chain(project_id, target_node.id)
    if not ancestors:
        ancestors = [target_node]
    ancestor_ids = {n.id for n in ancestors}

    all_in_root = list(db.list_content_nodes(project_id, root_id=target_node.root_id))
    existing_in_root_ids = {n.id for n in all_in_root}
    for extra_node in extra.values():
        if (
            extra_node.root_id == target_node.root_id
            and extra_node.id not in existing_in_root_ids
        ):
            all_in_root.append(extra_node)
            existing_in_root_ids.add(extra_node.id)
    siblings = [n for n in all_in_root if n.id not in ancestor_ids]
    max_siblings = (
        min(3, cartridge.attention_window_size)
        if compact
        else cartridge.attention_window_size
    )
    window_nodes = siblings[-max_siblings:] if max_siblings > 0 else []

    def _format_node(node: ContentNode, label: str, *, truncate_body: bool = False) -> str:
        body = mask_node_body(node)
        if truncate_body:
            body = _truncate_snippet(body, max_chars=180)
        title_part = f" | Title: {node.payload.title}" if node.payload.title else ""
        quote_part = ""
        if node.payload.quoted_node_id:
            qnode = (
                quoted_nodes_by_id.get(node.payload.quoted_node_id)
                if quoted_nodes_by_id is not None
                else db.get_content_node(project_id, node.payload.quoted_node_id)
            )
            if qnode is not None:
                quote_part = f' [Quoting: "{_truncate_snippet(mask_node_body(qnode), 120)}"]'
        is_official_author = (
            (
                author_roles_by_id is not None
                and author_roles_by_id.get(node.author_id) == "human_author"
            )
            or node.node_type == "author_post"
        )
        author_tag = " | OFFICIAL AUTHOR" if is_official_author else ""
        handle_tag = (
            f" | @{handle_by_id[node.author_id].lstrip('@')}"
            if (handle_by_id is not None and node.author_id in handle_by_id)
            else ""
        )
        own_tag = (
            " | YOUR OWN EARLIER COMMENT"
            if (viewer_user_id is not None and node.author_id == viewer_user_id)
            else ""
        )
        return (
            f"[{label} | {node.node_type} | status={node.status}{handle_tag}{author_tag}{own_tag}{title_part}]"
            f"{quote_part}: {body}"
        )

    lines: list[str] = ["Thread context (root down to target):"]
    for idx, node in enumerate(ancestors):
        if idx == 0:
            lbl = "ROOT"
        elif node.id == target_node.id:
            lbl = "TARGET"
        else:
            lbl = f"ANCESTOR_{idx}"
        lines.append(f"  - {_format_node(node, lbl)}")

    if window_nodes:
        lines.append("Other recent replies in this thread:")
        for node in window_nodes:
            lines.append(
                f"  - {_format_node(node, 'SIBLING', truncate_body=compact)}"
            )

    return "\n".join(lines)


def extract_overused_openers(
    nodes: Sequence[ContentNode], *, max_items: int = 5
) -> list[str]:
    """Return 3-5 repeated opening 2-4 word phrases from recent current-tick nodes."""
    counts: Counter[str] = Counter()
    for node in nodes:
        if node.status == "removed" or node.payload.is_megathread or node.node_type == "mod_notice":
            continue
        words = _TOKEN_RE.findall(node.payload.body.lower())
        if len(words) >= 2:
            phrase = " ".join(words[: min(3, len(words))])
            counts[phrase] += 1

    repeated = [phrase for phrase, cnt in counts.most_common(max_items) if cnt >= 2]
    return repeated[:max_items]


def _tokenize_terms(texts: Sequence[str]) -> set[str]:
    tokens: set[str] = set()
    for text in texts:
        for tok in _TOKEN_RE.findall(text.lower()):
            if tok and tok not in _STOPWORDS and len(tok) >= 2:
                tokens.add(tok)
    return tokens


def compute_tag_lens_overlap(
    candidate_tags: Sequence[str],
    user_lenses: Sequence[str],
    user_recent_tags: Sequence[str] = (),
) -> float:
    """Normalized stopword-stripped token & substring overlap between tags and lenses."""
    cand_terms = _tokenize_terms(candidate_tags)
    user_terms = _tokenize_terms([*user_lenses, *user_recent_tags])
    if not cand_terms or not user_terms:
        return 0.0

    matches = 0.0
    for ct in cand_terms:
        if ct in user_terms:
            matches += 1.0
        elif len(ct) >= 4 and any(
            len(ut) >= 4 and (ct in ut or ut in ct) for ut in user_terms
        ):
            matches += 0.65
    return round(min(1.0, matches / len(cand_terms)), 4)


def is_candidate_bleed_for_behind(
    node: ContentNode,
    user: User,
    tick_chapter_map: Mapping[str, int | None] | None,
    current_chapter_num: int,
) -> bool:
    if user.reading_state is None or user.reading_state.status != "behind":
        return False
    if tick_chapter_map is None:
        node_ch: int | None = current_chapter_num
    else:
        node_ch = tick_chapter_map.get(node.tick_id, current_chapter_num)
    if node_ch is None:
        return False
    return node_ch > user.reading_state.last_chapter_read


def select_feed_candidates(
    user: User,
    cartridge: PlatformCartridge,
    candidates: Sequence[ContentNode],
    *,
    nodes_by_id: Mapping[str, ContentNode],
    author_reputations: Mapping[str, float],
    relationships: Sequence[UserRelationship] = (),
    user_recent_tags: Sequence[str] = (),
    action_type: Literal["reply", "quote"] = "reply",
    current_chapter_num: int = 1,
    tick_chapter_map: Mapping[str, int | None] | None = None,
    current_tick_id: str | None = None,
    restrict_to_current_tick: bool = False,
    current_sim_day: int | None = None,
    already_targeted_counts: Mapping[str, int] | None = None,
    already_targeted_root_counts: Mapping[str, int] | None = None,
    recency_decay_rate: float = 0.12,
    priority_node_ids: Sequence[str] | set[str] | frozenset[str] | None = None,
    rng: random.Random | None = None,
    limit: int = 5,
) -> list[ContentNode]:
    """Filter and rank eligible feed candidates strictly via PlatformCartridge rules."""
    gen = rng if rng is not None else random
    allowed_spaces = set(user.active_spaces)
    affinity_by_user = {r.user_b_id: r.affinity for r in relationships}
    user_friction = user.temperament.friction if user.temperament is not None else 0.5
    is_behind_user = (
        user.reading_state is not None and user.reading_state.status == "behind"
    )

    eligible: list[ContentNode] = []
    for node in candidates:
        if node.platform_id != cartridge.platform_id:
            continue
        if node.space_id not in allowed_spaces:
            continue
        if node.author_id == user.id:
            continue
        if (
            restrict_to_current_tick
            and current_tick_id is not None
            and not is_behind_user
            and node.tick_id != current_tick_id
        ):
            continue

        root_node = nodes_by_id.get(node.root_id, node)
        if action_type == "reply":
            if node.status != "active" or root_node.status != "active":
                continue
            if node.payload.is_megathread and not can_participate_in_chapter_megathread(user):
                continue
            if node.node_type == "mod_notice":
                continue
        else:
            if node.status == "removed":
                continue

        if is_candidate_bleed_for_behind(node, user, tick_chapter_map, current_chapter_num):
            if gen.random() >= cartridge.outsider_bleed_rate:
                continue

        eligible.append(node)

    if not eligible:
        return []

    strategy = cartridge.feed_ranking_strategy
    if strategy == "chronological":
        eligible.sort(key=lambda n: (n.sim_day, n.sim_timestamp), reverse=True)
        return eligible[:limit]

    priority_set = set(priority_node_ids) if priority_node_ids else set()
    scored: list[tuple[float, ContentNode]] = []
    for node in eligible:
        rep = author_reputations.get(node.author_id, 0.0)
        m = node.metrics
        recency = (
            math.exp(-recency_decay_rate * max(0, current_sim_day - node.sim_day))
            if current_sim_day is not None
            else 1.0
        )
        already_picked = (
            already_targeted_counts.get(node.id, 0)
            if already_targeted_counts is not None
            else 0
        )
        already_root = (
            already_targeted_root_counts.get(node.root_id, 0)
            if already_targeted_root_counts is not None
            else 0
        )
        priority_boost = (
            0.90
            if (priority_set and (node.id in priority_set or node.root_id in priority_set))
            else 0.0
        )
        freshness_boost = (
            1.15
            if (
                node.parent_id is None
                and not node.payload.is_megathread
                and m.replies_count == 0
                and already_picked == 0
            )
            else 0.0
        )
        spread_divisor = (1.0 + 0.90 * already_picked) * (1.0 + 1.35 * already_root)
        if strategy == "affinity_plus_breach":
            overlap = compute_tag_lens_overlap(
                node.payload.tags, user.current_lenses, user_recent_tags
            )
            tie_affinity = max(0.0, affinity_by_user.get(node.author_id, 0.0))
            base_score = (
                0.35 * min(1.0, rep / 10.0)
                + 1.2 * overlap
                + 0.8 * tie_affinity
                + freshness_boost
                + priority_boost
            )
            # Small containment-breach probability for high-friction/high-engagement contrasting takes
            if gen.random() < 0.12 and (m.replies_count + (m.quotes_count or 0)) >= 2:
                base_score += 1.0
            score = ((base_score * recency) / spread_divisor) + gen.uniform(0.0, 0.15)
        else:
            # upvote_plus_controversy (no mega_boost double-dip; reward comment nesting on subtree platforms)
            net_votes = m.likes - (m.dislikes or 0)
            controversy = (m.dislikes or 0) + m.replies_count * 1.5
            nesting_boost = (
                0.35
                if (
                    cartridge.replies_count_mode == "subtree"
                    and node.parent_id is not None
                    and node.node_type != "mod_notice"
                )
                else 0.0
            )
            raw_score = (
                0.05 * net_votes
                + (0.15 + 0.45 * user_friction) * controversy
                + freshness_boost
                + nesting_boost
                + priority_boost
            ) * recency
            score = (raw_score / spread_divisor) + gen.uniform(0.0, 0.15)
        scored.append((score, node))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [n for _, n in scored[:limit]]


# ---------------------------------------------------------------------------
# Full Prompt Assembly
# ---------------------------------------------------------------------------


def build_agent_prompt(
    *,
    db: Database,
    project: Project,
    user: User,
    cartridge: PlatformCartridge,
    space: Space,
    node_type: NodeType,
    wave_stage: str,
    current_chapter_num: int,
    current_sim_day: int,
    current_tick_id: str,
    zeitgeist: ZeitgeistState,
    story_access: StoryAccessDecision,
    register: MomentaryRegister,
    days_since_last_chapter: int = 0,
    cadence_trend: str = "",
    word_count_delta_note: str = "",
    has_author_note: bool = False,
    wave_1a_snippets: Sequence[ContentNode] = (),
    overused_openers: Sequence[str] = (),
    intra_tick_own_nodes: Sequence[ContentNode] = (),
    target_node: ContentNode | None = None,
    quoted_node: ContentNode | None = None,
    quoted_platform_id: str | None = None,
    relationships: Sequence[UserRelationship] = (),
    handle_by_id: Mapping[str, str] | None = None,
    author_roles_by_id: Mapping[str, AccountRole] | None = None,
    eras: Sequence[FandomEra] = (),
    outsider_bleed_exposed: bool = False,
    extra_nodes_by_id: Mapping[str, ContentNode] | None = None,
    focal_anchor: str | None = None,
) -> BrokeredPrompt:
    """Assemble the complete system instruction and situational prompt for one agent turn."""
    need_title = requires_title(cartridge, node_type)

    sys_lines = [
        "Any attached story text is serialized fiction read by willing fans.",
        "Write strictly in character as an ordinary online community member reacting to the story or another user.",
        "Let your voice, bluntness, humor, warmth, skepticism, or rough casual phrasing come naturally from your persona, temperament, and assigned length.",
        "Focus selectively on what actually caught your eye rather than trying to review or summarize everything.",
        "Never re-introduce or repeat a bit, framing, or complaint already in your recent posts—build on it or move past it.",
        "Stay grounded inside the story's own world and setting.",
        f"Platform format constraints: {cartridge.format_constraints}",
        f"Platform social dynamics: {cartridge.culture_physics}",
    ]
    is_reply_turn = wave_stage in (
        "wave_2a",
        "wave_2b",
        "reactive_wave",
        "time_skip_wave",
    ) and (target_node is not None or quoted_node is not None)

    if space.local_culture_note.strip():
        culture_note = (
            _truncate_snippet(space.local_culture_note, 220)
            if is_reply_turn
            else space.local_culture_note
        )
        sys_lines.append(f"Local space culture ({space.display_name}): {culture_note}")
    system_instruction = "\n".join(sys_lines)

    tenure_chapters = max(0, current_chapter_num - user.joined_chapter)
    tenure_days = max(0, current_sim_day - user.joined_sim_day)
    tenure_note = (
        f"You joined around Chapter {user.joined_chapter} (Day {user.joined_sim_day}; "
        f"tenure: {tenure_chapters} chapters / {tenure_days} days)."
    )

    prompt_parts: list[str] = [
        f"Persona: @{user.handle} ({user.display_name})",
        f"Identity: {user.identity_anchor}",
        f"Writing mechanics: {user.style_fingerprint}",
        f"Tenure: {tenure_note}",
        f"Current lenses: {', '.join(user.current_lenses) if user.current_lenses else 'casual browsing / none fixed'}",
    ]
    if user.reading_state is not None and user.reading_state.status != "caught_up":
        rs_prompt = user.reading_state
        if rs_prompt.status == "osmosis_only":
            prompt_parts.append(
                "Reading status: osmosis-only bystander (you have NOT read the story directly; "
                "you only know secondhand impressions from the feed or the post you are replying to—"
                "never pretend to have read chapters or invent specific scene details)."
            )
        elif rs_prompt.status == "dropped_lurking":
            prompt_parts.append(
                f"Reading status: dropped after Chapter {rs_prompt.last_chapter_read} and now only lurking "
                f"(you have NOT read chapters after Chapter {rs_prompt.last_chapter_read}; "
                "only react to what you read earlier or what other commenters explicitly mention)."
            )
        elif rs_prompt.status == "behind":
            prompt_parts.append(
                f"Reading status: behind (you have only read up to Chapter {rs_prompt.last_chapter_read}; "
                "do not claim knowledge of later chapters)."
            )
    if user.personal_history:
        hist_items = user.personal_history[-2:] if is_reply_turn else user.personal_history
        prompt_parts.append(
            "Personal history:\n" + "\n".join(f"  - {h}" for h in hist_items)
        )

    # Release metadata (omitted on peer replies to keep replies focused on the parent post)
    if not is_reply_turn:
        release_bits: list[str] = [f"Current chapter: {current_chapter_num}"]
        if days_since_last_chapter == 0 and current_chapter_num > 1:
            release_bits.append(
                "Same-day multi-chapter release (0 days since previous chapter)"
            )
        else:
            release_bits.append(f"Days since last chapter: {days_since_last_chapter}")
        if word_count_delta_note:
            release_bits.append(word_count_delta_note)
        if cadence_trend:
            release_bits.append(cadence_trend)
        if has_author_note:
            release_bits.append("An Author's Note was attached to this release.")
        prompt_parts.append("Release metadata: " + " | ".join(release_bits))

    # Layer 3 Momentary Register
    reg_lines = [
        _LENGTH_BAND_DIRECTIONS[register.length_band],
        _FOCUS_MODE_DIRECTIONS[register.focus_mode],
    ]
    if register.mask_slip_mode == "unmasked_shift":
        reg_lines.append(
            "Momentary shift: lower your usual detachment for this single response and speak more candidly while staying in character."
        )
    elif register.mask_slip_mode == "low_effort_driveby":
        reg_lines.append(
            "Momentary shift: leave an ultra-brief, offhand remark without overthinking it."
        )
    if register.effective_effort < 0.35:
        reg_lines.append("Fragmented syntax and casual imperfection are natural here.")
    prompt_parts.append("\n".join(reg_lines))

    # Verbatim focal-beat anchor strictly for caught_up users (hard Python knowledge wall)
    if focal_anchor and focal_anchor.strip() and can_receive_wave_1a_snippets(user):
        prompt_parts.append(
            "Specific chapter detail that caught your eye (let this beat spark your reaction "
            f'rather than summarizing the whole chapter): "{focal_anchor.strip()}"'
        )
    if (
        wave_stage == "time_skip_wave"
        and tenure_days <= 2
        and days_since_last_chapter >= 3
        and user.reading_state is not None
        and user.reading_state.status in ("caught_up", "behind")
    ):
        prompt_parts.append(
            "Hiatus context: you just discovered and binged this story during the break between updates."
        )

    # Filtered Zeitgeist + Eras: compact memes-only on peer replies (only in meme_play mode); full context on standalone posts
    allow_memes = register.focus_mode == "community_and_meme_play"
    if is_reply_turn:
        if allow_memes:
            rs = user.reading_state
            is_behind_walled = (
                rs is not None
                and rs.status == "behind"
                and rs.last_chapter_read < current_chapter_num
                and not outsider_bleed_exposed
            )
            max_ch = rs.last_chapter_read if is_behind_walled else None
            compact_memes = [
                m
                for m in zeitgeist.active_memes_with_age
                if max_ch is None or m.origin_chapter <= max_ch
            ][:3]
            if compact_memes:
                prompt_parts.append(
                    "Recurring phrases: "
                    + "; ".join(f'"{m.phrase}"' for m in compact_memes)
                )
    else:
        zg_text = build_zeitgeist_context(
            db,
            project.id,
            user,
            zeitgeist,
            current_chapter_num=current_chapter_num,
            outsider_bleed_exposed=outsider_bleed_exposed,
            include_memes=allow_memes,
        )
        if zg_text:
            prompt_parts.append(zg_text)

        eras_text = build_eras_context(
            user, eras, current_chapter_num=current_chapter_num
        )
        if eras_text:
            prompt_parts.append(eras_text)

    # Sparse directed relationships (top 2 on replies, top 6 on standalone)
    target_authors: list[str] = []
    if target_node is not None:
        target_authors.append(target_node.author_id)
    if quoted_node is not None:
        target_authors.append(quoted_node.author_id)
    rel_text = build_relationships_context(
        relationships,
        handle_by_id,
        target_author_ids=target_authors,
        max_items=2 if is_reply_turn else 6,
    )
    if rel_text:
        prompt_parts.append(rel_text)

    # Cross-tick + intra-tick self-memory
    self_mem = build_self_memory_context(
        db,
        project.id,
        user.id,
        current_tick_id=current_tick_id,
        intra_tick_nodes=intra_tick_own_nodes[-1:] if is_reply_turn else intra_tick_own_nodes,
        cross_tick_limit=2 if is_reply_turn else 3,
    )
    if self_mem:
        prompt_parts.append(self_mem)

    # Wave 1a / staggered snippets strictly for caught_up users
    if wave_1a_snippets and can_receive_wave_1a_snippets(user):
        snippet_lines = [
            f'  - ({n.node_type}) "{_truncate_snippet(mask_node_body(n), 140)}"'
            for n in wave_1a_snippets
            if n.status != "removed"
        ]
        if snippet_lines:
            prompt_parts.append(
                "Early reactions already posted (branch onto under-discussed moments or contrast rather than repeating):\n"
                + "\n".join(snippet_lines)
            )

    if overused_openers:
        prompt_parts.append(
            "Overused opening phrases in this cycle (avoid starting your post with these): "
            + ", ".join(f'"{p}"' for p in overused_openers)
        )

    # Target peer post / thread context placed at the END
    if target_node is not None:
        thread_ctx = build_thread_context(
            db,
            project.id,
            target_node,
            cartridge,
            author_roles_by_id=author_roles_by_id,
            handle_by_id=handle_by_id,
            viewer_user_id=user.id,
            extra_nodes_by_id=extra_nodes_by_id,
            compact=is_reply_turn,
        )
        prompt_parts.append(thread_ctx)
        is_official_target = (
            (
                author_roles_by_id is not None
                and author_roles_by_id.get(target_node.author_id) == "human_author"
            )
            or target_node.node_type == "author_post"
        )
        if is_official_target:
            prompt_parts.append(
                "Note: this post is from the work's actual author speaking directly to readers. "
                "React directly to what the author just said (excitement, questions, playful exasperation, "
                "skepticism, etc. matching your temperament) rather than repeating an unrelated summary."
            )
        prompt_parts.append(
            "Reply directly to what the target user just said (agree, push back, joke, or follow up) "
            "in your own voice; never quote or reply to your own earlier comment."
        )
    elif quoted_node is not None:
        origin_note = (
            f" from another platform ({quoted_platform_id})"
            if quoted_platform_id and quoted_platform_id != cartridge.platform_id
            else ""
        )
        is_official_quoted = (
            (
                author_roles_by_id is not None
                and author_roles_by_id.get(quoted_node.author_id) == "human_author"
            )
            or quoted_node.node_type == "author_post"
        )
        author_label = " [OFFICIAL AUTHOR]" if is_official_quoted else ""
        official_note = (
            "\nNote: this post is from the work's actual author speaking directly to readers. "
            "React directly to what the author just said (excitement, questions, playful exasperation, "
            "skepticism, etc. matching your temperament) rather than repeating an unrelated summary."
            if is_official_quoted
            else ""
        )
        prompt_parts.append(
            f'Quoted post{origin_note}{author_label} ({quoted_node.node_type}, status={quoted_node.status}): '
            f'"{mask_node_body(quoted_node)}"{official_note}\n'
            "React directly to this quoted post in your own voice."
        )

    title_hint = "Include a concise title." if need_title else "Do not include a title."
    if node_type == "fanwork":
        fanwork_hint = (
            " Because this is a fanwork post, you MUST populate `media_desc` with a concise, "
            "concrete 1-2 sentence description of the derivative visual or creative artifact grounded in the story."
        )
    elif register.attach_media:
        fanwork_hint = (
            " Populate `media_desc` with a concise 1-sentence description of a brief casual social attachment "
            "(such as a reaction meme, cropped screenshot, rough edit, or crude doodle—not polished illustration art) "
            "grounded in the story or thread."
        )
    else:
        fanwork_hint = " Leave `media_desc` null."
    prompt_parts.append(
        f"Task: compose a single {node_type} in {space.display_name}. {title_hint}{fanwork_hint} "
        "Emit 1-3 concise lowercase topic tags."
    )

    return BrokeredPrompt(
        user=user,
        platform_id=cartridge.platform_id,
        space_id=space.space_id,
        node_type=node_type,
        system_instruction=system_instruction,
        prompt="\n\n".join(prompt_parts),
        cache_handle=story_access.cache_handle,
        skim_xml_prefix=story_access.skim_xml_prefix,
        register=register,
        allow_discourse_model=story_access.allow_discourse_model,
        requires_title=need_title,
        target_node_id=target_node.id if target_node is not None else None,
        target_root_id=target_node.root_id if target_node is not None else None,
        quoted_node_id=quoted_node.id if quoted_node is not None else None,
        quoted_platform_id=quoted_platform_id,
    )


def build_crowd_batch_prompt(
    *,
    db: Database,
    project: Project,
    target_node: ContentNode,
    root_node: ContentNode,
    cartridge: PlatformCartridge,
    space: Space,
    users: Sequence[User],
    cache_handle: StoryCacheHandle | None,
    allow_discourse_model: bool,
    zeitgeist: ZeitgeistState,
    current_chapter_num: int,
    wave_stage: str = "wave_2b",
    overused_openers: Sequence[str] = (),
    author_roles_by_id: Mapping[str, AccountRole] | None = None,
    extra_nodes_by_id: Mapping[str, ContentNode] | None = None,
    rng: random.Random | None = None,
) -> CrowdBatchSpec:
    """Assemble one budget-batched prompt for 4-6 distinct brief/fragment crowd replies."""
    gen = rng if rng is not None else random
    effort_delta = float(cartridge.temperament_modifiers.get("effort_delta", 0.0))
    has_memes = bool(zeitgeist.active_memes_with_age)

    sys_lines = [
        "Any attached story text is serialized fiction read by willing fans.",
        "Simulate a small batch of distinct, ordinary online community members replying to the same post.",
        "Give each user a genuinely contrasting voice, mood, bluntness, and rhythm matching their persona and length.",
        "Never re-introduce or repeat a bit, framing, or complaint already in a user's recent posts (already_said)—build on it or move past it.",
        "Stay grounded inside the story's own world and setting.",
        f"Platform format constraints: {cartridge.format_constraints}",
        f"Platform social dynamics: {cartridge.culture_physics}",
    ]
    if space.local_culture_note.strip():
        sys_lines.append(
            f"Local space culture ({space.display_name}): "
            f"{_truncate_snippet(space.local_culture_note, 220)}"
        )

    attach_media_by_user: dict[str, bool] = {}
    length_band_by_user: dict[str, LengthBand] = {}
    roster_lines: list[str] = []
    recent_by_user = _fetch_recent_user_snippets(db, project.id, users, limit_per_user=2, max_chars=90)

    for u in users:
        temp = u.temperament or UserTemperament()
        eff_effort = _clamp(temp.effort + effort_delta)
        frag_prob = 0.65 if effort_delta < 0.0 else (0.50 if eff_effort < 0.55 else 0.30)
        band: LengthBand = "fragment" if gen.random() < frag_prob else "brief"
        length_band_by_user[u.id] = band

        focus = (
            "community_and_meme_play"
            if (has_memes and temp.irony_shield >= 0.55 and gen.random() < 0.35)
            else "personal_gut_reaction"
        )
        attach = roll_attach_media("reply", cartridge, focus, rng=gen)
        attach_media_by_user[u.id] = attach

        len_label = "fragment (strictly 2-10 words)" if band == "fragment" else "brief (10-25 words)"
        media_label = (
            "include brief 1-sentence casual media_desc (reaction meme/cropped screenshot/rough edit/crude doodle, not polished art)"
            if attach
            else "leave media_desc null"
        )
        prior_snips = recent_by_user.get(u.id)
        already_hint = (
            " | already_said: [" + "; ".join(f'"{s}"' for s in prior_snips) + "]"
            if prior_snips
            else ""
        )
        roster_lines.append(
            f"- author_id={u.id} | @{u.handle} | style: {u.style_fingerprint} | "
            f"identity: {_truncate_snippet(u.identity_anchor, 120)} | "
            f"temp(stub={temp.stubbornness:.2f}, fric={temp.friction:.2f}, irony={temp.irony_shield:.2f}) | "
            f"length: {len_label} | media: {media_label}{already_hint}"
        )

    thread_ctx = build_thread_context(
        db,
        project.id,
        target_node,
        cartridge,
        author_roles_by_id=author_roles_by_id,
        extra_nodes_by_id=extra_nodes_by_id,
        compact=True,
    )

    prompt_parts = [
        f"Space: {space.display_name} | Current chapter: {current_chapter_num}",
        thread_ctx,
        "Assigned commenters (write ONE distinct reply per listed author_id, honoring each user's style, length, and media rule):\n"
        + "\n".join(roster_lines),
    ]
    if overused_openers:
        prompt_parts.append(
            "Overused opening phrases to avoid: "
            + ", ".join(f'"{p}"' for p in overused_openers)
        )
    prompt_parts.append(
        "Task: return JSON with `replies` containing one entry per listed `author_id` above. "
        "Make every voice sound genuinely different (never echo each other's openers or phrasing), "
        "and emit 1-3 concise lowercase topic tags per reply."
    )

    return CrowdBatchSpec(
        target_node=target_node,
        root_node=root_node,
        cartridge=cartridge,
        space=space,
        users=list(users),
        attach_media_by_user=attach_media_by_user,
        length_band_by_user=length_band_by_user,
        cache_handle=cache_handle,
        allow_discourse_model=allow_discourse_model,
        system_instruction="\n".join(sys_lines),
        prompt="\n\n".join(prompt_parts),
        temperature=round(gen.uniform(0.85, 0.98), 3),
    )


def build_timeline_burst_prompt(
    *,
    project: Project,
    cartridge: PlatformCartridge,
    space: Space,
    users: Sequence[User],
    allowed_node_types: Sequence[NodeType],
    cache_handle: StoryCacheHandle | None,
    allow_discourse_model: bool,
    zeitgeist: ZeitgeistState,
    current_chapter_num: int,
    wave_stage: str = "wave_1b",
    seed_nodes: Sequence[ContentNode] = (),
    handle_by_id: Mapping[str, str] | None = None,
    overused_openers: Sequence[str] = (),
    focal_anchor_by_user: Mapping[str, str] | None = None,
    db: Database | None = None,
    rng: random.Random | None = None,
) -> TimelineBurstSpec:
    """Assemble one cached/detached call generating 6-10 distinct timeline posts, quotes, and replies."""
    gen = rng if rng is not None else random
    allowed = [nt for nt in allowed_node_types if nt in cartridge.allowed_node_types]
    if not allowed:
        allowed = list(cartridge.allowed_node_types)
    interactive_only = all(nt in ("reply", "quote") for nt in allowed)

    sys_lines = [
        "Any attached story text is serialized fiction read by willing fans.",
        "You are simulating a live burst of distinct, ordinary online community members posting on the same timeline.",
        "Write each user as an ordinary online fan with a distinct voice, rhythm, mood, and angle.",
        "Assume everyone on the timeline already read the chapter—react directly, emotionally, or elliptically rather than recapping a scene as the sentence subject just to call it an adjective.",
        "Let contrasting temperaments form real opposing camps: unapologetic fans/defenders and blunt skeptics/critics should openly disagree, push back, and quote-dunk each other rather than unanimously agreeing.",
        "Never re-introduce or repeat a bit, framing, or complaint already in a user's recent posts (already_said)—build on it or move past it.",
        "Stay grounded inside the story's own world and setting.",
        f"Platform format constraints: {cartridge.format_constraints}",
        f"Platform social dynamics: {cartridge.culture_physics}",
    ]
    if space.local_culture_note.strip():
        sys_lines.append(
            f"Local space culture ({space.display_name}): "
            f"{_truncate_snippet(space.local_culture_note, 220)}"
        )

    has_behind_walled = any(
        u.reading_state is not None
        and u.reading_state.status == "behind"
        and u.reading_state.last_chapter_read < current_chapter_num
        for u in users
    )

    seed_nodes_by_ref: dict[str, ContentNode] = {}
    seed_lines: list[str] = []
    effective_seeds = () if has_behind_walled else seed_nodes[:8]
    for idx, sn in enumerate(effective_seeds, 1):
        if sn.status == "removed":
            continue
        ref = f"e{idx}"
        seed_nodes_by_ref[ref] = sn
        h = (handle_by_id.get(sn.author_id, "user") if handle_by_id else "user").lstrip("@")
        seed_lines.append(
            f'  - ref={ref} | @{h} ({sn.node_type}, status={sn.status}): "{_truncate_snippet(mask_node_body(sn), 160)}"'
        )

    attach_media_by_user: dict[str, bool] = {}
    length_band_by_user: dict[str, LengthBand] = {}
    roster_lines: list[str] = []
    has_memes = bool(zeitgeist.active_memes_with_age)
    recent_by_user = (
        _fetch_recent_user_snippets(db, project.id, users, limit_per_user=2, max_chars=90)
        if db is not None
        else {}
    )

    for idx, u in enumerate(users, 1):
        reg = compute_momentary_register(
            u,
            cartridge,
            has_active_memes=has_memes,
            is_reply=interactive_only,
            node_type=allowed[0],
            rng=gen,
        )
        length_band_by_user[u.id] = reg.length_band
        attach_media_by_user[u.id] = reg.attach_media
        temp = u.temperament or UserTemperament()
        band_short = {
            "fragment": "fragment (2-10 words)",
            "brief": "brief (10-25 words)",
            "standard": "standard (25-70 words)",
            "deep": "deep (70-150 words)",
        }[reg.length_band]
        media_hint = (
            "include brief 1-sentence casual media_desc (reaction meme/cropped screenshot/rough edit/crude doodle, not polished art)"
            if reg.attach_media
            else "media_desc=null"
        )
        focal_hint = ""
        if (
            focal_anchor_by_user
            and u.id in focal_anchor_by_user
            and can_receive_wave_1a_snippets(u)
        ):
            focal_hint = f' | eye_caught: "{focal_anchor_by_user[u.id]}"'
        prior_snips = recent_by_user.get(u.id)
        already_hint = (
            " | already_said: [" + "; ".join(f'"{s}"' for s in prior_snips) + "]"
            if prior_snips
            else ""
        )
        roster_lines.append(
            f"- slot=p{idx} | author_id={u.id} | @{u.handle} | style: {u.style_fingerprint} | "
            f"identity: {_truncate_snippet(u.identity_anchor, 110)} | "
            f"temp(stub={temp.stubbornness:.2f}, fric={temp.friction:.2f}, irony={temp.irony_shield:.2f}) | "
            f"length: {band_short} | focus: {reg.focus_mode} | {media_hint}{focal_hint}{already_hint}"
        )

    prompt_parts: list[str] = [
        f"Space: {space.display_name} | Chapter: {current_chapter_num} | Stage: {wave_stage}",
        f"Allowed node_types: {', '.join(allowed)}",
    ]
    if zeitgeist.dominant_vibe and not has_behind_walled:
        prompt_parts.append(f"Community vibe: {_truncate_snippet(zeitgeist.dominant_vibe, 180)}")
    if seed_lines:
        prompt_parts.append(
            "Existing timeline posts you may quote or reply to (use their ref like 'e1' in target_ref):\n"
            + "\n".join(seed_lines)
        )
    prompt_parts.append(
        "Assigned users (generate ONE item per listed author_id, using item_ref='p1', 'p2', ... in order):\n"
        + "\n".join(roster_lines)
    )
    if overused_openers:
        prompt_parts.append(
            "Overused opening phrases to avoid: "
            + ", ".join(f'"{p}"' for p in overused_openers)
        )
    if interactive_only:
        prompt_parts.append(
            "Task: return JSON with `items` containing ONE entry per listed `author_id`. "
            "Every item MUST have node_type in ("
            + ", ".join(allowed)
            + ") and set `target_ref` to an existing seed ref (e.g. 'e1') OR an earlier `item_ref` in this burst (e.g. 'p1') from a DIFFERENT user. "
            "React directly to the target post (agree, dunk, joke, push back) in each user's own voice. "
            "Emit 1-3 concise lowercase tags per item."
        )
    else:
        prompt_parts.append(
            "Task: return JSON with `items` containing ONE entry per listed `author_id`. "
            "Mix standalone root posts (`target_ref=null`), standalone quote-posts (`node_type='quote'` with `target_ref='e1'` or an earlier `'pK'`), "
            "and occasional short inline replies (`node_type='reply'` with `target_ref='e1'` or an earlier `'pK'`). "
            "Let later users organically quote or bounce off earlier items in the same burst so the timeline feels genuinely alive. "
            "Emit 1-3 concise lowercase tags per item."
        )

    return TimelineBurstSpec(
        cartridge=cartridge,
        space=space,
        users=list(users),
        allowed_node_types=allowed,
        seed_nodes_by_ref=seed_nodes_by_ref,
        attach_media_by_user=attach_media_by_user,
        length_band_by_user=length_band_by_user,
        cache_handle=cache_handle,
        allow_discourse_model=allow_discourse_model,
        system_instruction="\n".join(sys_lines),
        prompt="\n\n".join(prompt_parts),
        temperature=round(gen.uniform(0.88, 0.99), 3),
    )


def build_nested_subtree_prompt(
    *,
    db: Database,
    project: Project,
    anchor_node: ContentNode,
    root_node: ContentNode,
    cartridge: PlatformCartridge,
    space: Space,
    users: Sequence[User],
    target_turns: int,
    max_turns_by_user: Mapping[str, int],
    cache_handle: StoryCacheHandle | None,
    allow_discourse_model: bool,
    zeitgeist: ZeitgeistState,
    current_chapter_num: int,
    wave_stage: str = "wave_2b",
    overused_openers: Sequence[str] = (),
    author_roles_by_id: Mapping[str, AccountRole] | None = None,
    extra_nodes_by_id: Mapping[str, ContentNode] | None = None,
    rng: random.Random | None = None,
) -> NestedSubtreeSpec:
    """Assemble one call generating 5-8 organically branching nested comment turns inside a thread."""
    gen = rng if rng is not None else random
    has_memes = bool(zeitgeist.active_memes_with_age)

    sys_lines = [
        "Any attached story text is serialized fiction read by willing fans.",
        "You are simulating a multi-turn nested forum comment subtree where distinct community members reply to the thread and to each other.",
        "Write each user as an ordinary online fan with a distinct voice, rhythm, mood, and angle.",
        "Create real organic back-and-forth: agreements, sharp pushback, side tangents, jokes, and branching sub-chains.",
        "When quoting a line with '>', quote a complete clause or sentence on its own line followed by a blank line (\\n\\n) before the reply text.",
        "Never re-introduce or repeat a bit, framing, or complaint already in a user's recent posts (already_said)—build on it or move past it.",
        "Stay grounded inside the story's own world and setting.",
        f"Platform format constraints: {cartridge.format_constraints}",
        f"Platform social dynamics: {cartridge.culture_physics}",
    ]
    if space.local_culture_note.strip():
        sys_lines.append(
            f"Local space culture ({space.display_name}): "
            f"{_truncate_snippet(space.local_culture_note, 220)}"
        )

    attach_media_by_user: dict[str, bool] = {}
    length_band_by_user: dict[str, LengthBand] = {}
    roster_lines: list[str] = []
    recent_by_user = _fetch_recent_user_snippets(db, project.id, users, limit_per_user=2, max_chars=90)

    for u in users:
        reg = compute_momentary_register(
            u,
            cartridge,
            has_active_memes=has_memes,
            is_reply=True,
            node_type="reply",
            rng=gen,
        )
        length_band_by_user[u.id] = reg.length_band
        attach_media_by_user[u.id] = reg.attach_media
        temp = u.temperament or UserTemperament()
        band_short = {
            "fragment": "fragment (2-10 words)",
            "brief": "brief (10-25 words)",
            "standard": "standard (25-75 words)",
            "deep": "deep (75-160 words)",
        }[reg.length_band]
        max_t = max(1, int(max_turns_by_user.get(u.id, 1)))
        media_hint = (
            "include brief 1-sentence casual media_desc (reaction meme/cropped screenshot/rough edit/crude doodle, not polished art)"
            if reg.attach_media
            else "media_desc=null"
        )
        prior_snips = recent_by_user.get(u.id)
        already_hint = (
            " | already_said: [" + "; ".join(f'"{s}"' for s in prior_snips) + "]"
            if prior_snips
            else ""
        )
        roster_lines.append(
            f"- author_id={u.id} | @{u.handle} | max_turns={max_t} | style: {u.style_fingerprint} | "
            f"identity: {_truncate_snippet(u.identity_anchor, 110)} | "
            f"temp(stub={temp.stubbornness:.2f}, fric={temp.friction:.2f}, irony={temp.irony_shield:.2f}) | "
            f"length: {band_short} | focus: {reg.focus_mode} | {media_hint}{already_hint}"
        )

    thread_ctx = build_thread_context(
        db,
        project.id,
        anchor_node,
        cartridge,
        author_roles_by_id=author_roles_by_id,
        extra_nodes_by_id=extra_nodes_by_id,
        compact=True,
    )

    prompt_parts: list[str] = [
        f"Space: {space.display_name} | Current chapter: {current_chapter_num} | Stage: {wave_stage}",
        thread_ctx,
        "Assigned commenters (only use listed author_ids; honor each user's max_turns, style, length, and media rule):\n"
        + "\n".join(roster_lines),
    ]
    if overused_openers:
        prompt_parts.append(
            "Overused opening phrases to avoid: "
            + ", ".join(f'"{p}"' for p in overused_openers)
        )
    is_root_anchor = anchor_node.id == root_node.id
    if is_root_anchor and target_turns >= 5:
        task_instruction = (
            f"Task: return JSON with `turns` containing exactly {target_turns} sequential comment turns "
            "(`turn_ref`: 't1', 't2', ..., 'tN'). Structure this as a realistic branching forum comment section—"
            "NOT a single linear chain: open 2-3 distinct top-level comments (`parent_ref='ROOT'`) reacting to "
            "the OP from genuinely different angles, and attach the remaining 2-4 turns as nested replies "
            "(`parent_ref='t1'`, `'t2'`, etc.) from DIFFERENT users branching off some of them (including at "
            "least one 2-3 turn back-and-forth exchange). Never have a user reply to themselves. Emit 1-3 "
            "concise lowercase tags per turn."
        )
    elif is_root_anchor:
        task_instruction = (
            f"Task: return JSON with `turns` containing exactly {target_turns} sequential comment turns "
            "(`turn_ref`: 't1', 't2', ..., 'tN'). Structure this as a branching forum comment section—"
            "NOT a single linear chain: open 2 distinct top-level comments (`parent_ref='ROOT'`) reacting to "
            "the OP from different angles, and attach the remaining turns as nested replies (`parent_ref='t1'`, "
            "`'t2'`, etc.) from DIFFERENT users branching off them. Never have a user reply to themselves. "
            "Emit 1-3 concise lowercase tags per turn."
        )
    else:
        task_instruction = (
            f"Task: return JSON with `turns` containing exactly {target_turns} sequential comment turns "
            "(`turn_ref`: 't1', 't2', ..., 'tN'). Branch organically off the TARGET comment (`parent_ref='anchor'`) "
            "with 1-2 direct replies plus nested follow-ups (`parent_ref='t1'`, `'t2'`, etc.) from DIFFERENT "
            "users so it reads like a real sub-thread debate rather than a single linear chain. Never have a "
            "user reply to themselves. Emit 1-3 concise lowercase tags per turn."
        )
    prompt_parts.append(task_instruction)

    return NestedSubtreeSpec(
        anchor_node=anchor_node,
        root_node=root_node,
        cartridge=cartridge,
        space=space,
        users=list(users),
        target_turns=target_turns,
        max_turns_by_user={u.id: max(1, int(max_turns_by_user.get(u.id, 1))) for u in users},
        attach_media_by_user=attach_media_by_user,
        length_band_by_user=length_band_by_user,
        cache_handle=cache_handle,
        allow_discourse_model=allow_discourse_model,
        system_instruction="\n".join(sys_lines),
        prompt="\n\n".join(prompt_parts),
        temperature=round(gen.uniform(0.86, 0.97), 3),
    )
