from __future__ import annotations

import asyncio
import re
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from backend.agents.broker import mask_node_body
from backend.agents.llm_router import LLMRouter, TickUsageTracker
from backend.core.db import Database
from backend.core.models import (
    ContentNode,
    FandomEra,
    KnownFigure,
    MemeEntry,
    Project,
    ReadingState,
    ReadingStatus,
    ReceiptRef,
    SimulationTick,
    Space,
    UserRelationship,
    ZeitgeistState,
)
from backend.platforms.base import PlatformCartridge, render_splinter_space


@dataclass
class AftermathResult:
    zeitgeist: ZeitgeistState
    space_culture_notes: dict[str, str]
    sim_user_updates: dict[str, dict[str, Any]]
    swept_pending_tick_ids: list[str]
    new_splinter_spaces: list[Space] = field(default_factory=list)
    founder_space_assignments: dict[str, list[str]] = field(default_factory=dict)
    voluntary_space_joins: dict[str, list[str]] = field(default_factory=dict)
    new_era: FandomEra | None = None
    relationship_updates: list[UserRelationship] = field(default_factory=list)


class _NewMemeDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phrase: str
    origin_chapter: int = Field(ge=1)


class _SpaceCultureUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    space_id: str
    local_culture_note: str


class _PlatformSplitUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_id: str
    summary: str


class _KnownFigureNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    note: str


class _CloseEraProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str
    summary: str


class _SplinterSpaceProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_id: str
    suffix: str
    founding_context: str


class _MacroAftermathOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    demographic_balance: str = ""
    dominant_vibe: str = ""
    retire_meme_ids: list[str] = Field(default_factory=list)
    new_memes: list[_NewMemeDelta] = Field(default_factory=list)
    fault_lines: list[str] = Field(default_factory=list)
    fanon_myths: list[str] = Field(default_factory=list)
    author_perception: str = ""
    known_figure_notes: list[_KnownFigureNote] = Field(default_factory=list)
    platform_splits: list[_PlatformSplitUpdate] = Field(default_factory=list)
    iconic_moments: list[ReceiptRef] = Field(default_factory=list)
    active_predictions: list[ReceiptRef] = Field(default_factory=list)
    resolve_prediction_node_ids: list[str] = Field(default_factory=list)
    space_culture_updates: list[_SpaceCultureUpdate] = Field(default_factory=list)
    close_era: _CloseEraProposal | None = None
    splinter_space: _SplinterSpaceProposal | None = None


class _UserEvolutionDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    new_history_bullet: str | None = None
    updated_lenses: list[str] | None = None
    proposed_reading_status: ReadingStatus | None = None
    join_space_ids: list[str] = Field(default_factory=list)


class _RelationshipDelta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_a_id: str
    user_b_id: str
    affinity_delta: float = Field(ge=-1.0, le=1.0)
    memory_note: str


class _MicroAftermathOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_updates: list[_UserEvolutionDelta] = Field(default_factory=list)
    relationship_updates: list[_RelationshipDelta] = Field(default_factory=list)


def age_active_memes(memes: Sequence[MemeEntry]) -> list[MemeEntry]:
    """Deterministically increment age_ticks by 1 prior to Aftermath Call A."""
    return [
        MemeEntry(
            id=m.id,
            phrase=m.phrase,
            origin_chapter=m.origin_chapter,
            age_ticks=m.age_ticks + 1,
        )
        for m in memes
    ]


def clamp_proposed_reading_state(
    current: ReadingState,
    proposed_status: ReadingStatus | None,
    current_chapter_num: int,
) -> ReadingState:
    """Strictly validate and clamp Call B proposed reading_state transitions (never increases last_chapter_read)."""
    if proposed_status is None or proposed_status == current.status:
        return current

    if current.status == "caught_up" and proposed_status == "dropped_lurking":
        clamped_ch = max(1, min(current_chapter_num, current.last_chapter_read))
        return ReadingState(
            status="dropped_lurking",
            last_chapter_read=clamped_ch,
            attention=current.attention,
        )

    if current.status == "behind" and proposed_status == "dropped_lurking":
        if current.last_chapter_read >= 1:
            return ReadingState(
                status="dropped_lurking",
                last_chapter_read=current.last_chapter_read,
                attention=current.attention,
            )
        # behind(0) clamped cleanly to osmosis_only(0)
        return ReadingState(
            status="osmosis_only",
            last_chapter_read=0,
            attention=current.attention,
        )

    if current.status == "osmosis_only" and proposed_status == "behind":
        return ReadingState(
            status="behind",
            last_chapter_read=0,
            attention=current.attention,
        )

    return current


def _trim_words(text: str, max_words: int) -> str:
    words = text.split()
    if len(words) <= max_words:
        return " ".join(words)
    return " ".join(words[:max_words])


def _node_engagement_score(node: ContentNode) -> float:
    m = node.metrics
    return (
        m.likes
        + (m.dislikes or 0) * 1.2
        + (m.reposts or 0) * 1.8
        + (m.quotes_count or 0) * 2.0
        + m.replies_count * 2.0
    )


def _parse_last_int(text: str) -> int:
    nums = [int(m) for m in re.findall(r"\d+", text)]
    return nums[-1] if nums else 0


async def run_aftermath(
    db: Database,
    router: LLMRouter,
    *,
    project: Project,
    tick: SimulationTick,
    current_chapter_num: int,
    cartridges: Mapping[str, PlatformCartridge] | None = None,
    known_figure_candidates: Sequence[KnownFigure] = (),
    tracker: TickUsageTracker | None = None,
) -> AftermathResult:
    """Execute Dual Parallel Batched Aftermath (Call A Macro + Call B Micro) with hard Python validation."""
    zg_rec = db.get_zeitgeist(project.id)
    prior_zg = zg_rec.state if zg_rec is not None else ZeitgeistState()
    spaces = db.list_spaces(project.id, active_only=True)
    active_space_ids = {s.space_id for s in spaces}
    existing_splinter_spaces = [s for s in spaces if not s.is_default]
    splinter_by_id = {s.space_id: s for s in existing_splinter_spaces}
    all_sim_users = db.list_sim_users(project.id, active_only=True)
    sim_by_id = {u.id: u for u in all_sim_users}
    all_users = db.list_users(project.id)
    user_by_id = {u.id: u for u in all_users}
    handle_by_id = {u.id: u.handle for u in all_users}
    existing_eras = db.list_eras(project.id)
    last_era_end_ch = (
        _parse_last_int(existing_eras[-1].chapter_range) if existing_eras else 0
    )
    last_era_end_day = (
        _parse_last_int(existing_eras[-1].sim_day_range) if existing_eras else 0
    )
    can_close_era = (current_chapter_num - last_era_end_ch) >= 2

    splinter_eligible_platforms: list[str] = []
    if cartridges:
        for pid, cart in cartridges.items():
            if not cart.supports_splinter_spaces:
                continue
            existing_count = sum(
                1 for s in spaces if s.platform_id == pid and not s.is_default
            )
            if existing_count < 2:
                splinter_eligible_platforms.append(pid)

    # Multi-tick sweep: current tick + any prior completed ticks with aftermath_pending == True
    pending_ticks = [
        t for t in db.list_pending_aftermath_ticks(project.id) if t.id != tick.id
    ]
    swept_pending_ids = [t.id for t in pending_ticks]
    swept_nodes: list[ContentNode] = []
    for tid in [tick.id, *swept_pending_ids]:
        swept_nodes.extend(db.list_content_nodes(project.id, tick_id=tid))

    # Build compact verbatim digest of top-engaged nodes (masking removed bodies)
    ranked_nodes = sorted(swept_nodes, key=_node_engagement_score, reverse=True)
    top_nodes = ranked_nodes[:18]
    digest_lines = [
        (
            f'- node_id={n.id} | platform={n.platform_id} | space={n.space_id} '
            f'| author=@{handle_by_id.get(n.author_id, "unknown")} | type={n.node_type} '
            f'| likes={n.metrics.likes} replies={n.metrics.replies_count} '
            f'quotes={n.metrics.quotes_count or 0} | "{mask_node_body(n)[:180]}"'
        )
        for n in top_nodes
    ]
    digest_text = "\n".join(digest_lines) if digest_lines else "(no nodes generated this cycle)"

    # Pre-Call A deterministic meme aging
    aged_memes = age_active_memes(prior_zg.active_memes_with_age)
    meme_lines = [
        f'  - id={m.id} | phrase="{m.phrase}" | origin_chapter={m.origin_chapter} '
        f'| age_ticks={m.age_ticks}{" [STALE/OVERSATURATED]" if m.age_ticks >= 3 else ""}'
        for m in aged_memes
    ]

    # Call A prompt (Macro Cultural Aftermath)
    active_platforms = sorted({s.platform_id for s in spaces})
    call_a_sections = [
        f"Update the global community cultural state after Chapter {current_chapter_num} (Day {tick.sim_day}).",
        "Keep total cultural state concise (~450-600 words total).",
        "Write dominant_vibe, fault_lines, author_perception, known_figure_notes, platform_splits, and local_culture_note "
        "in crisp, plain, grounded everyday English—avoid overwrought purple prose, melodramatic metaphors, or academic jargon.",
        "For space_culture_updates: emit ONE entry for EVERY active space listed below using its exact space_id, "
        "with a ~60-100 word local_culture_note describing that space's current vibe and norms.",
        f"For platform_splits: emit ONE entry for EVERY active platform ({', '.join(active_platforms)}) summarizing how its discourse differs.",
        "For active_memes_with_age: ONLY return retire_meme_ids (existing IDs to retire) and new_memes "
        "(short, punchy 2-6 word verbatim emergent nicknames, running jokes, or catchphrases quoted from the node snippets below—NEVER full sentences or plot summaries). "
        "Retire over-repeated or [STALE/OVERSATURATED] catchphrases promptly so community vocabulary evolves instead of freezing on a single phrase.",
        "For iconic_moments (max 8) and active_predictions (max 8): ONLY emit real node_ids from the digest below for NEW notable posts or unresolved predictions, "
        "and emit author_handle WITHOUT a leading '@' symbol. Existing unresolved predictions and landmarks are preserved automatically; "
        "emit resolve_prediction_node_ids ONLY for prior active_predictions that were clearly vindicated or disproven this cycle.",
    ]
    if known_figure_candidates:
        kf_lines = [
            f"  - user_id={kf.user_id} | handle=@{kf.handle}"
            for kf in known_figure_candidates
        ]
        call_a_sections.append(
            "For known_figure_notes: optionally provide a short 1-line reputation note for any of these promoted regulars:\n"
            + "\n".join(kf_lines)
        )
    if can_close_era:
        call_a_sections.append(
            "Optional close_era: ONLY if a genuine major community phase transition just concluded, "
            "emit a concise era title and 1-2 sentence tombstone summary; otherwise leave null."
        )
    if splinter_eligible_platforms:
        call_a_sections.append(
            f"Optional splinter_space: ONLY if a clear schism or sub-community warrants a dedicated spin-off space "
            f"on an eligible platform ({', '.join(sorted(splinter_eligible_platforms))}), "
            "emit platform_id, a short alphanumeric suffix, and a founding_context note; otherwise leave null."
        )
    prior_pred_lines = [
        f"  - node_id={p.node_id} | @{p.author_handle} (Ch {p.chapter_num}): {p.note}"
        for p in prior_zg.active_predictions
    ]
    prior_iconic_lines = [
        f"  - node_id={m.node_id} | @{m.author_handle} (Ch {m.chapter_num}): {m.note}"
        for m in prior_zg.iconic_moments
    ]
    call_a_sections.extend(
        [
            f"Existing aged memes:\n{chr(10).join(meme_lines) if meme_lines else '  (none)'}",
            f"Existing unresolved predictions (emit node_id in resolve_prediction_node_ids only if paid off/disproven):\n"
            + (chr(10).join(prior_pred_lines) if prior_pred_lines else "  (none)"),
            f"Existing iconic moments:\n"
            + (chr(10).join(prior_iconic_lines) if prior_iconic_lines else "  (none)"),
            f"Prior zeitgeist summary: vibe={prior_zg.dominant_vibe!r}; fault_lines={prior_zg.fault_lines}; "
            f"fanon_myths={prior_zg.fanon_myths}; author_perception={prior_zg.author_perception!r}",
            "Active spaces:\n"
            + "\n".join(
                f"  - space_id={s.space_id} | display_name={s.display_name} | current_note={s.local_culture_note or '(empty)'}"
                for s in spaces
            ),
            f"Top verbatim node snippets from this cycle:\n{digest_text}",
        ]
    )
    call_a_prompt = "\n\n".join(call_a_sections)

    # Select Call B targets: 6-12 impacted participating sim users + up to 4 stalest regulars
    post_counts: Counter[str] = Counter(
        n.author_id for n in swept_nodes if n.author_id in sim_by_id
    )
    impacted_ids = [uid for uid, _ in post_counts.most_common(10)]
    impacted_set = set(impacted_ids)
    stalest_candidates = sorted(
        [u for u in all_sim_users if u.id not in impacted_set],
        key=lambda u: (u.joined_sim_day, u.reputation_score),
    )[:4]
    stalest_ids = {u.id for u in stalest_candidates}
    call_b_users = [sim_by_id[uid] for uid in impacted_ids] + stalest_candidates

    user_lines = [
        (
            f"- user_id={u.id} | handle=@{u.handle} | role={'stalest_regular' if u.id in stalest_ids else 'impacted'} "
            f"| stubbornness={u.temperament.stubbornness if u.temperament else 0.5} "
            f"| reading={u.reading_state.status if u.reading_state else 'unknown'}(ch {u.reading_state.last_chapter_read if u.reading_state else 0}) "
            f"| lenses={u.current_lenses} | history={u.personal_history}"
        )
        for u in call_b_users
    ]
    swept_by_id = {n.id: n for n in swept_nodes}
    exchange_lines: list[str] = []
    for n in swept_nodes:
        if len(exchange_lines) >= 10:
            break
        target_id = n.parent_id or n.payload.quoted_node_id
        if not target_id or n.author_id not in sim_by_id:
            continue
        target_node = swept_by_id.get(target_id) or db.get_content_node(project.id, target_id)
        if (
            target_node is None
            or target_node.author_id == n.author_id
            or target_node.author_id not in sim_by_id
            or target_node.payload.is_megathread
        ):
            continue
        a_handle = handle_by_id.get(n.author_id, "unknown")
        b_handle = handle_by_id.get(target_node.author_id, "unknown")
        exchange_lines.append(
            f'- @{a_handle} (user_id={n.author_id}) -> @{b_handle} (user_id={target_node.author_id}): '
            f'"{mask_node_body(n)[:120]}" [responding to: "{mask_node_body(target_node)[:100]}"]'
        )

    call_b_sections = [
        f"Update personal evolution and notable peer ties for the listed simulated users after Chapter {current_chapter_num} (Day {tick.sim_day}).",
        "For 'impacted' users: ONLY emit new_history_bullet if the user had a genuinely new stance shift, milestone, or distinct reaction not already covered by their existing history (otherwise emit null); "
        "optionally provide updated_lenses (0-3 strings) and proposed_reading_status ('dropped_lurking' or 'behind' if strongly motivated; never jump readers ahead).",
        "For 'stalest_regular' users: optionally provide lightweight updated_lenses drift only.",
        "For relationship_updates: optionally emit directed ties (user_a_id -> user_b_id, distinct IDs from this project) "
        "with affinity_delta in [-1.0, 1.0] (use negative values for heated disagreements/rivalries and positive values for camaraderie) "
        "and a concise memory_note when two users had a memorable exchange or clash in the exchanges below.",
        "ONLY emit user_ids from the list below.",
    ]
    if existing_splinter_spaces:
        splinter_lines = [
            f"  - space_id={s.space_id} | platform={s.platform_id} | display_name={s.display_name} | note={s.local_culture_note}"
            for s in existing_splinter_spaces
        ]
        call_b_sections.append(
            "Existing splinter spaces (impacted users may optionally emit join_space_ids to join one on their platform):\n"
            + "\n".join(splinter_lines)
        )
    call_b_sections.extend(
        [
            f"Users:\n{chr(10).join(user_lines) if user_lines else '(none)'}",
            f"Direct peer exchanges this cycle:\n{chr(10).join(exchange_lines) if exchange_lines else '(none)'}",
            f"Cycle digest:\n{digest_text}",
        ]
    )
    call_b_prompt = "\n\n".join(call_b_sections)

    call_a_coro = router.generate_structured(
        call_a_prompt,
        response_model=_MacroAftermathOutput,
        role="structured_json",
        temperature=0.3,
        tracker=tracker,
    )
    call_b_coro = (
        router.generate_structured(
            call_b_prompt,
            response_model=_MicroAftermathOutput,
            role="structured_json",
            temperature=0.3,
            tracker=tracker,
        )
        if call_b_users
        else asyncio.sleep(0, result=None)
    )

    res_a, res_b = await asyncio.gather(call_a_coro, call_b_coro)

    # Hard Python validation for Call A
    space_notes: dict[str, str] = {}
    new_splinter_spaces: list[Space] = []
    founder_space_assignments: dict[str, list[str]] = {}
    new_era: FandomEra | None = None

    prior_kf_notes = {kf.user_id: kf.note for kf in prior_zg.known_figures}

    if res_a is not None and res_a.ok and res_a.parsed is not None:
        out_a = res_a.parsed
        retire_set = set(out_a.retire_meme_ids)
        kept_memes = [m for m in aged_memes if m.id not in retire_set]
        seen_phrases = {m.phrase.strip().lower() for m in kept_memes}
        for nm in out_a.new_memes:
            phrase = " ".join(nm.phrase.strip().split())
            if not phrase or len(phrase.split()) > 7 or len(phrase) > 55:
                continue
            if phrase.lower() in seen_phrases:
                continue
            seen_phrases.add(phrase.lower())
            kept_memes.append(
                MemeEntry(
                    id=f"meme_{uuid.uuid4().hex[:8]}",
                    phrase=phrase,
                    origin_chapter=max(1, min(max(1, current_chapter_num), nm.origin_chapter)),
                    age_ticks=0,
                )
            )
        final_memes = kept_memes[:12]

        def _validate_receipts(refs: Sequence[ReceiptRef]) -> list[ReceiptRef]:
            valid: list[ReceiptRef] = []
            seen_ids: set[str] = set()
            for ref in refs:
                if ref.node_id in seen_ids:
                    continue
                node = db.get_content_node(project.id, ref.node_id)
                if node is None:
                    continue
                seen_ids.add(ref.node_id)
                clean_handle = (
                    handle_by_id.get(node.author_id) or ref.author_handle
                ).strip().lstrip("@")
                valid.append(ref.model_copy(update={"author_handle": clean_handle}))
                if len(valid) >= 8:
                    break
            return valid

        space_lookup: dict[str, str] = {}
        for sp in spaces:
            space_lookup[sp.space_id.lower()] = sp.space_id
            space_lookup[sp.display_name.lower()] = sp.space_id

        kf_note_map = {
            item.user_id.strip(): _trim_words(item.note, 25)
            for item in out_a.known_figure_notes
            if item.user_id.strip() and item.note.strip()
        }
        validated_known_figures = [
            KnownFigure(
                user_id=kf.user_id,
                handle=kf.handle.lstrip("@"),
                note=kf_note_map.get(kf.user_id, prior_kf_notes.get(kf.user_id, kf.note)),
            )
            for kf in known_figure_candidates
        ]

        resolved_pred_ids = {nid.strip() for nid in out_a.resolve_prediction_node_ids if nid.strip()}
        new_iconic = _validate_receipts(out_a.iconic_moments)
        new_preds = _validate_receipts(out_a.active_predictions)

        def _merge_receipts(
            prior: Sequence[ReceiptRef],
            incoming: Sequence[ReceiptRef],
            *,
            exclude_ids: set[str] = set(),
            max_items: int = 8,
            keep_oldest: int = 4,
        ) -> list[ReceiptRef]:
            surviving = [r for r in prior if r.node_id not in exclude_ids]
            by_id: dict[str, ReceiptRef] = {}
            ordered: list[ReceiptRef] = []
            for r in [*surviving, *incoming]:
                if r.node_id in by_id:
                    continue
                by_id[r.node_id] = r
                ordered.append(r)
            if len(ordered) <= max_items:
                return ordered
            head = ordered[:keep_oldest]
            tail = ordered[-(max_items - keep_oldest) :]
            merged: list[ReceiptRef] = []
            seen: set[str] = set()
            for r in [*head, *tail]:
                if r.node_id not in seen:
                    seen.add(r.node_id)
                    merged.append(r)
            return merged[:max_items]

        merged_iconic = _merge_receipts(prior_zg.iconic_moments, new_iconic)
        merged_preds = _merge_receipts(
            prior_zg.active_predictions,
            new_preds,
            exclude_ids=resolved_pred_ids,
        )

        new_zeitgeist = ZeitgeistState(
            demographic_balance=_trim_words(out_a.demographic_balance, 80),
            dominant_vibe=_trim_words(out_a.dominant_vibe, 80),
            active_memes_with_age=final_memes,
            fault_lines=[s.strip() for s in out_a.fault_lines if s.strip()][:5],
            fanon_myths=[s.strip() for s in out_a.fanon_myths if s.strip()][:5],
            author_perception=_trim_words(out_a.author_perception, 80),
            known_figures=validated_known_figures,
            platform_splits={
                item.platform_id.strip().lower(): _trim_words(item.summary, 60)
                for item in out_a.platform_splits
                if item.platform_id.strip() and item.summary.strip()
            },
            iconic_moments=merged_iconic,
            active_predictions=merged_preds,
        )
        for item in out_a.space_culture_updates:
            canonical_sid = space_lookup.get(item.space_id.strip().lower())
            if canonical_sid and canonical_sid in active_space_ids and item.local_culture_note.strip():
                space_notes[canonical_sid] = _trim_words(item.local_culture_note, 100)

        # Optional Era closure (guarded by >= 2 chapters elapsed)
        if (
            can_close_era
            and out_a.close_era is not None
            and out_a.close_era.title.strip()
            and out_a.close_era.summary.strip()
        ):
            start_ch = last_era_end_ch + 1
            start_day = last_era_end_day + 1 if existing_eras else 1
            end_day = max(start_day, tick.sim_day)
            new_era = FandomEra(
                id=uuid.uuid4().hex,
                project_id=project.id,
                era_index=len(existing_eras) + 1,
                title=_trim_words(out_a.close_era.title.strip(), 12),
                chapter_range=f"Ch {start_ch}-{current_chapter_num}",
                sim_day_range=f"Day {start_day}-{end_day}",
                summary=_trim_words(out_a.close_era.summary.strip(), 50),
            )

        # Optional Emergent Splinter Space (cartridge-gated & capped <= 2 per platform)
        if (
            cartridges
            and out_a.splinter_space is not None
            and out_a.splinter_space.platform_id.strip() in splinter_eligible_platforms
            and out_a.splinter_space.suffix.strip()
        ):
            prop = out_a.splinter_space
            pid = prop.platform_id.strip()
            cart = cartridges[pid]
            rendered = render_splinter_space(
                cart, project.title, prop.suffix.strip(), active_space_ids
            )
            rendered_sid = rendered["space_id"]
            rendered_display = rendered["display_name"]
            if rendered_sid.lower() not in space_lookup:
                splinter = Space(
                    project_id=project.id,
                    space_id=rendered_sid,
                    platform_id=pid,
                    display_name=rendered_display,
                    is_default=False,
                    is_active=True,
                    local_culture_note=_trim_words(prop.founding_context.strip(), 100),
                    created_sim_day=tick.sim_day,
                )
                new_splinter_spaces.append(splinter)
                # Deterministic Python founder seeding: 2-6 high-friction active sim users on this platform
                platform_sims = [
                    u
                    for u in all_sim_users
                    if pid in u.active_platforms and not u.is_dormant
                ]
                platform_sims.sort(
                    key=lambda u: (
                        -(u.temperament.friction if u.temperament is not None else 0.5),
                        -u.activity_drive,
                        u.handle,
                    )
                )
                founder_count = min(6, max(2, len(platform_sims) // 4))
                for founder in platform_sims[:founder_count]:
                    founder_space_assignments.setdefault(founder.id, []).append(
                        rendered_sid
                    )
    else:
        fallback_kf = [
            KnownFigure(
                user_id=kf.user_id,
                handle=kf.handle.lstrip("@"),
                note=prior_kf_notes.get(kf.user_id, kf.note),
            )
            for kf in known_figure_candidates
        ]
        new_zeitgeist = prior_zg.model_copy(
            update={"active_memes_with_age": aged_memes, "known_figures": fallback_kf}
        )

    # Hard Python validation & clamping for Call B
    sim_user_updates: dict[str, dict[str, Any]] = {}
    voluntary_space_joins: dict[str, list[str]] = {}
    relationship_updates: list[UserRelationship] = []

    if res_b is not None and res_b.ok and res_b.parsed is not None:
        for delta in res_b.parsed.user_updates:
            user = sim_by_id.get(delta.user_id)
            if user is None or user.account_role != "sim" or user.reading_state is None:
                continue
            update_fields: dict[str, Any] = {}
            if delta.user_id not in stalest_ids and delta.new_history_bullet:
                bullet = delta.new_history_bullet.strip()
                if bullet:
                    update_fields["personal_history"] = [
                        *user.personal_history,
                        bullet,
                    ][-4:]
            if delta.updated_lenses is not None:
                cleaned_lenses = [
                    s.strip() for s in delta.updated_lenses if s.strip()
                ][:3]
                update_fields["current_lenses"] = cleaned_lenses
            if delta.user_id not in stalest_ids and delta.proposed_reading_status is not None:
                clamped_rs = clamp_proposed_reading_state(
                    user.reading_state,
                    delta.proposed_reading_status,
                    current_chapter_num,
                )
                if clamped_rs != user.reading_state:
                    update_fields["reading_state"] = clamped_rs
            if delta.user_id not in stalest_ids and delta.join_space_ids:
                valid_joins = [
                    sid
                    for sid in delta.join_space_ids
                    if sid in splinter_by_id
                    and splinter_by_id[sid].platform_id in user.active_platforms
                    and sid not in user.active_spaces
                ]
                if valid_joins:
                    voluntary_space_joins[user.id] = list(dict.fromkeys(valid_joins))
            if update_fields:
                sim_user_updates[user.id] = update_fields

        # Directed sparse relationships: sim -> (sim | human_author | human_burner)
        existing_rels_cache: dict[str, dict[str, UserRelationship]] = {}
        seen_pairs: set[tuple[str, str]] = set()
        for rdelta in res_b.parsed.relationship_updates:
            ua_id = rdelta.user_a_id.strip()
            ub_id = rdelta.user_b_id.strip()
            if not ua_id or not ub_id or ua_id == ub_id:
                continue
            if (ua_id, ub_id) in seen_pairs:
                continue
            ua = user_by_id.get(ua_id)
            ub = user_by_id.get(ub_id)
            if ua is None or ub is None:
                continue
            if ua.account_role != "sim":
                continue
            if ub.account_role not in ("sim", "human_author", "human_burner"):
                continue
            seen_pairs.add((ua_id, ub_id))

            if ua_id not in existing_rels_cache:
                existing_rels_cache[ua_id] = {
                    r.user_b_id: r
                    for r in db.list_relationships_for_user(project.id, ua_id)
                }
            prev = existing_rels_cache[ua_id].get(ub_id)
            new_count = (prev.interaction_count + 1) if prev is not None else 1
            base_aff = prev.affinity if prev is not None else 0.0
            new_aff = round(max(-1.0, min(1.0, base_aff + rdelta.affinity_delta)), 4)
            note = _trim_words(rdelta.memory_note.strip(), 30) or (
                prev.memory_note if prev is not None else "recurring interaction"
            )
            relationship_updates.append(
                UserRelationship(
                    project_id=project.id,
                    user_a_id=ua_id,
                    user_b_id=ub_id,
                    interaction_count=new_count,
                    affinity=new_aff,
                    memory_note=note,
                    last_sim_day=tick.sim_day,
                )
            )

    return AftermathResult(
        zeitgeist=new_zeitgeist,
        space_culture_notes=space_notes,
        sim_user_updates=sim_user_updates,
        swept_pending_tick_ids=swept_pending_ids,
        new_splinter_spaces=new_splinter_spaces,
        founder_space_assignments=founder_space_assignments,
        voluntary_space_joins=voluntary_space_joins,
        new_era=new_era,
        relationship_updates=relationship_updates,
    )
