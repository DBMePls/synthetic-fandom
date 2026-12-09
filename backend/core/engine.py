from __future__ import annotations

import json
import math
import random
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from backend.agents.aftermath import run_aftermath
from backend.agents.broker import (
    BrokeredPrompt,
    CrowdBatchSpec,
    NestedSubtreeSpec,
    TimelineBurstSpec,
    build_agent_prompt,
    build_crowd_batch_prompt,
    build_nested_subtree_prompt,
    build_timeline_burst_prompt,
    can_participate_in_chapter_megathread,
    can_receive_wave_1a_snippets,
    compute_momentary_register,
    extract_overused_openers,
    is_candidate_bleed_for_behind,
    resolve_story_access,
    select_feed_candidates,
)
from backend.agents.generator import (
    generate_crowd_batch_nodes,
    generate_nested_subtree_nodes,
    generate_timeline_burst_nodes,
    generate_wave_nodes,
    sample_node_type_for_wave,
)
from backend.agents.llm_router import LLMRouter, StoryCacheHandle, TickUsageTracker
from backend.agents.spawner import spawn_user_cohort
from backend.core.db import Database
from backend.core.dynamics import (
    ParticipationBudget,
    assign_space_moderators,
    compute_human_post_metrics,
    compute_participation_budget,
    compute_pass1_metrics,
    compute_pass2_metrics,
    compute_reputation_updates,
    compute_target_count_updates,
    compute_thread_friction,
    compute_time_skip_budget,
    compute_time_skip_decay,
    compute_time_skip_latecomer_count,
    evaluate_moderation_candidates,
    evolve_reading_states,
    manage_active_cast,
    select_known_figures,
    update_project_dynamics,
)
from backend.core.models import (
    CANONICAL_STAGES,
    AccountRole,
    Chapter,
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    NodeStatus,
    NodeType,
    Project,
    ReadingState,
    SimulationTick,
    Space,
    TickMetadata,
    User,
    UserRelationship,
    ZeitgeistState,
)
from backend.core.signals import build_cadence_trend, extract_chapter_signals
from backend.platforms.base import (
    PlatformCartridge,
    requires_title,
    validate_node_type_for_account,
)
from backend.platforms.registry import CartridgeRegistry, get_registry

_TS_RE = re.compile(r"^Day\s+(\d+)\s+(\d{2}):(\d{2})$")


class TickExecutionError(RuntimeError):
    """Raised when a tick aborts mid-way after marking the tick failed in SQLite."""

    def __init__(self, tick_id: str, stage: str, cause: Exception) -> None:
        super().__init__(f"Tick {tick_id} failed at stage '{stage}': {cause}")
        self.tick_id = tick_id
        self.stage = stage
        self.cause = cause


def _format_sim_timestamp(sim_day: int, minute_of_day: int) -> str:
    extra_days, rem = divmod(max(0, minute_of_day), 1440)
    day = sim_day + extra_days
    hour, minute = divmod(rem, 60)
    return f"Day {day:04d} {hour:02d}:{minute:02d}"


def _parse_minute_for_day(sim_timestamp: str, expected_day: int) -> int | None:
    match = _TS_RE.match(sim_timestamp.strip())
    if not match:
        return None
    day, hour, minute = int(match.group(1)), int(match.group(2)), int(match.group(3))
    if day != expected_day:
        return None
    return hour * 60 + minute


def _get_latest_minute_on_day(db: Database, project_id: str, sim_day: int) -> int | None:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT sim_timestamp FROM content_nodes WHERE project_id = ? AND sim_day = ?",
            (project_id, sim_day),
        ).fetchall()
    latest: int | None = None
    for row in rows:
        m = _parse_minute_for_day(row["sim_timestamp"], sim_day)
        if m is not None and (latest is None or m > latest):
            latest = m
    return latest


def _stage_schedule(
    stage: str,
    count: int,
    *,
    start_sim_day: int,
    advance_clock: bool,
    anchor_minute: int,
) -> tuple[int, list[str]]:
    """Return (sim_day, [sim_timestamp, ...]) for a stage with strict chronological ordering."""
    if count <= 0:
        return start_sim_day, []

    if not advance_clock:
        # Same-day multi-drop mode: all waves pinned strictly to start_sim_day,
        # compressed monotonically after anchor_minute.
        stage_offsets = {
            "megathread": (5, 8),
            "wave_1a": (10, 18),
            "wave_1b": (20, 32),
            "wave_2a": (35, 50),
            "wave_2b": (52, 65),
            "wave_3": (68, 80),
        }
        lo_off, hi_off = stage_offsets.get(stage, (5, 15))
        start_m = min(1425, anchor_minute + lo_off)
        end_m = min(1438, max(start_m, anchor_minute + hi_off))
        step = (end_m - start_m) / max(1, count)
        timestamps = [
            _format_sim_timestamp(start_sim_day, min(1439, int(round(start_m + i * step))))
            for i in range(count)
        ]
        return start_sim_day, timestamps

    # Normal +1 day release cycle
    if stage == "megathread":
        return start_sim_day, [_format_sim_timestamp(start_sim_day, min(1430, anchor_minute))]
    if stage == "wave_1a":
        lo, hi = anchor_minute + 15, anchor_minute + 45
        step = (hi - lo) / max(1, count)
        return start_sim_day, [
            _format_sim_timestamp(start_sim_day, int(round(lo + i * step)))
            for i in range(count)
        ]
    if stage == "wave_1b":
        lo, hi = anchor_minute + 60, anchor_minute + 150
        step = (hi - lo) / max(1, count)
        return start_sim_day, [
            _format_sim_timestamp(start_sim_day, int(round(lo + i * step)))
            for i in range(count)
        ]
    if stage == "wave_2a":
        lo, hi = anchor_minute + 180, anchor_minute + 300
        step = (hi - lo) / max(1, count)
        return start_sim_day, [
            _format_sim_timestamp(start_sim_day, int(round(lo + i * step)))
            for i in range(count)
        ]
    if stage == "wave_2b":
        day = start_sim_day + 1
        lo, hi = 8 * 60, 11 * 60 + 30
        step = (hi - lo) / max(1, count)
        return day, [
            _format_sim_timestamp(day, int(round(lo + i * step)))
            for i in range(count)
        ]
    # wave_3
    day = start_sim_day + 1
    lo, hi = 13 * 60, 18 * 60
    step = (hi - lo) / max(1, count)
    return day, [
        _format_sim_timestamp(day, int(round(lo + i * step)))
        for i in range(count)
    ]


def _schedule_time_skip_round1(
    count: int,
    *,
    start_sim_day: int,
    end_sim_day: int,
    rng: random.Random,
) -> list[tuple[int, int, str]]:
    """Return sorted, strictly unique (sim_day, minute, sim_timestamp) slots across [start+1, end]."""
    if count <= 0:
        return []
    first_day = min(end_sim_day, start_sim_day + 1)
    span = max(1, end_sim_day - first_day + 1)
    days_pool = [first_day + i for i in range(span)]
    weights = [
        math.exp(-0.85 * i / max(1, span - 1)) if span > 1 else 1.0
        for i in range(span)
    ]
    chosen_days = rng.choices(days_pool, weights=weights, k=count)

    # Guarantee multi-day spread when delta_days >= 2 and count >= 2
    target_distinct = min(span, count, 3)
    if len(set(chosen_days)) < target_distinct:
        spread_indices = [
            int(round(i * (span - 1) / max(1, target_distinct - 1)))
            for i in range(target_distinct)
        ]
        for idx, day_idx in enumerate(spread_indices):
            chosen_days[idx] = first_day + day_idx

    used: set[tuple[int, int]] = set()
    slots: list[tuple[int, int]] = []
    for day in chosen_days:
        hi_min = 20 * 60 if day == end_sim_day else 21 * 60 + 30
        minute = rng.randint(8 * 60, hi_min)
        while (day, minute) in used:
            minute += rng.randint(1, 3)
            if minute > hi_min:
                if day < end_sim_day:
                    day += 1
                    hi_min = 20 * 60 if day == end_sim_day else 21 * 60 + 30
                    minute = 8 * 60
                else:
                    minute = 8 * 60
                    while (day, minute) in used and minute < 22 * 60:
                        minute += 1
                    break
        used.add((day, minute))
        slots.append((day, minute))

    slots.sort()
    return [(d, m, _format_sim_timestamp(d, m)) for d, m in slots]


def _schedule_time_skip_reply(
    parent_day: int,
    parent_min: int,
    *,
    max_day: int,
    used_slots: set[tuple[int, int]],
    rng: random.Random,
) -> tuple[int, int, str]:
    """Schedule a Round 2 hiatus reply strictly after its target with zero timestamp collisions."""
    if parent_day < max_day and rng.random() < 0.30:
        day = parent_day + 1
        minute = rng.randint(8 * 60 + 30, 21 * 60)
    else:
        offset = rng.randint(15, 180)
        cand_min = parent_min + offset
        if cand_min <= 1435:
            day = parent_day
            minute = cand_min
        elif parent_day < max_day:
            day = parent_day + 1
            minute = rng.randint(8 * 60 + 15, 13 * 60)
        else:
            day = parent_day
            minute = min(1439, max(parent_min + 1, 1435))

    # Enforce strict (day, minute) > (parent_day, parent_min) and uniqueness
    if (day, minute) <= (parent_day, parent_min):
        if parent_min < 1439:
            day, minute = parent_day, parent_min + 1
        elif parent_day < max_day:
            day, minute = parent_day + 1, 8 * 60

    while (day, minute) in used_slots:
        if minute < 1439:
            minute += 1
        elif day < max_day:
            day += 1
            minute = 8 * 60
        else:
            break

    used_slots.add((day, minute))
    return day, minute, _format_sim_timestamp(day, minute)


def _is_standout_cross_platform_candidate(
    node: ContentNode, median_engagement: float
) -> bool:
    """Return True only for standout locked, ratioed, or high-engagement posts."""
    if node.payload.is_megathread or node.node_type == "mod_notice" or node.status == "removed":
        return False
    if node.status == "locked":
        return True
    m = node.metrics
    engagement = (
        m.likes
        + m.replies_count * 2
        + (m.quotes_count or 0) * 2
        + (m.reposts or 0)
    )
    is_ratioed = (
        m.replies_count >= 2
        and (m.replies_count + (m.quotes_count or 0)) > max(2, m.likes)
    ) or ((m.dislikes or 0) >= max(2, m.likes))
    return is_ratioed or engagement >= max(6.0, median_engagement * 1.5)


class SimulationEngine:
    def __init__(
        self,
        db: Database,
        router: LLMRouter,
        *,
        registry: CartridgeRegistry | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.db = db
        self.router = router
        self.registry = registry if registry is not None else get_registry()
        self.rng = rng if rng is not None else random.Random()

    async def run_chapter_drop(
        self,
        project_id: str,
        *,
        title: str,
        raw_text: str,
        author_note: str = "",
        days_since_last_chapter_override: int | None = None,
        advance_clock: bool = True,
    ) -> SimulationTick:
        project = self.db.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")

        next_chapter_num = project.last_chapter_num + 1
        if days_since_last_chapter_override is not None and next_chapter_num > 1:
            start_sim_day = max(
                project.sim_day,
                project.last_chapter_sim_day + days_since_last_chapter_override,
            )
        else:
            start_sim_day = project.sim_day

        days_since_last = (
            0
            if next_chapter_num == 1
            else max(0, start_sim_day - project.last_chapter_sim_day)
        )
        tick_sim_day = start_sim_day + 1 if advance_clock else start_sim_day

        prior_chapters = self.db.list_chapters(project_id)
        author_user = self.db.get_human_author(project_id)
        author_nodes = [
            n
            for n in self.db.list_content_nodes(project_id)
            if n.author_id == author_user.id and n.sim_day >= project.last_chapter_sim_day
        ]
        cadence_trend = build_cadence_trend(
            prior_chapters,
            current_word_count=len(raw_text.split()),
            days_since_last_chapter=days_since_last,
            recent_human_author_posts=len(author_nodes),
        )

        tick = self.db.create_tick(
            project_id=project_id,
            tick_type="chapter_drop",
            start_sim_day=start_sim_day,
            sim_day=tick_sim_day,
            chapter_num=next_chapter_num,
            metadata=TickMetadata(
                days_since_last_chapter=days_since_last,
                cadence_trend=cadence_trend,
                advance_clock=advance_clock,
            ),
        )
        return await self._run_chapter_drop_pipeline(
            tick, chapter_input=(title, raw_text, author_note)
        )

    def publish_chapter_silent(
        self,
        project_id: str,
        *,
        title: str,
        raw_text: str,
        author_note: str = "",
        days_since_last_chapter_override: int | None = None,
    ) -> Chapter:
        """Publish a verbatim chapter without running any LLM wave calls."""
        return self.db.publish_chapter_silent_tx(
            project_id,
            title=title,
            raw_text=raw_text,
            author_note=author_note,
            days_since_last_chapter_override=days_since_last_chapter_override,
        )

    async def publish_draft(
        self,
        project_id: str,
        draft_id: str,
        *,
        simulate: bool = True,
        days_since_last_chapter_override: int | None = None,
        advance_clock: bool = True,
    ) -> dict[str, Any]:
        draft = self.db.get_chapter_draft(project_id, draft_id)
        if draft is None:
            raise KeyError(f"Unknown draft ({project_id!r}, {draft_id!r})")

        if not simulate:
            chapter = self.publish_chapter_silent(
                project_id,
                title=draft.title,
                raw_text=draft.raw_text,
                author_note=draft.author_note,
                days_since_last_chapter_override=days_since_last_chapter_override,
            )
            self.db.delete_chapter_draft(project_id, draft_id)
            return {"chapter": chapter, "tick": None}

        tick = await self.run_chapter_drop(
            project_id,
            title=draft.title,
            raw_text=draft.raw_text,
            author_note=draft.author_note,
            days_since_last_chapter_override=days_since_last_chapter_override,
            advance_clock=advance_clock,
        )
        chapter = (
            self.db.get_chapter(project_id, tick.chapter_num)
            if tick.chapter_num is not None
            else None
        )
        self.db.delete_chapter_draft(project_id, draft_id)
        return {"chapter": chapter, "tick": tick}

    async def publish_drafts_post_canon(
        self,
        project_id: str,
        draft_ids: list[str] | None = None,
        *,
        days_between_chapters: int = 3,
    ) -> dict[str, Any]:
        project = self.db.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")

        if draft_ids:
            seen: set[str] = set()
            selected = []
            for did in draft_ids:
                if did in seen:
                    raise ValueError(f"Duplicate draft_id: {did!r}")
                seen.add(did)
                d = self.db.get_chapter_draft(project_id, did)
                if d is None:
                    raise KeyError(f"Unknown draft ({project_id!r}, {did!r})")
                selected.append(d)
        else:
            selected = self.db.list_chapter_drafts(project_id)

        if not selected:
            raise ValueError("No drafts available for Post-Canon publish")

        silent_chapters: list[Chapter] = []
        for draft in selected[:-1]:
            ch = self.publish_chapter_silent(
                project_id,
                title=draft.title,
                raw_text=draft.raw_text,
                author_note=draft.author_note,
                days_since_last_chapter_override=days_between_chapters,
            )
            self.db.delete_chapter_draft(project_id, draft.id)
            silent_chapters.append(ch)

        final_draft = selected[-1]
        refreshed_proj = self.db.get_project(project_id)
        has_prior = bool(refreshed_proj and refreshed_proj.last_chapter_num > 0)
        tick = await self.run_chapter_drop(
            project_id,
            title=final_draft.title,
            raw_text=final_draft.raw_text,
            author_note=final_draft.author_note,
            days_since_last_chapter_override=days_between_chapters if has_prior else None,
            advance_clock=True,
        )
        final_chapter = (
            self.db.get_chapter(project_id, tick.chapter_num)
            if tick.chapter_num is not None
            else None
        )
        self.db.delete_chapter_draft(project_id, final_draft.id)
        return {
            "silent_chapters": silent_chapters,
            "final_chapter": final_chapter,
            "tick": tick,
        }

    async def resume_tick(
        self,
        tick_id: str,
        *,
        chapter_input: tuple[str, str, str] | None = None,
    ) -> SimulationTick:
        tick = self.db.get_tick(tick_id)
        if tick is None:
            raise KeyError(f"Unknown tick_id: {tick_id!r}")
        if tick.status == "completed":
            return tick

        self.db.cleanup_orphaned_stage_nodes(tick.id, tick.last_completed_stage)
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE simulation_ticks SET status = 'running' WHERE id = ?",
                (tick.id,),
            )
        refreshed = self.db.get_tick(tick.id)
        assert refreshed is not None
        if refreshed.tick_type == "time_skip":
            return await self._run_time_skip_pipeline(refreshed)
        if refreshed.tick_type == "human_intervention":
            return await self._run_human_intervention_pipeline(refreshed)
        return await self._run_chapter_drop_pipeline(
            refreshed, chapter_input=chapter_input
        )

    def _pick_burst_users(
        self,
        pool: Sequence[User],
        count: int,
        *,
        author_counts: Mapping[str, int],
        per_tick_cap: int,
        exclude_ids: set[str] | None = None,
    ) -> list[User]:
        excluded = exclude_ids or set()
        elig = [
            u
            for u in pool
            if u.id not in excluded and author_counts.get(u.id, 0) < per_tick_cap
        ]
        elig.sort(
            key=lambda u: (
                author_counts.get(u.id, 0),
                -u.activity_drive * 0.3 + self.rng.random(),
            )
        )
        return elig[:count]

    def _build_burst_timestamps(
        self,
        sim_day: int,
        start_min: int,
        count: int,
        *,
        step_lo: int = 1,
        step_hi: int = 3,
    ) -> list[str]:
        cur = min(1430, max(0, start_min))
        out: list[str] = []
        for _ in range(max(1, count)):
            out.append(_format_sim_timestamp(sim_day, min(1439, cur)))
            cur = min(1439, cur + self.rng.randint(step_lo, step_hi))
        return out

    def _pick_user_platform_and_space(
        self,
        user: User,
        spaces_by_id: Mapping[str, Space],
    ) -> tuple[PlatformCartridge, Space] | None:
        candidates = [
            spaces_by_id[sid]
            for sid in user.active_spaces
            if sid in spaces_by_id and spaces_by_id[sid].is_active
        ]
        if not candidates:
            return None
        space = self.rng.choice(candidates)
        return self.registry.get(space.platform_id), space

    def _sample_participants(
        self,
        active_sim_users: Sequence[User],
        count: int,
        *,
        newcomer_share: float,
        current_chapter_num: int,
        exclude_ids: set[str] | None = None,
        tick_author_counts: Mapping[str, int] | None = None,
        max_per_tick: int | None = None,
    ) -> list[User]:
        excluded = exclude_ids or set()
        pool = [u for u in active_sim_users if u.id not in excluded]
        if not pool or count <= 0:
            return []

        counts = tick_author_counts or {}

        def _pick_weighted(items: list[User], weights: list[float], k: int) -> list[User]:
            rem_pool = list(items)
            rem_weights = list(weights)
            out: list[User] = []
            for _ in range(min(len(rem_pool), k)):
                picked = self.rng.choices(rem_pool, weights=rem_weights, k=1)[0]
                idx = rem_pool.index(picked)
                out.append(picked)
                rem_pool.pop(idx)
                rem_weights.pop(idx)
            return out

        def _select_from_pool(subpool: list[User], target_k: int) -> list[User]:
            if not subpool or target_k <= 0:
                return []
            newcomers = [u for u in subpool if u.joined_chapter == current_chapter_num]
            regulars = [u for u in subpool if u.joined_chapter < current_chapter_num]

            target_new = min(len(newcomers), round(target_k * newcomer_share))
            out: list[User] = []
            if target_new > 0:
                new_weights = [
                    0.30 if counts.get(u.id, 0) > 0 else 1.0 for u in newcomers
                ]
                out.extend(_pick_weighted(newcomers, new_weights, target_new))

            remaining_needed = target_k - len(out)
            if remaining_needed > 0 and regulars:
                reg_weights = [
                    (0.35 + 0.65 * (max(0.05, u.activity_drive) ** 0.7))
                    * (0.30 if counts.get(u.id, 0) > 0 else 1.0)
                    for u in regulars
                ]
                out.extend(_pick_weighted(regulars, reg_weights, remaining_needed))

            still_needed = target_k - len(out)
            if still_needed > 0:
                out_ids = {u.id for u in out}
                leftover = [u for u in subpool if u.id not in out_ids]
                if leftover:
                    left_weights = [
                        0.30 if counts.get(u.id, 0) > 0 else 1.0 for u in leftover
                    ]
                    out.extend(_pick_weighted(leftover, left_weights, still_needed))
            return out

        if max_per_tick is not None and tick_author_counts is not None:
            primary_pool = [u for u in pool if counts.get(u.id, 0) < max_per_tick]
            chosen = _select_from_pool(primary_pool, count)
            if len(chosen) < count:
                chosen_ids = {u.id for u in chosen}
                overflow = [u for u in pool if u.id not in chosen_ids]
                overflow.sort(key=lambda u: (counts.get(u.id, 0), self.rng.random()))
                chosen.extend(overflow[: count - len(chosen)])
            return chosen

        return _select_from_pool(pool, count)

    async def _run_chapter_drop_pipeline(
        self,
        tick: SimulationTick,
        *,
        chapter_input: tuple[str, str, str] | None = None,
    ) -> SimulationTick:
        stages = CANONICAL_STAGES["chapter_drop"]
        last_idx = (
            stages.index(tick.last_completed_stage)
            if tick.last_completed_stage
            else -1
        )

        def _should_run(stage: str) -> bool:
            return stages.index(stage) > last_idx

        tracker = self.router.create_usage_tracker()
        current_stage = "init"
        cartridges = {c.platform_id: c for c in self.registry.list_all()}
        advance_clock = tick.metadata.advance_clock

        # Compute anchor minute strictly after any existing nodes on start_sim_day
        latest_min = _get_latest_minute_on_day(
            self.db, tick.project_id, tick.start_sim_day
        )
        anchor_minute = (
            latest_min + 5
            if (not advance_clock and latest_min is not None)
            else (max(9 * 60, latest_min + 10) if latest_min is not None else 9 * 60)
        )

        try:
            async with self.router.cache_session(tracker) as session:
                # 1. Stage 'signals'
                if _should_run("signals"):
                    current_stage = "signals"
                    if chapter_input is None:
                        raise ValueError(
                            "chapter_input is required to resume before 'signals' completes"
                        )
                    ch_title, ch_raw_text, ch_author_note = chapter_input
                    project = self.db.get_project(tick.project_id)
                    assert project is not None
                    chapter_num = tick.chapter_num or (project.last_chapter_num + 1)
                    extracted_signals, updated_hist = await extract_chapter_signals(
                        self.router,
                        chapter_num=chapter_num,
                        title=ch_title,
                        raw_text=ch_raw_text,
                        author_note=ch_author_note,
                        work_type=project.work_type,
                        fandom_context=project.fandom_context,
                        historical=project.historical_signals,
                        tracker=tracker,
                    )
                    new_meta = tick.metadata.model_copy(
                        update={"drift_score": extracted_signals.drift_score}
                    )
                    word_count = len(ch_raw_text.split())
                    chapter_id = uuid.uuid4().hex
                    with self.db.transaction() as conn:
                        conn.execute(
                            """
                            INSERT INTO chapters (
                                id, project_id, chapter_num, title, raw_text, word_count,
                                author_note, signals_json, metrics_json, published_sim_day
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}', ?)
                            """,
                            (
                                chapter_id,
                                project.id,
                                chapter_num,
                                ch_title,
                                ch_raw_text,
                                word_count,
                                ch_author_note,
                                extracted_signals.model_dump_json(),
                                tick.start_sim_day,
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE projects
                            SET sim_day = ?, last_chapter_num = ?, last_chapter_sim_day = ?,
                                historical_signals_json = ?
                            WHERE id = ?
                            """,
                            (
                                tick.start_sim_day,
                                chapter_num,
                                tick.start_sim_day,
                                updated_hist.model_dump_json(),
                                project.id,
                            ),
                        )
                        conn.execute(
                            """
                            UPDATE simulation_ticks
                            SET last_completed_stage = 'signals', metadata_json = ?
                            WHERE id = ?
                            """,
                            (new_meta.model_dump_json(), tick.id),
                        )
                    tick = self.db.get_tick(tick.id)  # type: ignore[assignment]
                    assert tick is not None

                project = self.db.get_project(tick.project_id)
                assert project is not None
                chapter_num = tick.chapter_num or project.last_chapter_num
                latest_chapter = self.db.get_chapter(project.id, chapter_num)
                assert latest_chapter is not None

                # 2. Stage 'spawn'
                if _should_run("spawn"):
                    current_stage = "spawn"
                    prior_ts_days = [
                        t.sim_day
                        for t in self.db.list_ticks(project.id)
                        if t.tick_type == "time_skip" and t.status == "completed"
                    ]
                    latest_ts_day = max(prior_ts_days, default=0)
                    prev_ch = (
                        self.db.get_chapter(project.id, chapter_num - 1)
                        if chapter_num > 1
                        else None
                    )
                    prev_ch_day = prev_ch.published_sim_day if prev_ch is not None else 0
                    if latest_ts_day > prev_ch_day:
                        unaccounted_gap = max(0, tick.start_sim_day - latest_ts_day)
                    else:
                        unaccounted_gap = tick.metadata.days_since_last_chapter
                    dyn_res = update_project_dynamics(
                        project.dynamics,
                        latest_chapter.signals,
                        scale_preset=project.scale_preset,
                        chapter_num=chapter_num,
                        days_since_last_chapter=tick.metadata.days_since_last_chapter,
                        unaccounted_gap_days=unaccounted_gap,
                        rng=self.rng,
                    )
                    all_users = self.db.list_users(project.id)
                    active_sim_before = [
                        u for u in all_users if u.account_role == "sim" and not u.is_dormant
                    ]
                    budget = compute_participation_budget(
                        dyn_res.dynamics,
                        active_sim_count=len(active_sim_before),
                        catalysts=dyn_res.catalysts,
                        chapter_num=chapter_num,
                        rng=self.rng,
                    )
                    cast_res = manage_active_cast(
                        all_users,
                        dynamics=dyn_res.dynamics,
                        catalysts=dyn_res.catalysts,
                        days_since_last_chapter=tick.metadata.days_since_last_chapter,
                        rng=self.rng,
                    )
                    dormant_set = set(cast_res.rotated_dormant_ids)
                    reawakened_set = set(cast_res.reawakened_ids)
                    active_after_cast = [
                        u.model_copy(update={"is_dormant": False})
                        if u.id in reawakened_set
                        else u
                        for u in all_users
                        if u.account_role == "sim"
                        and (
                            (not u.is_dormant and u.id not in dormant_set)
                            or u.id in reawakened_set
                        )
                    ]
                    rs_res = evolve_reading_states(
                        active_after_cast,
                        current_chapter_num=chapter_num,
                        dynamics=dyn_res.dynamics,
                        drift_score=latest_chapter.signals.drift_score,
                        days_since_last_chapter=tick.metadata.days_since_last_chapter,
                        catalysts=dyn_res.catalysts,
                        rng=self.rng,
                    )

                    spaces = self.db.list_spaces(project.id, active_only=True)
                    default_spaces_by_platform: dict[str, list[str]] = defaultdict(list)
                    for sp in spaces:
                        if sp.is_default:
                            default_spaces_by_platform[sp.platform_id].append(sp.space_id)

                    spawned_users = await spawn_user_cohort(
                        self.router,
                        project=project,
                        signals=latest_chapter.signals,
                        count=budget.spawn_count,
                        current_chapter_num=chapter_num,
                        current_sim_day=tick.start_sim_day,
                        checkpoint_k=rs_res.checkpoint_k,
                        existing_users=all_users,
                        default_spaces_by_platform=default_spaces_by_platform,
                        registry=self.registry,
                        tracker=tracker,
                        rng=self.rng,
                    )

                    mod_changes = assign_space_moderators(
                        [*active_after_cast, *spawned_users],
                        spaces,
                        cartridges,
                    )

                    budget_dict = {
                        "total_participants": budget.total_participants,
                        "wave_1_count": budget.wave_1_count,
                        "wave_1a_count": budget.wave_1a_count,
                        "wave_1b_count": budget.wave_1b_count,
                        "wave_2a_count": budget.wave_2a_count,
                        "wave_2b_count": budget.wave_2b_count,
                        "wave_3_count": budget.wave_3_count,
                        "newcomer_share": budget.newcomer_share,
                        "spawn_count": budget.spawn_count,
                    }
                    caught_up_ids = sorted(
                        {
                            *(
                                uid
                                for uid, rs in rs_res.updated_states.items()
                                if rs.status == "caught_up"
                            ),
                            *(
                                u.id
                                for u in spawned_users
                                if u.reading_state is not None
                                and u.reading_state.status == "caught_up"
                            ),
                        }
                    )
                    new_cache_stats = dict(tick.metadata.cache_stats)
                    new_cache_stats["checkpoint_k"] = rs_res.checkpoint_k
                    new_cache_stats["budget"] = budget_dict
                    new_cache_stats["caught_up_user_ids"] = caught_up_ids
                    new_meta = tick.metadata.model_copy(
                        update={
                            "catalysts": dyn_res.catalysts,
                            "cache_stats": new_cache_stats,
                        }
                    )

                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE projects SET dynamics_json = ? WHERE id = ?",
                            (dyn_res.dynamics.model_dump_json(), project.id),
                        )
                        conn.execute(
                            "UPDATE chapters SET metrics_json = ? WHERE id = ?",
                            (dyn_res.chapter_metrics.model_dump_json(), latest_chapter.id),
                        )
                        for uid in cast_res.rotated_dormant_ids:
                            conn.execute(
                                """
                                UPDATE users
                                SET is_dormant = 1, is_mod_spaces_json = '[]'
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (uid, project.id),
                            )
                        for uid in cast_res.reawakened_ids:
                            conn.execute(
                                """
                                UPDATE users SET is_dormant = 0
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (uid, project.id),
                            )
                        for uid, rs in rs_res.updated_states.items():
                            conn.execute(
                                """
                                UPDATE users SET reading_state_json = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (rs.model_dump_json(), uid, project.id),
                            )
                        for new_u in spawned_users:
                            self.db._insert_user_conn(conn, new_u)
                        for uid, mod_spaces in mod_changes.items():
                            conn.execute(
                                """
                                UPDATE users SET is_mod_spaces_json = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (json.dumps(mod_spaces), uid, project.id),
                            )
                        conn.execute(
                            """
                            UPDATE simulation_ticks
                            SET last_completed_stage = 'spawn', metadata_json = ?
                            WHERE id = ?
                            """,
                            (new_meta.model_dump_json(), tick.id),
                        )
                    tick = self.db.get_tick(tick.id)  # type: ignore[assignment]
                    assert tick is not None

                # Reload state after 'spawn' (works identically on fresh run & crash resume)
                project = self.db.get_project(tick.project_id)
                assert project is not None
                active_sim_users = self.db.list_sim_users(project.id, active_only=True)
                spaces = self.db.list_spaces(project.id, active_only=True)
                spaces_by_id = {s.space_id: s for s in spaces}
                zeitgeist_rec = self.db.get_zeitgeist(project.id)
                zeitgeist = zeitgeist_rec.state if zeitgeist_rec else ZeitgeistState()
                eras = self.db.list_eras(project.id)
                all_users_for_handles = self.db.list_users(project.id)
                handle_by_id = {u.id: u.handle for u in all_users_for_handles}
                all_relationships = self.db.list_project_relationships(project.id)
                rels_by_user: dict[str, list[UserRelationship]] = defaultdict(list)
                for rel in all_relationships:
                    rels_by_user[rel.user_a_id].append(rel)
                checkpoint_k: int | None = tick.metadata.cache_stats.get("checkpoint_k")
                saved_budget = tick.metadata.cache_stats.get("budget")
                if isinstance(saved_budget, dict):
                    budget = ParticipationBudget(**saved_budget)
                else:
                    budget = compute_participation_budget(
                        project.dynamics,
                        active_sim_count=len(active_sim_users),
                        catalysts=tick.metadata.catalysts,
                        chapter_num=chapter_num,
                        rng=self.rng,
                    )

                # Warm verbatim story cache (+ optional checkpoint K cache) if any wave remains
                full_cache: StoryCacheHandle | None = None
                cp_cache: StoryCacheHandle | None = None
                if any(_should_run(s) for s in ("wave_1a", "wave_1b", "wave_2a", "wave_2b")):
                    chapters_up_to_n = self.db.list_chapters(
                        project.id, up_to_chapter_num=chapter_num
                    )
                    full_cache = await session.warm_full_story(
                        chapters_up_to_n,
                        work_type=project.work_type,
                        fandom_context=project.fandom_context,
                    )
                    if chapter_num > 1 and checkpoint_k is not None:
                        behind_at_k = sum(
                            1
                            for u in active_sim_users
                            if u.reading_state is not None
                            and u.reading_state.status == "behind"
                            and u.reading_state.last_chapter_read == checkpoint_k
                        )
                        cp_cache = await session.warm_checkpoint(
                            chapters_up_to_n,
                            checkpoint_k,
                            chapter_num,
                            participating_behind_count=behind_at_k,
                            work_type=project.work_type,
                            fandom_context=project.fandom_context,
                        )

                # 3. Stage 'megathread'
                if _should_run("megathread"):
                    current_stage = "megathread"
                    system_user = self.db.get_system_user(project.id)
                    mega_day, mega_ts_list = _stage_schedule(
                        "megathread",
                        1,
                        start_sim_day=tick.start_sim_day,
                        advance_clock=advance_clock,
                        anchor_minute=anchor_minute,
                    )
                    mega_ts = mega_ts_list[0]
                    mega_nodes: list[ContentNode] = []
                    for sp in spaces:
                        cart = cartridges[sp.platform_id]
                        if (
                            cart.spawns_chapter_megathread
                            and project.dynamics.visibility >= cart.megathread_min_visibility
                        ):
                            has_members = any(
                                sp.space_id in u.active_spaces for u in active_sim_users
                            )
                            if not has_members:
                                continue
                            space_mods = sorted(
                                [
                                    u
                                    for u in active_sim_users
                                    if sp.space_id in u.is_mod_spaces
                                ],
                                key=lambda u: u.handle,
                            )
                            mega_author_id = (
                                space_mods[0].id if space_mods else system_user.id
                            )
                            nid = uuid.uuid4().hex
                            raw_ch_title = latest_chapter.title.strip()
                            stripped_ch_title = re.sub(
                                rf"^\s*chapter\s+{chapter_num}\s*[:\-–—]?\s*",
                                "",
                                raw_ch_title,
                                flags=re.IGNORECASE,
                            ).strip()
                            if stripped_ch_title:
                                title_str = cart.megathread_title_template.format(
                                    chapter_num=chapter_num, title=stripped_ch_title
                                )
                                mega_body = (
                                    f"Official discussion thread for Chapter {chapter_num}: {stripped_ch_title}."
                                )
                            else:
                                title_str = re.sub(
                                    r"\s*:\s*\{title\}\s*$",
                                    "",
                                    cart.megathread_title_template,
                                ).format(chapter_num=chapter_num, title="")
                                mega_body = f"Official discussion thread for Chapter {chapter_num}."
                            mega_nodes.append(
                                ContentNode(
                                    id=nid,
                                    project_id=project.id,
                                    platform_id=cart.platform_id,
                                    space_id=sp.space_id,
                                    parent_id=None,
                                    root_id=nid,
                                    node_type="thread",
                                    author_id=mega_author_id,
                                    tick_id=tick.id,
                                    stage="megathread",
                                    sim_day=mega_day,
                                    sim_timestamp=mega_ts,
                                    payload=ContentNodePayload(
                                        title=title_str,
                                        body=mega_body,
                                        tags=["discussion", f"chapter_{chapter_num}"],
                                        is_megathread=True,
                                    ),
                                    metrics=ContentNodeMetrics(),
                                    status="active",
                                )
                            )
                    self.db.commit_stage_nodes(tick.id, "megathread", mega_nodes)

                mega_by_space = {
                    n.space_id: n
                    for n in self.db.list_content_nodes(
                        project.id, tick_id=tick.id, stage="megathread"
                    )
                }

                per_tick_cap = 3 if len(active_sim_users) <= 12 else 2
                mega_cap = per_tick_cap + 2
                chapter_anchors = list(latest_chapter.signals.focal_anchors)
                if chapter_anchors:
                    self.rng.shuffle(chapter_anchors)
                anchor_cursor = 0
                used_anchor_by_user: dict[str, set[str]] = defaultdict(set)

                def _pick_anchor(uid: str) -> str | None:
                    nonlocal anchor_cursor
                    if not chapter_anchors:
                        return None
                    used = used_anchor_by_user[uid]
                    for offset in range(len(chapter_anchors)):
                        cand = chapter_anchors[(anchor_cursor + offset) % len(chapter_anchors)]
                        if cand not in used:
                            anchor_cursor = (anchor_cursor + offset + 1) % len(chapter_anchors)
                            used.add(cand)
                            return cand
                    cand = chapter_anchors[anchor_cursor % len(chapter_anchors)]
                    anchor_cursor = (anchor_cursor + 1) % len(chapter_anchors)
                    return cand

                def _current_tick_author_counts() -> Counter[str]:
                    return Counter(
                        n.author_id
                        for n in self.db.list_content_nodes(project.id, tick_id=tick.id)
                        if not n.payload.is_megathread and n.node_type != "mod_notice"
                    )

                # 4. Stage 'wave_1a'
                if _should_run("wave_1a"):
                    current_stage = "wave_1a"
                    if budget.wave_1a_count <= 0:
                        self.db.commit_stage_nodes(tick.id, "wave_1a", [])
                    else:
                        w1a_counts = _current_tick_author_counts()
                        w1a_users = self._sample_participants(
                            active_sim_users,
                            budget.wave_1a_count,
                            newcomer_share=budget.newcomer_share,
                            current_chapter_num=chapter_num,
                            tick_author_counts=w1a_counts,
                            max_per_tick=per_tick_cap,
                        )
                        w1a_prompts: list[BrokeredPrompt] = []
                        for u in w1a_users:
                            picked = self._pick_user_platform_and_space(u, spaces_by_id)
                            if picked is None:
                                continue
                            cart, sp = picked
                            access = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_1a",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                rng=self.rng,
                            )
                            mega_node = mega_by_space.get(sp.space_id)
                            if (
                                mega_node is not None
                                and can_participate_in_chapter_megathread(u)
                                and self.rng.random() < cart.megathread_reply_share
                            ):
                                ntype: NodeType = "reply"
                                target_node = mega_node
                            else:
                                ntype = sample_node_type_for_wave(
                                    u,
                                    cart,
                                    "wave_1a",
                                    visibility=project.dynamics.visibility,
                                    chapter_num=max(1, chapter_num),
                                    rng=self.rng,
                                )
                                target_node = None
                            reg = compute_momentary_register(
                                u,
                                cart,
                                is_reply=(ntype == "reply"),
                                node_type=ntype,
                                rng=self.rng,
                            )
                            w1a_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=ntype,
                                    wave_stage="wave_1a",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.start_sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    has_author_note=bool(latest_chapter.author_note.strip()),
                                    target_node=target_node,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    focal_anchor=(
                                        _pick_anchor(u.id)
                                        if can_receive_wave_1a_snippets(u)
                                        else None
                                    ),
                                )
                            )
                        w1a_day, w1a_ts = _stage_schedule(
                            "wave_1a",
                            len(w1a_prompts),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w1a_nodes = await generate_wave_nodes(
                            self.router,
                            w1a_prompts,
                            tick_id=tick.id,
                            stage="wave_1a",
                            sim_day=w1a_day,
                            timestamps=w1a_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                        )
                        self.db.commit_stage_nodes(tick.id, "wave_1a", w1a_nodes)

                # 5. Stage 'wave_1b' (+ Metric Pass 1 atomic commit)
                if _should_run("wave_1b"):
                    current_stage = "wave_1b"
                    w1a_existing = self.db.list_content_nodes(
                        project.id, tick_id=tick.id, stage="wave_1a"
                    )
                    w1a_authors = {n.author_id for n in w1a_existing}
                    openers_w1a = extract_overused_openers(w1a_existing)
                    w1b_reader_pool = [
                        u
                        for u in active_sim_users
                        if u.reading_state is not None
                        and u.reading_state.status in ("caught_up", "behind")
                    ]
                    w1b_counts = _current_tick_author_counts()
                    vis_now = project.dynamics.visibility

                    if vis_now < 0.15:
                        w1b_users = self._sample_participants(
                            w1b_reader_pool if w1b_reader_pool else active_sim_users,
                            budget.wave_1b_count,
                            newcomer_share=budget.newcomer_share,
                            current_chapter_num=chapter_num,
                            exclude_ids=w1a_authors,
                            tick_author_counts=w1b_counts,
                            max_per_tick=per_tick_cap,
                        )
                        w1b_prompts: list[BrokeredPrompt] = []
                        for u in w1b_users:
                            picked = self._pick_user_platform_and_space(u, spaces_by_id)
                            if picked is None:
                                continue
                            cart, sp = picked
                            access = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_1b",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                rng=self.rng,
                            )
                            mega_node = mega_by_space.get(sp.space_id)
                            if (
                                mega_node is not None
                                and can_participate_in_chapter_megathread(u)
                                and self.rng.random() < cart.megathread_reply_share
                            ):
                                ntype: NodeType = "reply"
                                target_node: ContentNode | None = mega_node
                            else:
                                ntype = sample_node_type_for_wave(
                                    u,
                                    cart,
                                    "wave_1b",
                                    visibility=vis_now,
                                    chapter_num=max(1, chapter_num),
                                    rng=self.rng,
                                )
                                target_node = None
                            reg = compute_momentary_register(
                                u,
                                cart,
                                is_reply=(ntype == "reply"),
                                node_type=ntype,
                                rng=self.rng,
                            )
                            snippets = (
                                [n for n in w1a_existing if n.space_id == sp.space_id][:5]
                                if can_receive_wave_1a_snippets(u)
                                else []
                            )
                            w1b_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=ntype,
                                    wave_stage="wave_1b",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.start_sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    has_author_note=bool(latest_chapter.author_note.strip()),
                                    wave_1a_snippets=snippets,
                                    overused_openers=openers_w1a,
                                    target_node=target_node,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    focal_anchor=(
                                        _pick_anchor(u.id)
                                        if can_receive_wave_1a_snippets(u)
                                        else None
                                    ),
                                )
                            )
                        w1b_day, w1b_ts = _stage_schedule(
                            "wave_1b",
                            len(w1b_prompts),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w1b_nodes = await generate_wave_nodes(
                            self.router,
                            w1b_prompts,
                            tick_id=tick.id,
                            stage="wave_1b",
                            sim_day=w1b_day,
                            timestamps=w1b_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                        )
                    else:
                        # Declarative per-platform ecology burst orchestration
                        w1b_single_prompts: list[BrokeredPrompt] = []
                        w1b_tb_specs: list[TimelineBurstSpec] = []
                        w1b_st_specs: list[NestedSubtreeSpec] = []
                        w1b_local_counts = Counter(w1b_counts)
                        w1b_used_in_stage: set[str] = set(w1a_authors)
                        author_roles_w1b = {u.id: u.account_role for u in all_users_for_handles}

                        for sp in spaces:
                            cart = cartridges[sp.platform_id]
                            sp_cu_pool = [
                                u
                                for u in active_sim_users
                                if sp.space_id in u.active_spaces
                                and can_participate_in_chapter_megathread(u)
                            ]
                            lo_sz, hi_sz = cart.burst_size_range

                            if cart.batch_burst_mode == "timeline_burst":
                                n_bursts = (
                                    3
                                    if vis_now < 0.45
                                    else (4 if vis_now < 0.68 else 6)
                                )
                                seeds = [
                                    n
                                    for n in w1a_existing
                                    if n.space_id == sp.space_id and n.status == "active"
                                ]
                                for _ in range(n_bursts):
                                    b_sz = self.rng.randint(lo_sz, hi_sz)
                                    chosen = self._pick_burst_users(
                                        sp_cu_pool,
                                        b_sz,
                                        author_counts=w1b_local_counts,
                                        per_tick_cap=per_tick_cap,
                                        exclude_ids=w1b_used_in_stage,
                                    )
                                    if len(chosen) < 2:
                                        chosen = self._pick_burst_users(
                                            sp_cu_pool,
                                            b_sz,
                                            author_counts=w1b_local_counts,
                                            per_tick_cap=per_tick_cap,
                                        )
                                    if len(chosen) < 2:
                                        break
                                    for cu in chosen:
                                        w1b_local_counts[cu.id] += 1
                                        w1b_used_in_stage.add(cu.id)
                                    focal_map = {
                                        cu.id: anc
                                        for cu in chosen
                                        if (anc := _pick_anchor(cu.id)) is not None
                                    }
                                    w1b_tb_specs.append(
                                        build_timeline_burst_prompt(
                                            project=project,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen,
                                            allowed_node_types=list(cart.allowed_node_types),
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=chapter_num,
                                            wave_stage="wave_1b",
                                            seed_nodes=seeds,
                                            handle_by_id=handle_by_id,
                                            overused_openers=openers_w1a,
                                            focal_anchor_by_user=focal_map or None,
                                            db=self.db,
                                            rng=self.rng,
                                        )
                                    )
                                # Optional same-tier behind==K burst (no wave_1a seeds!)
                                if chapter_num > 1 and checkpoint_k is not None:
                                    sp_bh_pool = [
                                        u
                                        for u in active_sim_users
                                        if sp.space_id in u.active_spaces
                                        and u.reading_state is not None
                                        and u.reading_state.status == "behind"
                                        and u.reading_state.last_chapter_read == checkpoint_k
                                    ]
                                    chosen_bh = self._pick_burst_users(
                                        sp_bh_pool,
                                        min(5, hi_sz),
                                        author_counts=w1b_local_counts,
                                        per_tick_cap=per_tick_cap,
                                        exclude_ids=w1b_used_in_stage,
                                    )
                                    if len(chosen_bh) >= 3:
                                        for bu in chosen_bh:
                                            w1b_local_counts[bu.id] += 1
                                            w1b_used_in_stage.add(bu.id)
                                        w1b_tb_specs.append(
                                            build_timeline_burst_prompt(
                                                project=project,
                                                cartridge=cart,
                                                space=sp,
                                                users=chosen_bh,
                                                allowed_node_types=[
                                                    nt
                                                    for nt in cart.allowed_node_types
                                                    if nt in ("post", "fanwork")
                                                ]
                                                or list(cart.allowed_node_types),
                                                cache_handle=cp_cache,
                                                allow_discourse_model=cp_cache is None,
                                                zeitgeist=zeitgeist,
                                                current_chapter_num=checkpoint_k,
                                                wave_stage="wave_1b",
                                                seed_nodes=[],
                                                handle_by_id=handle_by_id,
                                                db=self.db,
                                                rng=self.rng,
                                            )
                                        )
                            else:
                                # nested_subtree / flat_replies: standalone titled root threads + megathread subtree
                                n_standalone = (
                                    3
                                    if vis_now < 0.45
                                    else (4 if vis_now < 0.68 else 5)
                                )
                                standalone_users = self._pick_burst_users(
                                    sp_cu_pool,
                                    n_standalone,
                                    author_counts=w1b_local_counts,
                                    per_tick_cap=per_tick_cap,
                                    exclude_ids=w1b_used_in_stage,
                                )
                                for su in standalone_users:
                                    w1b_local_counts[su.id] += 1
                                    w1b_used_in_stage.add(su.id)
                                    ntype = sample_node_type_for_wave(
                                        su,
                                        cart,
                                        "wave_1b",
                                        visibility=vis_now,
                                        chapter_num=max(1, chapter_num),
                                        rng=self.rng,
                                    )
                                    access = resolve_story_access(
                                        su,
                                        current_chapter_num=chapter_num,
                                        wave_stage="wave_1b",
                                        full_story_cache=full_cache,
                                        checkpoint_cache=cp_cache,
                                        checkpoint_k=checkpoint_k,
                                        latest_chapter=latest_chapter,
                                        project=project,
                                        rng=self.rng,
                                    )
                                    reg = compute_momentary_register(
                                        su,
                                        cart,
                                        is_reply=False,
                                        node_type=ntype,
                                        rng=self.rng,
                                    )
                                    snippets = (
                                        [n for n in w1a_existing if n.space_id == sp.space_id][:5]
                                        if can_receive_wave_1a_snippets(su)
                                        else []
                                    )
                                    w1b_single_prompts.append(
                                        build_agent_prompt(
                                            db=self.db,
                                            project=project,
                                            user=su,
                                            cartridge=cart,
                                            space=sp,
                                            node_type=ntype,
                                            wave_stage="wave_1b",
                                            current_chapter_num=chapter_num,
                                            current_sim_day=tick.start_sim_day,
                                            current_tick_id=tick.id,
                                            zeitgeist=zeitgeist,
                                            story_access=access,
                                            register=reg,
                                            days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                            cadence_trend=tick.metadata.cadence_trend,
                                            has_author_note=bool(latest_chapter.author_note.strip()),
                                            wave_1a_snippets=snippets,
                                            overused_openers=openers_w1a,
                                            relationships=rels_by_user.get(su.id, ()),
                                            handle_by_id=handle_by_id,
                                            eras=eras,
                                            focal_anchor=_pick_anchor(su.id),
                                        )
                                    )

                                mega_node = mega_by_space.get(sp.space_id)
                                if mega_node is not None and mega_node.status == "active":
                                    turns = (
                                        self.rng.randint(max(6, lo_sz), hi_sz + 1)
                                        if vis_now >= 0.60
                                        else self.rng.randint(max(5, lo_sz), hi_sz)
                                    )
                                    mega_users = self._pick_burst_users(
                                        sp_cu_pool,
                                        turns,
                                        author_counts=w1b_local_counts,
                                        per_tick_cap=mega_cap,
                                        exclude_ids=w1b_used_in_stage,
                                    )
                                    if len(mega_users) < min(turns, len(sp_cu_pool)):
                                        mega_users = self._pick_burst_users(
                                            sp_cu_pool,
                                            turns,
                                            author_counts=w1b_local_counts,
                                            per_tick_cap=mega_cap,
                                        )
                                    if len(mega_users) >= 2:
                                        max_t_map = {
                                            mu.id: min(2, max(1, mega_cap - w1b_local_counts[mu.id]))
                                            for mu in mega_users
                                        }
                                        effective_turns = min(turns, sum(max_t_map.values()))
                                        for mu in mega_users:
                                            w1b_local_counts[mu.id] += 1
                                            w1b_used_in_stage.add(mu.id)
                                        w1b_st_specs.append(
                                            build_nested_subtree_prompt(
                                                db=self.db,
                                                project=project,
                                                anchor_node=mega_node,
                                                root_node=mega_node,
                                                cartridge=cart,
                                                space=sp,
                                                users=mega_users,
                                                target_turns=effective_turns,
                                                max_turns_by_user=max_t_map,
                                                cache_handle=full_cache,
                                                allow_discourse_model=full_cache is None,
                                                zeitgeist=zeitgeist,
                                                current_chapter_num=chapter_num,
                                                wave_stage="wave_1b",
                                                overused_openers=openers_w1a,
                                                author_roles_by_id=author_roles_w1b,
                                                rng=self.rng,
                                            )
                                        )

                        w1b_day, w1b_single_ts = _stage_schedule(
                            "wave_1b",
                            max(1, len(w1b_single_prompts)),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w1b_single_nodes = await generate_wave_nodes(
                            self.router,
                            w1b_single_prompts,
                            tick_id=tick.id,
                            stage="wave_1b",
                            sim_day=w1b_day,
                            timestamps=w1b_single_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                        )
                        tb_start_m = (anchor_minute + 62) if advance_clock else min(1425, anchor_minute + 21)
                        tb_ts_list = [
                            self._build_burst_timestamps(
                                w1b_day, tb_start_m + idx * 14, len(sp_item.users)
                            )
                            for idx, sp_item in enumerate(w1b_tb_specs)
                        ]
                        w1b_tb_nodes = await generate_timeline_burst_nodes(
                            self.router,
                            w1b_tb_specs,
                            tick_id=tick.id,
                            stage="wave_1b",
                            sim_day=w1b_day,
                            timestamps_by_batch=tb_ts_list,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        st_ts_list = [
                            self._build_burst_timestamps(
                                w1b_day, tb_start_m + 5 + idx * 12, sp_item.target_turns
                            )
                            for idx, sp_item in enumerate(w1b_st_specs)
                        ]
                        w1b_st_nodes = await generate_nested_subtree_nodes(
                            self.router,
                            w1b_st_specs,
                            tick_id=tick.id,
                            stage="wave_1b",
                            sim_day=w1b_day,
                            timestamps_by_batch=st_ts_list,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        w1b_nodes = [*w1b_single_nodes, *w1b_tb_nodes, *w1b_st_nodes]

                    all_w1_nodes = [
                        *mega_by_space.values(),
                        *w1a_existing,
                        *w1b_nodes,
                    ]
                    rep_map = {u.id: u.reputation_score for u in active_sim_users}
                    pass1_metrics = compute_pass1_metrics(
                        all_w1_nodes,
                        dynamics=project.dynamics,
                        author_reputations=rep_map,
                        cartridges=cartridges,
                        rng=self.rng,
                    )
                    self.db.commit_stage_nodes(
                        tick.id, "wave_1b", w1b_nodes, metric_updates=pass1_metrics
                    )

                # 6. Stage 'wave_2a'
                if _should_run("wave_2a"):
                    current_stage = "wave_2a"
                    all_project_nodes = self.db.list_content_nodes(project.id)
                    nodes_by_id = {n.id: n for n in all_project_nodes}
                    tick_nodes = [n for n in all_project_nodes if n.tick_id == tick.id]
                    openers_w1 = extract_overused_openers(tick_nodes)
                    tick_chapter_map = {
                        t.id: t.chapter_num for t in self.db.list_ticks(project.id)
                    }
                    rep_map = {u.id: u.reputation_score for u in active_sim_users}
                    w2a_counts = _current_tick_author_counts()
                    vis_now = project.dynamics.visibility

                    if vis_now < 0.15:
                        w2a_users = self._sample_participants(
                            active_sim_users,
                            budget.wave_2a_count,
                            newcomer_share=budget.newcomer_share,
                            current_chapter_num=chapter_num,
                            tick_author_counts=w2a_counts,
                            max_per_tick=per_tick_cap,
                        )
                        w2a_prompts: list[BrokeredPrompt] = []
                        w2a_picked_counts: Counter[str] = Counter()
                        for u in w2a_users:
                            picked = self._pick_user_platform_and_space(u, spaces_by_id)
                            if picked is None:
                                continue
                            cart, sp = picked
                            interactive_types: list[NodeType] = [
                                nt
                                for nt in cart.allowed_node_types
                                if nt in ("reply", "quote")
                            ]
                            if not interactive_types:
                                continue
                            ntype = sample_node_type_for_wave(
                                u,
                                cart,
                                "wave_2a",
                                allowed_override=interactive_types,
                                visibility=vis_now,
                                chapter_num=max(1, chapter_num),
                                rng=self.rng,
                            )
                            action: Any = "quote" if ntype == "quote" else "reply"
                            candidates = select_feed_candidates(
                                u,
                                cart,
                                all_project_nodes,
                                nodes_by_id=nodes_by_id,
                                author_reputations=rep_map,
                                relationships=rels_by_user.get(u.id, ()),
                                action_type=action,
                                current_chapter_num=chapter_num,
                                tick_chapter_map=tick_chapter_map,
                                current_tick_id=tick.id,
                                restrict_to_current_tick=True,
                                current_sim_day=tick.start_sim_day,
                                already_targeted_counts=w2a_picked_counts,
                                rng=self.rng,
                                limit=5,
                            )
                            target_node = None
                            quoted_node: ContentNode | None = None
                            bleed_exposed = False
                            if not candidates:
                                continue
                            top_weights = [4.0, 2.5, 1.5, 1.0, 0.7][: len(candidates)]
                            chosen_cand = self.rng.choices(
                                candidates, weights=top_weights, k=1
                            )[0]
                            w2a_picked_counts[chosen_cand.id] += 1
                            if ntype == "reply":
                                target_node = chosen_cand
                                bleed_exposed = is_candidate_bleed_for_behind(
                                    target_node, u, tick_chapter_map, chapter_num
                                )
                            elif ntype == "quote":
                                quoted_node = chosen_cand
                                bleed_exposed = is_candidate_bleed_for_behind(
                                    quoted_node, u, tick_chapter_map, chapter_num
                                )

                            access = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_2a",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                u, cart, is_reply=True, node_type=ntype, rng=self.rng
                            )
                            own_intra = [n for n in tick_nodes if n.author_id == u.id]
                            w2a_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=ntype,
                                    wave_stage="wave_2a",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.start_sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    overused_openers=openers_w1,
                                    intra_tick_own_nodes=own_intra,
                                    target_node=target_node,
                                    quoted_node=quoted_node,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    outsider_bleed_exposed=bleed_exposed,
                                )
                            )
                        w2a_day, w2a_ts = _stage_schedule(
                            "wave_2a",
                            len(w2a_prompts),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w2a_nodes = await generate_wave_nodes(
                            self.router,
                            w2a_prompts,
                            tick_id=tick.id,
                            stage="wave_2a",
                            sim_day=w2a_day,
                            timestamps=w2a_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                    else:
                        # Declarative batched Wave 2a: interactive timeline bursts + nested subtrees
                        w2a_local_counts = Counter(w2a_counts)
                        w2a_tb_specs: list[TimelineBurstSpec] = []
                        w2a_st_specs: list[NestedSubtreeSpec] = []
                        w2a_single_prompts: list[BrokeredPrompt] = []
                        author_roles_w2a = {u.id: u.account_role for u in all_users_for_handles}

                        for sp in spaces:
                            cart = cartridges[sp.platform_id]
                            sp_cu_pool = [
                                u
                                for u in active_sim_users
                                if sp.space_id in u.active_spaces
                                and can_participate_in_chapter_megathread(u)
                            ]
                            lo_sz, hi_sz = cart.burst_size_range
                            sp_tick_roots = [
                                n
                                for n in tick_nodes
                                if n.space_id == sp.space_id
                                and n.parent_id is None
                                and n.status == "active"
                                and n.node_type != "mod_notice"
                            ]

                            if cart.batch_burst_mode == "timeline_burst":
                                interactive_types = [
                                    nt for nt in cart.allowed_node_types if nt in ("reply", "quote")
                                ]
                                if interactive_types and sp_tick_roots:
                                    n_bursts = 1 if vis_now < 0.55 else 2
                                    seeds = sorted(
                                        sp_tick_roots,
                                        key=lambda n: n.metrics.likes + n.metrics.replies_count * 2,
                                        reverse=True,
                                    )[:8]
                                    for _ in range(n_bursts):
                                        b_sz = self.rng.randint(lo_sz, hi_sz)
                                        chosen = self._pick_burst_users(
                                            sp_cu_pool,
                                            b_sz,
                                            author_counts=w2a_local_counts,
                                            per_tick_cap=per_tick_cap,
                                        )
                                        if len(chosen) < 2:
                                            break
                                        for cu in chosen:
                                            w2a_local_counts[cu.id] += 1
                                        w2a_tb_specs.append(
                                            build_timeline_burst_prompt(
                                                project=project,
                                                cartridge=cart,
                                                space=sp,
                                                users=chosen,
                                                allowed_node_types=interactive_types,
                                                cache_handle=full_cache,
                                                allow_discourse_model=full_cache is None,
                                                zeitgeist=zeitgeist,
                                                current_chapter_num=chapter_num,
                                                wave_stage="wave_2a",
                                                seed_nodes=seeds,
                                                handle_by_id=handle_by_id,
                                                overused_openers=openers_w1,
                                                db=self.db,
                                                rng=self.rng,
                                            )
                                        )
                            else:
                                # Standalone threads nested subtrees first so Wave 1 threads stay active
                                standalone_roots = [
                                    n for n in sp_tick_roots if not n.payload.is_megathread
                                ]
                                max_standalone_st = 3 if vis_now < 0.60 else 4
                                for sr in standalone_roots[:max_standalone_st]:
                                    turns = self.rng.randint(4, min(6, hi_sz))
                                    chosen_s = self._pick_burst_users(
                                        sp_cu_pool,
                                        turns,
                                        author_counts=w2a_local_counts,
                                        per_tick_cap=per_tick_cap,
                                        exclude_ids={sr.author_id},
                                    )
                                    if len(chosen_s) < 2:
                                        continue
                                    max_t_map = {
                                        su.id: min(2, max(1, per_tick_cap - w2a_local_counts[su.id]))
                                        for su in chosen_s
                                    }
                                    for su in chosen_s:
                                        w2a_local_counts[su.id] += 1
                                    w2a_st_specs.append(
                                        build_nested_subtree_prompt(
                                            db=self.db,
                                            project=project,
                                            anchor_node=sr,
                                            root_node=sr,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen_s,
                                            target_turns=turns,
                                            max_turns_by_user=max_t_map,
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=chapter_num,
                                            wave_stage="wave_2a",
                                            overused_openers=openers_w1,
                                            author_roles_by_id=author_roles_w2a,
                                            rng=self.rng,
                                        )
                                    )

                                # Megathread nested subtrees
                                mega_node = mega_by_space.get(sp.space_id)
                                if mega_node is not None and mega_node.status == "active":
                                    n_mega_2a = 1 if vis_now < 0.60 else 2
                                    mega_children_2a = [
                                        n
                                        for n in tick_nodes
                                        if n.root_id == mega_node.id
                                        and n.id != mega_node.id
                                        and n.status == "active"
                                        and n.node_type != "mod_notice"
                                    ]
                                    mega_used_2a: set[str] = set()
                                    for m_idx in range(n_mega_2a):
                                        anchor_2a = (
                                            mega_children_2a[(m_idx - 1) % len(mega_children_2a)]
                                            if (m_idx > 0 and mega_children_2a)
                                            else mega_node
                                        )
                                        base_excl = (
                                            {anchor_2a.author_id}
                                            if anchor_2a.id != mega_node.id
                                            else set()
                                        )
                                        turns = (
                                            self.rng.randint(max(6, lo_sz), hi_sz + 1)
                                            if vis_now >= 0.60
                                            else self.rng.randint(max(6, lo_sz), hi_sz)
                                        )
                                        chosen_m = self._pick_burst_users(
                                            sp_cu_pool,
                                            turns,
                                            author_counts=w2a_local_counts,
                                            per_tick_cap=mega_cap,
                                            exclude_ids=base_excl | mega_used_2a,
                                        )
                                        if len(chosen_m) < min(
                                            turns, max(2, len(sp_cu_pool) - len(base_excl))
                                        ):
                                            chosen_m = self._pick_burst_users(
                                                sp_cu_pool,
                                                turns,
                                                author_counts=w2a_local_counts,
                                                per_tick_cap=mega_cap,
                                                exclude_ids=base_excl,
                                            )
                                        if len(chosen_m) < 2:
                                            break
                                        max_t_map = {
                                            mu.id: min(2, max(1, mega_cap - w2a_local_counts[mu.id]))
                                            for mu in chosen_m
                                        }
                                        effective_turns = min(turns, sum(max_t_map.values()))
                                        for mu in chosen_m:
                                            w2a_local_counts[mu.id] += 1
                                            mega_used_2a.add(mu.id)
                                        w2a_st_specs.append(
                                            build_nested_subtree_prompt(
                                                db=self.db,
                                                project=project,
                                                anchor_node=anchor_2a,
                                                root_node=mega_node,
                                                cartridge=cart,
                                                space=sp,
                                                users=chosen_m,
                                                target_turns=effective_turns,
                                                max_turns_by_user=max_t_map,
                                                cache_handle=full_cache,
                                                allow_discourse_model=full_cache is None,
                                                zeitgeist=zeitgeist,
                                                current_chapter_num=chapter_num,
                                                wave_stage="wave_2a",
                                                overused_openers=openers_w1,
                                                author_roles_by_id=author_roles_w2a,
                                                rng=self.rng,
                                            )
                                        )

                        # Compact single-agent slice for non-caught_up users (behind / dropped / osmosis)
                        non_cu_pool = [
                            u
                            for u in active_sim_users
                            if not can_participate_in_chapter_megathread(u)
                            and w2a_local_counts[u.id] < per_tick_cap
                        ]
                        w2a_picked_counts_nc: Counter[str] = Counter()
                        for u in non_cu_pool[:3]:
                            picked = self._pick_user_platform_and_space(u, spaces_by_id)
                            if picked is None:
                                continue
                            cart, sp = picked
                            interactive_types = [
                                nt for nt in cart.allowed_node_types if nt in ("reply", "quote")
                            ]
                            if not interactive_types:
                                continue
                            ntype = sample_node_type_for_wave(
                                u,
                                cart,
                                "wave_2a",
                                allowed_override=interactive_types,
                                visibility=vis_now,
                                chapter_num=max(1, chapter_num),
                                rng=self.rng,
                            )
                            action_nc: Any = "quote" if ntype == "quote" else "reply"
                            cands_nc = select_feed_candidates(
                                u,
                                cart,
                                all_project_nodes,
                                nodes_by_id=nodes_by_id,
                                author_reputations=rep_map,
                                relationships=rels_by_user.get(u.id, ()),
                                action_type=action_nc,
                                current_chapter_num=chapter_num,
                                tick_chapter_map=tick_chapter_map,
                                current_tick_id=tick.id,
                                restrict_to_current_tick=True,
                                current_sim_day=tick.start_sim_day,
                                already_targeted_counts=w2a_picked_counts_nc,
                                rng=self.rng,
                                limit=5,
                            )
                            if not cands_nc:
                                continue
                            chosen_c = cands_nc[0]
                            w2a_picked_counts_nc[chosen_c.id] += 1
                            bleed_nc = is_candidate_bleed_for_behind(
                                chosen_c, u, tick_chapter_map, chapter_num
                            )
                            access_nc = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_2a",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                rng=self.rng,
                            )
                            reg_nc = compute_momentary_register(
                                u, cart, is_reply=True, node_type=ntype, rng=self.rng
                            )
                            w2a_single_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=ntype,
                                    wave_stage="wave_2a",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.start_sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access_nc,
                                    register=reg_nc,
                                    overused_openers=openers_w1,
                                    target_node=chosen_c if ntype == "reply" else None,
                                    quoted_node=chosen_c if ntype == "quote" else None,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    outsider_bleed_exposed=bleed_nc,
                                )
                            )

                        w2a_day, w2a_single_ts = _stage_schedule(
                            "wave_2a",
                            max(1, len(w2a_single_prompts)),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w2a_start_m = (anchor_minute + 185) if advance_clock else min(1425, anchor_minute + 36)
                        tb_ts_2a = [
                            self._build_burst_timestamps(
                                w2a_day, w2a_start_m + idx * 18, len(sp_item.users)
                            )
                            for idx, sp_item in enumerate(w2a_tb_specs)
                        ]
                        st_ts_2a = [
                            self._build_burst_timestamps(
                                w2a_day, w2a_start_m + 4 + idx * 14, sp_item.target_turns
                            )
                            for idx, sp_item in enumerate(w2a_st_specs)
                        ]
                        w2a_single_nodes = await generate_wave_nodes(
                            self.router,
                            w2a_single_prompts,
                            tick_id=tick.id,
                            stage="wave_2a",
                            sim_day=w2a_day,
                            timestamps=w2a_single_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        w2a_tb_nodes = await generate_timeline_burst_nodes(
                            self.router,
                            w2a_tb_specs,
                            tick_id=tick.id,
                            stage="wave_2a",
                            sim_day=w2a_day,
                            timestamps_by_batch=tb_ts_2a,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        w2a_st_nodes = await generate_nested_subtree_nodes(
                            self.router,
                            w2a_st_specs,
                            tick_id=tick.id,
                            stage="wave_2a",
                            sim_day=w2a_day,
                            timestamps_by_batch=st_ts_2a,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        w2a_nodes = [*w2a_single_nodes, *w2a_tb_nodes, *w2a_st_nodes]

                    self.db.commit_stage_nodes(tick.id, "wave_2a", w2a_nodes)

                # 7. Stage 'wave_2b' (Returning OPs + Bystander Pile-Ons)
                if _should_run("wave_2b"):
                    current_stage = "wave_2b"
                    tick_nodes = self.db.list_content_nodes(project.id, tick_id=tick.id)
                    nodes_by_id = {n.id: n for n in tick_nodes}
                    w2a_nodes = [n for n in tick_nodes if n.stage == "wave_2a"]
                    sim_by_id = {u.id: u for u in active_sim_users}
                    friction_map = {
                        u.id: (u.temperament.friction if u.temperament else 0.5)
                        for u in active_sim_users
                    }
                    openers_w2 = extract_overused_openers(tick_nodes)

                    # Build thread friction lookup
                    threads_by_root: dict[str, list[ContentNode]] = defaultdict(list)
                    for n in tick_nodes:
                        threads_by_root[n.root_id].append(n)
                    root_friction = {
                        rid: compute_thread_friction(
                            grp,
                            friction_map,
                            relationships=all_relationships,
                            project_volatility=project.dynamics.volatility,
                        )
                        for rid, grp in threads_by_root.items()
                    }

                    w2b_prompts: list[BrokeredPrompt] = []
                    used_pairs: set[tuple[str, str]] = set()
                    prior_tick_counts = _current_tick_author_counts()
                    w2b_author_counts: Counter[str] = Counter()
                    r2a_author_counts: Counter[str] = Counter()
                    r1_budget = (
                        min(3, max(1, round(budget.wave_2b_count * 0.40)))
                        if project.dynamics.visibility >= 0.15
                        else (
                            max(1, round(budget.wave_2b_count * 0.60))
                            if budget.wave_2b_count >= 2
                            else budget.wave_2b_count
                        )
                    )
                    r2_budget = (
                        0
                        if project.dynamics.visibility >= 0.15
                        else max(0, budget.wave_2b_count - r1_budget)
                    )
                    returning_slots = max(1, r1_budget) if project.dynamics.visibility >= 0.15 else max(0, r1_budget // 2)
                    bystander_slots = 0 if project.dynamics.visibility >= 0.15 else max(0, r1_budget - returning_slots)

                    # 7a. Returning participants replying to direct replies/quotes on their Wave 1 posts
                    for reply_node in w2a_nodes:
                        if len(w2b_prompts) >= returning_slots:
                            break
                        parent_id = reply_node.parent_id or reply_node.payload.quoted_node_id
                        if not parent_id or parent_id not in nodes_by_id:
                            continue
                        orig_author = sim_by_id.get(nodes_by_id[parent_id].author_id)
                        if orig_author is None or orig_author.id == reply_node.author_id:
                            continue
                        root_node = nodes_by_id.get(reply_node.root_id, reply_node)
                        if reply_node.status != "active" or root_node.status != "active":
                            continue
                        if (orig_author.id, reply_node.id) in used_pairs:
                            continue
                        if (
                            w2b_author_counts[orig_author.id] >= 2
                            or prior_tick_counts[orig_author.id]
                            + w2b_author_counts[orig_author.id]
                            >= per_tick_cap
                        ):
                            continue
                        sp = spaces_by_id.get(reply_node.space_id)
                        if sp is None:
                            continue
                        cart = cartridges[reply_node.platform_id]
                        used_pairs.add((orig_author.id, reply_node.id))
                        w2b_author_counts[orig_author.id] += 1
                        tf = root_friction.get(reply_node.root_id, 0.5)
                        access = resolve_story_access(
                            orig_author,
                            current_chapter_num=chapter_num,
                            wave_stage="wave_2b",
                            full_story_cache=full_cache,
                            checkpoint_cache=cp_cache,
                            checkpoint_k=checkpoint_k,
                            latest_chapter=latest_chapter,
                            project=project,
                            thread_friction=tf,
                            is_personal_subchain=True,
                            rng=self.rng,
                        )
                        interactive_2b: list[NodeType] = [
                            nt
                            for nt in cart.allowed_node_types
                            if nt in ("reply", "quote")
                        ]
                        w2b_type = sample_node_type_for_wave(
                            orig_author,
                            cart,
                            "wave_2b",
                            allowed_override=interactive_2b or None,
                            visibility=project.dynamics.visibility,
                            chapter_num=max(1, chapter_num),
                            rng=self.rng,
                        )
                        reg = compute_momentary_register(
                            orig_author,
                            cart,
                            is_reply=True,
                            node_type=w2b_type,
                            rng=self.rng,
                        )
                        own_intra = [n for n in tick_nodes if n.author_id == orig_author.id]
                        w2b_prompts.append(
                            build_agent_prompt(
                                db=self.db,
                                project=project,
                                user=orig_author,
                                cartridge=cart,
                                space=sp,
                                node_type=w2b_type,
                                wave_stage="wave_2b",
                                current_chapter_num=chapter_num,
                                current_sim_day=tick.sim_day,
                                current_tick_id=tick.id,
                                zeitgeist=zeitgeist,
                                story_access=access,
                                register=reg,
                                days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                cadence_trend=tick.metadata.cadence_trend,
                                overused_openers=openers_w2,
                                intra_tick_own_nodes=own_intra,
                                target_node=reply_node if w2b_type == "reply" else None,
                                quoted_node=reply_node if w2b_type == "quote" else None,
                                relationships=rels_by_user.get(orig_author.id, ()),
                                handle_by_id=handle_by_id,
                                eras=eras,
                            )
                        )

                    # 7b. Fresh bystanders piling onto high-friction Wave 2a / Wave 1 replies
                    bystander_pool = [
                        n
                        for n in tick_nodes
                        if n.stage == "wave_2a"
                        or (n.stage in ("wave_1a", "wave_1b") and n.parent_id is not None)
                    ]
                    if bystander_slots > 0 and bystander_pool:
                        bystanders = self._sample_participants(
                            active_sim_users,
                            bystander_slots,
                            newcomer_share=budget.newcomer_share,
                            current_chapter_num=chapter_num,
                            tick_author_counts=prior_tick_counts + w2b_author_counts,
                            max_per_tick=per_tick_cap,
                        )
                        sorted_bystander_targets = sorted(
                            bystander_pool,
                            key=lambda n: (
                                1 if n.stage == "wave_2a" else 0,
                                root_friction.get(n.root_id, 0.5),
                            ),
                            reverse=True,
                        )
                        for u in bystanders:
                            if (
                                w2b_author_counts[u.id] >= 2
                                or prior_tick_counts[u.id] + w2b_author_counts[u.id]
                                >= per_tick_cap
                            ):
                                continue
                            eligible_targets = [
                                cand
                                for cand in sorted_bystander_targets
                                if cand.author_id != u.id
                                and cand.space_id in u.active_spaces
                                and cand.status == "active"
                                and cand.node_type != "mod_notice"
                                and nodes_by_id.get(cand.root_id, cand).status == "active"
                                and (u.id, cand.id) not in used_pairs
                            ]
                            if not eligible_targets:
                                continue
                            top_b = eligible_targets[:5]
                            b_weights = [4.0, 2.5, 1.5, 1.0, 0.7][: len(top_b)]
                            target = self.rng.choices(top_b, weights=b_weights, k=1)[0]
                            sp = spaces_by_id.get(target.space_id)
                            if sp is None:
                                continue
                            cart = cartridges[target.platform_id]
                            used_pairs.add((u.id, target.id))
                            w2b_author_counts[u.id] += 1
                            tf = root_friction.get(target.root_id, 0.5)
                            access = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_2b",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                thread_friction=tf,
                                rng=self.rng,
                            )
                            interactive_b: list[NodeType] = [
                                nt
                                for nt in cart.allowed_node_types
                                if nt in ("reply", "quote")
                            ]
                            w2b_type = sample_node_type_for_wave(
                                u,
                                cart,
                                "wave_2b",
                                allowed_override=interactive_b or None,
                                visibility=project.dynamics.visibility,
                                chapter_num=max(1, chapter_num),
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                u,
                                cart,
                                is_reply=True,
                                node_type=w2b_type,
                                rng=self.rng,
                            )
                            own_intra = [n for n in tick_nodes if n.author_id == u.id]
                            w2b_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=w2b_type,
                                    wave_stage="wave_2b",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    overused_openers=openers_w2,
                                    intra_tick_own_nodes=own_intra,
                                    target_node=target if w2b_type == "reply" else None,
                                    quoted_node=target if w2b_type == "quote" else None,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    outsider_bleed_exposed=bleed_w3,
                                )
                            )

                    total_w2b_ts_count = max(1, len(w2b_prompts) + r2_budget)
                    w2b_day, all_w2b_ts = _stage_schedule(
                        "wave_2b",
                        total_w2b_ts_count,
                        start_sim_day=tick.start_sim_day,
                        advance_clock=advance_clock,
                        anchor_minute=anchor_minute,
                    )
                    r1_ts = all_w2b_ts[: len(w2b_prompts)]
                    w2b_r1_nodes = await generate_wave_nodes(
                        self.router,
                        w2b_prompts,
                        tick_id=tick.id,
                        stage="wave_2b",
                        sim_day=w2b_day,
                        timestamps=r1_ts,
                        current_chapter_num=chapter_num,
                        tracker=tracker,
                        allow_detached_overflow=True,
                    )

                    # 7c. Round 2 ping-pong inside wave_2b targeting the hottest active Round 1 chains
                    w2b_r2_nodes: list[ContentNode] = []
                    if r2_budget > 0 and w2b_r1_nodes:
                        r1_by_id = {n.id: n for n in w2b_r1_nodes}
                        r2_nodes_by_id = {**nodes_by_id, **r1_by_id}
                        r2_tick_nodes = [*tick_nodes, *w2b_r1_nodes]
                        root_counts: Counter[str] = Counter(n.root_id for n in r2_tick_nodes)
                        hot_r1 = sorted(
                            [
                                n
                                for n in w2b_r1_nodes
                                if n.status == "active"
                                and n.node_type != "mod_notice"
                                and r2_nodes_by_id.get(n.root_id, n).status == "active"
                            ],
                            key=lambda n: (
                                root_counts[n.root_id],
                                root_friction.get(n.root_id, 0.5),
                            ),
                            reverse=True,
                        )
                        w2b_r2_prompts: list[BrokeredPrompt] = []
                        has_memes = bool(zeitgeist.active_memes_with_age)

                        # Round 2a: returning Wave 2a / prior authors replying back to Round 1
                        for r1_node in hot_r1:
                            if len(w2b_r2_prompts) >= r2_budget:
                                break
                            pid = r1_node.parent_id or r1_node.payload.quoted_node_id
                            if not pid or pid not in r2_nodes_by_id:
                                continue
                            ret_author = sim_by_id.get(r2_nodes_by_id[pid].author_id)
                            if (
                                ret_author is None
                                or ret_author.id == r1_node.author_id
                                or (ret_author.id, r1_node.id) in used_pairs
                                or r1_node.space_id not in ret_author.active_spaces
                                or r2a_author_counts[ret_author.id] >= 1
                                or w2b_author_counts[ret_author.id] >= 2
                                or prior_tick_counts[ret_author.id]
                                + w2b_author_counts[ret_author.id]
                                >= per_tick_cap
                            ):
                                continue
                            sp = spaces_by_id.get(r1_node.space_id)
                            if sp is None:
                                continue
                            cart = cartridges[r1_node.platform_id]
                            used_pairs.add((ret_author.id, r1_node.id))
                            r2a_author_counts[ret_author.id] += 1
                            w2b_author_counts[ret_author.id] += 1
                            tf = root_friction.get(r1_node.root_id, 0.5)
                            access = resolve_story_access(
                                ret_author,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_2b",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                thread_friction=tf,
                                is_personal_subchain=True,
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                ret_author,
                                cart,
                                has_active_memes=has_memes,
                                is_reply=True,
                                node_type="reply",
                                rng=self.rng,
                            )
                            own_intra = [n for n in r2_tick_nodes if n.author_id == ret_author.id]
                            w2b_r2_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=ret_author,
                                    cartridge=cart,
                                    space=sp,
                                    node_type="reply",
                                    wave_stage="wave_2b",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    overused_openers=openers_w2,
                                    intra_tick_own_nodes=own_intra,
                                    target_node=r1_node,
                                    relationships=rels_by_user.get(ret_author.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    extra_nodes_by_id=r1_by_id,
                                )
                            )

                        # Round 2b: bystanders jumping into hottest Round 1 chains
                        rem_r2 = r2_budget - len(w2b_r2_prompts)
                        if rem_r2 > 0 and hot_r1:
                            r2_bystanders = self._sample_participants(
                                active_sim_users,
                                rem_r2,
                                newcomer_share=budget.newcomer_share,
                                current_chapter_num=chapter_num,
                                tick_author_counts=prior_tick_counts + w2b_author_counts,
                                max_per_tick=per_tick_cap,
                            )
                            for u in r2_bystanders:
                                if (
                                    w2b_author_counts[u.id] >= 2
                                    or prior_tick_counts[u.id]
                                    + w2b_author_counts[u.id]
                                    >= per_tick_cap
                                ):
                                    continue
                                eligible_r2 = [
                                    cand
                                    for cand in hot_r1
                                    if cand.author_id != u.id
                                    and cand.space_id in u.active_spaces
                                    and (u.id, cand.id) not in used_pairs
                                ]
                                if not eligible_r2:
                                    continue
                                target = eligible_r2[0]
                                sp = spaces_by_id.get(target.space_id)
                                if sp is None:
                                    continue
                                cart = cartridges[target.platform_id]
                                used_pairs.add((u.id, target.id))
                                w2b_author_counts[u.id] += 1
                                tf = root_friction.get(target.root_id, 0.5)
                                access = resolve_story_access(
                                    u,
                                    current_chapter_num=chapter_num,
                                    wave_stage="wave_2b",
                                    full_story_cache=full_cache,
                                    checkpoint_cache=cp_cache,
                                    checkpoint_k=checkpoint_k,
                                    latest_chapter=latest_chapter,
                                    project=project,
                                    thread_friction=tf,
                                    rng=self.rng,
                                )
                                reg = compute_momentary_register(
                                    u,
                                    cart,
                                    has_active_memes=has_memes,
                                    is_reply=True,
                                    node_type="reply",
                                    rng=self.rng,
                                )
                                own_intra = [n for n in r2_tick_nodes if n.author_id == u.id]
                                w2b_r2_prompts.append(
                                    build_agent_prompt(
                                        db=self.db,
                                        project=project,
                                        user=u,
                                        cartridge=cart,
                                        space=sp,
                                        node_type="reply",
                                        wave_stage="wave_2b",
                                        current_chapter_num=chapter_num,
                                        current_sim_day=tick.sim_day,
                                        current_tick_id=tick.id,
                                        zeitgeist=zeitgeist,
                                        story_access=access,
                                        register=reg,
                                        days_since_last_chapter=tick.metadata.days_since_last_chapter,
                                        cadence_trend=tick.metadata.cadence_trend,
                                        overused_openers=openers_w2,
                                        intra_tick_own_nodes=own_intra,
                                        target_node=target,
                                        relationships=rels_by_user.get(u.id, ()),
                                        handle_by_id=handle_by_id,
                                        eras=eras,
                                        extra_nodes_by_id=r1_by_id,
                                    )
                                )

                        if w2b_r2_prompts:
                            r2_ts = all_w2b_ts[
                                len(w2b_prompts) : len(w2b_prompts) + len(w2b_r2_prompts)
                            ]
                            if not r2_ts:
                                r2_ts = [all_w2b_ts[-1]] * len(w2b_r2_prompts)
                            w2b_r2_nodes = await generate_wave_nodes(
                                self.router,
                                w2b_r2_prompts,
                                tick_id=tick.id,
                                stage="wave_2b",
                                sim_day=w2b_day,
                                timestamps=r2_ts,
                                current_chapter_num=chapter_num,
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )

                    # 7d. Hybrid Batched Background Crowd + Declarative Subtree/Timeline Bursts
                    crowd_nodes: list[ContentNode] = []
                    density = self.router.config.crowd_density
                    if density != "compact" and active_sim_users:
                        vis_now = project.dynamics.visibility
                        if vis_now >= 0.15:
                            all_proj_nodes = self.db.list_content_nodes(project.id)
                            all_proj_by_id = {n.id: n for n in all_proj_nodes}
                            for n_extra in (*w2b_r1_nodes, *w2b_r2_nodes):
                                all_proj_by_id[n_extra.id] = n_extra
                            all_with_w2b = list(all_proj_by_id.values())
                            w2b_extra_map = {n.id: n for n in (*w2b_r1_nodes, *w2b_r2_nodes)}
                            author_roles_map = {u.id: u.account_role for u in all_users_for_handles}
                            w2b_burst_counts = Counter(prior_tick_counts) + Counter(w2b_author_counts)
                            root_reply_counts: Counter[str] = Counter()
                            for n_item in all_with_w2b:
                                if n_item.parent_id is not None:
                                    root_reply_counts[n_item.root_id] += 1

                            w2b_tb_specs: list[TimelineBurstSpec] = []
                            w2b_st_specs: list[NestedSubtreeSpec] = []

                            for sp in spaces:
                                cart = cartridges[sp.platform_id]
                                sp_cu_pool = [
                                    u
                                    for u in active_sim_users
                                    if sp.space_id in u.active_spaces
                                    and can_participate_in_chapter_megathread(u)
                                ]
                                lo_sz, hi_sz = cart.burst_size_range

                                if cart.batch_burst_mode == "timeline_burst":
                                    interactive_2b_types = [
                                        nt for nt in cart.allowed_node_types if nt in ("reply", "quote")
                                    ]
                                    hot_seeds = [
                                        n
                                        for n in tick_nodes
                                        if n.space_id == sp.space_id
                                        and n.status == "active"
                                        and n.node_type != "mod_notice"
                                    ]
                                    hot_seeds.sort(
                                        key=lambda n: (n.metrics.likes + n.metrics.replies_count * 2),
                                        reverse=True,
                                    )
                                    if interactive_2b_types and hot_seeds:
                                        chosen_tb = self._pick_burst_users(
                                            sp_cu_pool,
                                            self.rng.randint(lo_sz, hi_sz),
                                            author_counts=w2b_burst_counts,
                                            per_tick_cap=per_tick_cap,
                                        )
                                        if len(chosen_tb) >= 2:
                                            for cu in chosen_tb:
                                                w2b_burst_counts[cu.id] += 1
                                            w2b_tb_specs.append(
                                                build_timeline_burst_prompt(
                                                    project=project,
                                                    cartridge=cart,
                                                    space=sp,
                                                    users=chosen_tb,
                                                    allowed_node_types=interactive_2b_types,
                                                    cache_handle=full_cache,
                                                    allow_discourse_model=full_cache is None,
                                                    zeitgeist=zeitgeist,
                                                    current_chapter_num=chapter_num,
                                                    wave_stage="wave_2b",
                                                    seed_nodes=hot_seeds[:8],
                                                    handle_by_id=handle_by_id,
                                                    overused_openers=openers_w2,
                                                    db=self.db,
                                                    rng=self.rng,
                                                )
                                            )
                                else:
                                    # Quieter standalone Wave 1 threads get nested subtrees first so none sit dead at 0 comments
                                    quiet_standalone = [
                                        n
                                        for n in tick_nodes
                                        if n.space_id == sp.space_id
                                        and n.parent_id is None
                                        and not n.payload.is_megathread
                                        and n.node_type != "mod_notice"
                                        and n.status == "active"
                                        and root_reply_counts[n.root_id] < 3
                                    ]
                                    max_q_st = 3 if vis_now < 0.60 else 4
                                    for qs in quiet_standalone[:max_q_st]:
                                        turns = self.rng.randint(4, min(5, hi_sz))
                                        chosen_q = self._pick_burst_users(
                                            sp_cu_pool,
                                            turns,
                                            author_counts=w2b_burst_counts,
                                            per_tick_cap=per_tick_cap,
                                            exclude_ids={qs.author_id},
                                        )
                                        if len(chosen_q) < 2:
                                            continue
                                        max_t_map = {
                                            qu.id: min(2, max(1, per_tick_cap - w2b_burst_counts[qu.id]))
                                            for qu in chosen_q
                                        }
                                        for qu in chosen_q:
                                            w2b_burst_counts[qu.id] += 1
                                        w2b_st_specs.append(
                                            build_nested_subtree_prompt(
                                                db=self.db,
                                                project=project,
                                                anchor_node=qs,
                                                root_node=qs,
                                                cartridge=cart,
                                                space=sp,
                                                users=chosen_q,
                                                target_turns=turns,
                                                max_turns_by_user=max_t_map,
                                                cache_handle=full_cache,
                                                allow_discourse_model=full_cache is None,
                                                zeitgeist=zeitgeist,
                                                current_chapter_num=chapter_num,
                                                overused_openers=openers_w2,
                                                author_roles_by_id=author_roles_map,
                                                extra_nodes_by_id=w2b_extra_map,
                                                rng=self.rng,
                                            )
                                        )

                                    # Megathread deep subtree anchored on an existing comment for depth >= 4
                                    mega_t = mega_by_space.get(sp.space_id)
                                    if mega_t is not None and mega_t.status == "active":
                                        mega_children = [
                                            n
                                            for n in all_with_w2b
                                            if n.root_id == mega_t.id
                                            and n.id != mega_t.id
                                            and n.status == "active"
                                            and n.node_type != "mod_notice"
                                        ]
                                        n_mega_2b = 2 if density == "bustling" else 1
                                        mega_used_2b: set[str] = set()
                                        for m_idx in range(n_mega_2b):
                                            anchor = (
                                                mega_children[m_idx % len(mega_children)]
                                                if mega_children
                                                else mega_t
                                            )
                                            base_excl = (
                                                {anchor.author_id}
                                                if anchor.id != mega_t.id
                                                else set()
                                            )
                                            turns = (
                                                self.rng.randint(max(6, lo_sz), hi_sz + 1)
                                                if vis_now >= 0.60
                                                else self.rng.randint(max(5, lo_sz), min(6, hi_sz))
                                            )
                                            chosen_m = self._pick_burst_users(
                                                sp_cu_pool,
                                                turns,
                                                author_counts=w2b_burst_counts,
                                                per_tick_cap=mega_cap,
                                                exclude_ids=base_excl | mega_used_2b,
                                            )
                                            if len(chosen_m) < 2:
                                                chosen_m = self._pick_burst_users(
                                                    sp_cu_pool,
                                                    turns,
                                                    author_counts=w2b_burst_counts,
                                                    per_tick_cap=mega_cap,
                                                    exclude_ids=base_excl,
                                                )
                                            if len(chosen_m) < 2:
                                                break
                                            max_t_map = {
                                                mu.id: min(2, max(1, mega_cap - w2b_burst_counts[mu.id]))
                                                for mu in chosen_m
                                            }
                                            effective_turns = min(turns, sum(max_t_map.values()))
                                            for mu in chosen_m:
                                                w2b_burst_counts[mu.id] += 1
                                                mega_used_2b.add(mu.id)
                                            w2b_st_specs.append(
                                                build_nested_subtree_prompt(
                                                    db=self.db,
                                                    project=project,
                                                    anchor_node=anchor,
                                                    root_node=mega_t,
                                                    cartridge=cart,
                                                    space=sp,
                                                    users=chosen_m,
                                                    target_turns=effective_turns,
                                                    max_turns_by_user=max_t_map,
                                                    cache_handle=full_cache,
                                                    allow_discourse_model=full_cache is None,
                                                    zeitgeist=zeitgeist,
                                                    current_chapter_num=chapter_num,
                                                    overused_openers=openers_w2,
                                                    author_roles_by_id=author_roles_map,
                                                    extra_nodes_by_id=w2b_extra_map,
                                                    rng=self.rng,
                                                )
                                            )

                            last_w2b_min = (
                                _parse_minute_for_day(all_w2b_ts[-1], w2b_day)
                                if all_w2b_ts
                                else 11 * 60 + 30
                            ) or (11 * 60 + 30)
                            tb_ts_2b = [
                                self._build_burst_timestamps(
                                    w2b_day, last_w2b_min + 2 + idx * 10, len(sp_item.users)
                                )
                                for idx, sp_item in enumerate(w2b_tb_specs)
                            ]
                            st_ts_2b = [
                                self._build_burst_timestamps(
                                    w2b_day, last_w2b_min + 4 + idx * 12, sp_item.target_turns
                                )
                                for idx, sp_item in enumerate(w2b_st_specs)
                            ]
                            w2b_tb_nodes = await generate_timeline_burst_nodes(
                                self.router,
                                w2b_tb_specs,
                                tick_id=tick.id,
                                stage="wave_2b",
                                sim_day=w2b_day,
                                timestamps_by_batch=tb_ts_2b,
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )
                            w2b_st_nodes = await generate_nested_subtree_nodes(
                                self.router,
                                w2b_st_specs,
                                tick_id=tick.id,
                                stage="wave_2b",
                                sim_day=w2b_day,
                                timestamps_by_batch=st_ts_2b,
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )
                            crowd_nodes = [*w2b_tb_nodes, *w2b_st_nodes]
                        elif density == "bustling":
                            # Compact obscure bustling fallback: 1 flat crowd batch
                            max_batches = 1
                            batch_size = 5
                            all_proj_nodes = self.db.list_content_nodes(project.id)
                            all_proj_by_id = {n.id: n for n in all_proj_nodes}
                            for n_extra in (*w2b_r1_nodes, *w2b_r2_nodes):
                                all_proj_by_id[n_extra.id] = n_extra
                            quiet_roots = [
                                n
                                for n in tick_nodes
                                if n.parent_id is None
                                and not n.payload.is_megathread
                                and n.node_type != "mod_notice"
                                and n.status == "active"
                            ]
                            if quiet_roots:
                                q_target = quiet_roots[0]
                                sp_c = spaces_by_id.get(q_target.space_id)
                                if sp_c is not None:
                                    cart_c = cartridges[q_target.platform_id]
                                    cu_q_pool = [
                                        u
                                        for u in active_sim_users
                                        if q_target.space_id in u.active_spaces
                                        and can_participate_in_chapter_megathread(u)
                                        and u.id != q_target.author_id
                                    ]
                                    chosen_q = self._pick_burst_users(
                                        cu_q_pool,
                                        min(batch_size, len(cu_q_pool)),
                                        author_counts=prior_tick_counts + w2b_author_counts,
                                        per_tick_cap=per_tick_cap,
                                    )
                                    if len(chosen_q) >= 2:
                                        spec_q = build_crowd_batch_prompt(
                                            db=self.db,
                                            project=project,
                                            target_node=q_target,
                                            root_node=q_target,
                                            cartridge=cart_c,
                                            space=sp_c,
                                            users=chosen_q,
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=chapter_num,
                                            overused_openers=openers_w2,
                                            rng=self.rng,
                                        )
                                        crowd_nodes = await generate_crowd_batch_nodes(
                                            self.router,
                                            [spec_q],
                                            tick_id=tick.id,
                                            stage="wave_2b",
                                            sim_day=w2b_day,
                                            timestamps_by_batch=[
                                                self._build_burst_timestamps(
                                                    w2b_day, 11 * 60 + 40, len(chosen_q)
                                                )
                                            ],
                                            tracker=tracker,
                                            allow_detached_overflow=True,
                                        )

                    w2b_nodes = [*w2b_r1_nodes, *w2b_r2_nodes, *crowd_nodes]
                    self.db.commit_stage_nodes(tick.id, "wave_2b", w2b_nodes)

                # Evict explicit story/checkpoint caches now (mod_action, wave_3, reputation & aftermath
                # are story-detached) so cache billing stops early and TickMetadata records final evictions.
                await session.evict_all()

                # 8. Stage 'mod_action' (Cartridge-gated moderation + Metric Pass 2 atomic commit)
                if _should_run("mod_action"):
                    current_stage = "mod_action"
                    tick_nodes = self.db.list_content_nodes(project.id, tick_id=tick.id)
                    rep_map = {u.id: u.reputation_score for u in active_sim_users}
                    friction_map = {
                        u.id: (u.temperament.friction if u.temperament else 0.5)
                        for u in active_sim_users
                    }
                    mod_candidates = evaluate_moderation_candidates(
                        tick_nodes,
                        cartridges=cartridges,
                        author_frictions=friction_map,
                        relationships=all_relationships,
                        project_volatility=project.dynamics.volatility,
                    )
                    mod_nodes: list[ContentNode] = []
                    status_updates: dict[str, NodeStatus] = {}
                    if mod_candidates:
                        mod_day, mod_ts_list = _stage_schedule(
                            "wave_2b",
                            len(mod_candidates),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        for idx, cand in enumerate(mod_candidates):
                            space_mods = sorted(
                                [
                                    u
                                    for u in active_sim_users
                                    if cand.space_id in u.is_mod_spaces
                                ],
                                key=lambda u: u.handle,
                            )
                            if not space_mods:
                                continue
                            mod_user = space_mods[0]
                            notice_body = (
                                "This thread has been locked and a reply removed by space moderators due to escalating conflict."
                                if cand.remove_node_id is not None
                                else "This thread has been locked by space moderators due to escalating conflict."
                            )
                            mod_nodes.append(
                                ContentNode(
                                    id=uuid.uuid4().hex,
                                    project_id=project.id,
                                    platform_id=cand.platform_id,
                                    space_id=cand.space_id,
                                    parent_id=cand.root_id,
                                    root_id=cand.root_id,
                                    node_type="mod_notice",
                                    author_id=mod_user.id,
                                    tick_id=tick.id,
                                    stage="mod_action",
                                    sim_day=mod_day,
                                    sim_timestamp=mod_ts_list[idx],
                                    payload=ContentNodePayload(
                                        body=notice_body,
                                        tags=["moderation"],
                                    ),
                                    metrics=ContentNodeMetrics(),
                                    status="active",
                                )
                            )
                            status_updates[cand.root_id] = "locked"
                            if cand.remove_node_id is not None:
                                status_updates[cand.remove_node_id] = "removed"

                    all_proj_for_mod = self.db.list_content_nodes(project.id)
                    pass2_metrics = compute_pass2_metrics(
                        [*tick_nodes, *mod_nodes],
                        dynamics=project.dynamics,
                        author_reputations=rep_map,
                        author_frictions=friction_map,
                        cartridges=cartridges,
                        relationships=all_relationships,
                        all_project_nodes=[*all_proj_for_mod, *mod_nodes],
                        rng=self.rng,
                    )
                    self.db.commit_stage_nodes(
                        tick.id,
                        "mod_action",
                        mod_nodes,
                        metric_updates=pass2_metrics,
                        status_updates=status_updates or None,
                    )

                # 9. Stage 'wave_3' (Story-Detached Meta, Fanwork & Cross-Platform Refs + Pass 2)
                if _should_run("wave_3"):
                    current_stage = "wave_3"
                    tick_nodes = self.db.list_content_nodes(project.id, tick_id=tick.id)
                    nodes_by_id = {n.id: n for n in tick_nodes}
                    w3_counts = _current_tick_author_counts()
                    vis_now = project.dynamics.visibility

                    if vis_now >= 0.15:
                        w3_tb_specs: list[TimelineBurstSpec] = []
                        w3_single_prompts: list[BrokeredPrompt] = []
                        w3_local_counts = Counter(w3_counts)
                        openers_w3 = extract_overused_openers(tick_nodes)

                        for sp in spaces:
                            cart = cartridges[sp.platform_id]
                            sp_pool = [
                                u for u in active_sim_users if sp.space_id in u.active_spaces
                            ]
                            sp_cu_pool = [
                                u for u in sp_pool if can_participate_in_chapter_megathread(u)
                            ]
                            if cart.batch_burst_mode == "timeline_burst":
                                n_w3_b = 1 if vis_now < 0.60 else 2
                                seeds_w3 = [
                                    n
                                    for n in tick_nodes
                                    if n.space_id == sp.space_id
                                    and n.status != "removed"
                                    and not n.payload.is_megathread
                                    and n.node_type != "mod_notice"
                                ]
                                seeds_w3.sort(
                                    key=lambda n: n.metrics.likes + n.metrics.replies_count * 2,
                                    reverse=True,
                                )
                                for _ in range(n_w3_b):
                                    chosen_w3 = self._pick_burst_users(
                                        sp_cu_pool,
                                        self.rng.randint(6, 8),
                                        author_counts=w3_local_counts,
                                        per_tick_cap=per_tick_cap,
                                    )
                                    if len(chosen_w3) < 2:
                                        break
                                    for cu in chosen_w3:
                                        w3_local_counts[cu.id] += 1
                                    w3_tb_specs.append(
                                        build_timeline_burst_prompt(
                                            project=project,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen_w3,
                                            allowed_node_types=[
                                                nt
                                                for nt in cart.allowed_node_types
                                                if nt in ("post", "quote", "fanwork")
                                            ]
                                            or list(cart.allowed_node_types),
                                            cache_handle=None,
                                            allow_discourse_model=True,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=chapter_num,
                                            wave_stage="wave_3",
                                            seed_nodes=seeds_w3[:6],
                                            handle_by_id=handle_by_id,
                                            overused_openers=openers_w3,
                                            db=self.db,
                                            rng=self.rng,
                                        )
                                    )
                            else:
                                # Keep Wave 3 on nested_subtree spaces compact (1 post) so frontpage doesn't pile up 0-comment threads
                                chosen_one = self._pick_burst_users(
                                    sp_pool,
                                    1,
                                    author_counts=w3_local_counts,
                                    per_tick_cap=per_tick_cap,
                                )
                                if chosen_one:
                                    u = chosen_one[0]
                                    w3_local_counts[u.id] += 1
                                    allowed_w3: list[NodeType] = [
                                        nt
                                        for nt in cart.allowed_node_types
                                        if nt in ("post", "thread", "fanwork", "quote")
                                    ]
                                    ntype = sample_node_type_for_wave(
                                        u,
                                        cart,
                                        "wave_3",
                                        allowed_override=allowed_w3,
                                        visibility=vis_now,
                                        chapter_num=max(1, chapter_num),
                                        rng=self.rng,
                                    )
                                    access = resolve_story_access(
                                        u,
                                        current_chapter_num=chapter_num,
                                        wave_stage="wave_3",
                                        full_story_cache=None,
                                        checkpoint_cache=None,
                                        checkpoint_k=None,
                                        latest_chapter=None,
                                        project=project,
                                        force_detached=True,
                                        rng=self.rng,
                                    )
                                    reg = compute_momentary_register(
                                        u, cart, is_reply=False, node_type=ntype, rng=self.rng
                                    )
                                    w3_single_prompts.append(
                                        build_agent_prompt(
                                            db=self.db,
                                            project=project,
                                            user=u,
                                            cartridge=cart,
                                            space=sp,
                                            node_type=ntype,
                                            wave_stage="wave_3",
                                            current_chapter_num=chapter_num,
                                            current_sim_day=tick.sim_day,
                                            current_tick_id=tick.id,
                                            zeitgeist=zeitgeist,
                                            story_access=access,
                                            register=reg,
                                            intra_tick_own_nodes=[
                                                n for n in tick_nodes if n.author_id == u.id
                                            ],
                                            relationships=rels_by_user.get(u.id, ()),
                                            handle_by_id=handle_by_id,
                                            eras=eras,
                                        )
                                    )

                        w3_day, w3_single_ts = _stage_schedule(
                            "wave_3",
                            max(1, len(w3_single_prompts)),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w3_start_m = (13 * 60 + 10) if advance_clock else min(1428, anchor_minute + 68)
                        tb_ts_w3 = [
                            self._build_burst_timestamps(
                                w3_day, w3_start_m + idx * 25, len(sp_item.users)
                            )
                            for idx, sp_item in enumerate(w3_tb_specs)
                        ]
                        w3_single_nodes = await generate_wave_nodes(
                            self.router,
                            w3_single_prompts,
                            tick_id=tick.id,
                            stage="wave_3",
                            sim_day=w3_day,
                            timestamps=w3_single_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                        )
                        w3_tb_nodes = await generate_timeline_burst_nodes(
                            self.router,
                            w3_tb_specs,
                            tick_id=tick.id,
                            stage="wave_3",
                            sim_day=w3_day,
                            timestamps_by_batch=tb_ts_w3,
                            tracker=tracker,
                            allow_detached_overflow=True,
                        )
                        w3_nodes = [*w3_single_nodes, *w3_tb_nodes]
                    else:
                        w3_users = self._sample_participants(
                            active_sim_users,
                            budget.wave_3_count,
                            newcomer_share=budget.newcomer_share,
                            current_chapter_num=chapter_num,
                            tick_author_counts=w3_counts,
                            max_per_tick=per_tick_cap,
                        )
                        w3_prompts: list[BrokeredPrompt] = []
                        for u in w3_users:
                            picked = self._pick_user_platform_and_space(u, spaces_by_id)
                            if picked is None:
                                continue
                            cart, sp = picked
                            allowed_w3 = [
                                nt
                                for nt in cart.allowed_node_types
                                if nt in ("post", "thread", "fanwork", "quote")
                            ]
                            quoted_node = None
                            quoted_platform_id: str | None = None
                            is_behind_w3 = (
                                u.reading_state is not None
                                and u.reading_state.status == "behind"
                                and u.reading_state.last_chapter_read < chapter_num
                            )
                            bleed_w3 = False
                            allow_current_tick_quote = (
                                not is_behind_w3 or self.rng.random() < cart.outsider_bleed_rate
                            )

                            other_plat_nodes = [
                                n
                                for n in tick_nodes
                                if n.platform_id != cart.platform_id
                                and n.author_id != u.id
                                and n.status != "removed"
                                and not n.payload.is_megathread
                                and n.node_type != "mod_notice"
                            ]
                            if (
                                cart.cross_platform_reference_support
                                and cart.cross_platform_ref_node_type is not None
                                and other_plat_nodes
                            ):
                                eng_vals = sorted(
                                    n.metrics.likes
                                    + n.metrics.replies_count * 2
                                    + (n.metrics.quotes_count or 0) * 2
                                    + (n.metrics.reposts or 0)
                                    for n in other_plat_nodes
                                )
                                med_eng = float(eng_vals[len(eng_vals) // 2])
                                cross_candidates = [
                                    n
                                    for n in other_plat_nodes
                                    if _is_standout_cross_platform_candidate(n, med_eng)
                                ]
                            else:
                                cross_candidates = []
                            if (
                                allow_current_tick_quote
                                and cross_candidates
                                and self.rng.random() < 0.13
                            ):
                                cross_candidates.sort(
                                    key=lambda n: (
                                        1 if n.status == "locked" else 0,
                                        n.metrics.likes + n.metrics.replies_count * 2,
                                    ),
                                    reverse=True,
                                )
                                top_pool = cross_candidates[: min(5, len(cross_candidates))]
                                quoted_node = self.rng.choice(top_pool)
                                quoted_platform_id = quoted_node.platform_id
                                ntype = cart.cross_platform_ref_node_type
                                assert ntype is not None
                                if is_behind_w3:
                                    bleed_w3 = True
                            else:
                                ntype = sample_node_type_for_wave(
                                    u,
                                    cart,
                                    "wave_3",
                                    allowed_override=allowed_w3,
                                    visibility=vis_now,
                                    chapter_num=max(1, chapter_num),
                                    rng=self.rng,
                                )
                                if ntype == "quote":
                                    same_plat = (
                                        [
                                            n
                                            for n in tick_nodes
                                            if n.platform_id == cart.platform_id
                                            and n.space_id == sp.space_id
                                            and n.author_id != u.id
                                            and n.status != "removed"
                                        ]
                                        if allow_current_tick_quote
                                        else []
                                    )
                                    if same_plat:
                                        quoted_node = self.rng.choice(same_plat)
                                        if is_behind_w3:
                                            bleed_w3 = True
                                    else:
                                        ntype = next(
                                            (nt for nt in allowed_w3 if nt != "quote"),
                                            allowed_w3[0],
                                        )
                            access = resolve_story_access(
                                u,
                                current_chapter_num=chapter_num,
                                wave_stage="wave_3",
                                full_story_cache=None,
                                checkpoint_cache=None,
                                checkpoint_k=None,
                                latest_chapter=None,
                                project=project,
                                force_detached=True,
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                u,
                                cart,
                                is_reply=(ntype in ("reply", "quote")),
                                node_type=ntype,
                                rng=self.rng,
                            )
                            own_intra = [n for n in tick_nodes if n.author_id == u.id]
                            w3_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=ntype,
                                    wave_stage="wave_3",
                                    current_chapter_num=chapter_num,
                                    current_sim_day=tick.sim_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    intra_tick_own_nodes=own_intra,
                                    quoted_node=quoted_node,
                                    quoted_platform_id=quoted_platform_id,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    eras=eras,
                                    outsider_bleed_exposed=bleed_w3,
                                )
                            )
                        w3_day, w3_ts = _stage_schedule(
                            "wave_3",
                            len(w3_prompts),
                            start_sim_day=tick.start_sim_day,
                            advance_clock=advance_clock,
                            anchor_minute=anchor_minute,
                        )
                        w3_nodes = await generate_wave_nodes(
                            self.router,
                            w3_prompts,
                            tick_id=tick.id,
                            stage="wave_3",
                            sim_day=w3_day,
                            timestamps=w3_ts,
                            current_chapter_num=chapter_num,
                            tracker=tracker,
                        )
                    all_w1_3 = [*tick_nodes, *w3_nodes]
                    rep_map = {u.id: u.reputation_score for u in active_sim_users}
                    friction_map = {
                        u.id: (u.temperament.friction if u.temperament else 0.5)
                        for u in active_sim_users
                    }
                    all_proj_for_w3 = self.db.list_content_nodes(project.id)
                    pass2_w3 = compute_pass2_metrics(
                        all_w1_3,
                        dynamics=project.dynamics,
                        author_reputations=rep_map,
                        author_frictions=friction_map,
                        cartridges=cartridges,
                        relationships=all_relationships,
                        all_project_nodes=[*all_proj_for_w3, *w3_nodes],
                        rng=self.rng,
                    )
                    self.db.commit_stage_nodes(
                        tick.id, "wave_3", w3_nodes, metric_updates=pass2_w3
                    )

                # 10. Stage 'reputation'
                if _should_run("reputation"):
                    current_stage = "reputation"
                    all_sim = self.db.list_sim_users(project.id, active_only=False)
                    tick_nodes = self.db.list_content_nodes(project.id, tick_id=tick.id)
                    finalized_metrics = {n.id: n.metrics for n in tick_nodes}
                    rep_updates = compute_reputation_updates(
                        all_sim, tick_nodes, finalized_metrics
                    )
                    with self.db.transaction() as conn:
                        for uid, new_rep in rep_updates.items():
                            conn.execute(
                                """
                                UPDATE users SET reputation_score = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (new_rep, uid, project.id),
                            )
                        conn.execute(
                            "UPDATE simulation_ticks SET last_completed_stage = 'reputation' WHERE id = ?",
                            (tick.id,),
                        )

                # 11. Stage 'aftermath' (+ atomic clock advance & tick completion)
                if _should_run("aftermath"):
                    current_stage = "aftermath"
                    refreshed_tick = self.db.get_tick(tick.id)
                    assert refreshed_tick is not None
                    active_sim_after_rep = self.db.list_sim_users(
                        project.id, active_only=True
                    )
                    known_fig_candidates = select_known_figures(active_sim_after_rep)
                    aftermath_res = await run_aftermath(
                        self.db,
                        self.router,
                        project=project,
                        tick=refreshed_tick,
                        current_chapter_num=chapter_num,
                        cartridges=cartridges,
                        known_figure_candidates=known_fig_candidates,
                        tracker=tracker,
                    )
                    telemetry = tracker.to_tick_metadata_fields()
                    merged_cache_stats = {
                        **refreshed_tick.metadata.cache_stats,
                        **telemetry["cache_stats"],
                    }
                    merged_meta = refreshed_tick.metadata.model_copy(
                        update={
                            "token_usage": telemetry["token_usage"],
                            "cache_stats": merged_cache_stats,
                            "warnings": list(
                                dict.fromkeys(
                                    [*refreshed_tick.metadata.warnings, *telemetry["warnings"]]
                                )
                            ),
                            "errors": [*refreshed_tick.metadata.errors, *telemetry["errors"]],
                            "aftermath_pending": False,
                        }
                    )

                    sim_by_id_after = {u.id: u for u in active_sim_after_rep}
                    space_merge_uids = set(
                        aftermath_res.founder_space_assignments.keys()
                    ) | set(aftermath_res.voluntary_space_joins.keys())

                    with self.db.transaction() as conn:
                        for splinter in aftermath_res.new_splinter_spaces:
                            conn.execute(
                                """
                                INSERT INTO spaces (
                                    project_id, space_id, platform_id, display_name,
                                    is_default, is_active, local_culture_note, created_sim_day
                                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    splinter.project_id,
                                    splinter.space_id,
                                    splinter.platform_id,
                                    splinter.display_name,
                                    int(splinter.is_default),
                                    int(splinter.is_active),
                                    splinter.local_culture_note,
                                    splinter.created_sim_day,
                                ),
                            )
                        if aftermath_res.new_era is not None:
                            era = aftermath_res.new_era
                            conn.execute(
                                """
                                INSERT INTO fandom_eras (
                                    id, project_id, era_index, title,
                                    chapter_range, sim_day_range, summary
                                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                                """,
                                (
                                    era.id,
                                    era.project_id,
                                    era.era_index,
                                    era.title,
                                    era.chapter_range,
                                    era.sim_day_range,
                                    era.summary,
                                ),
                            )
                        conn.execute(
                            """
                            INSERT INTO zeitgeist_state (project_id, updated_sim_day, state_json)
                            VALUES (?, ?, ?)
                            ON CONFLICT(project_id) DO UPDATE SET
                                updated_sim_day = excluded.updated_sim_day,
                                state_json = excluded.state_json
                            """,
                            (
                                project.id,
                                refreshed_tick.sim_day,
                                aftermath_res.zeitgeist.model_dump_json(),
                            ),
                        )
                        for sid, note in aftermath_res.space_culture_notes.items():
                            conn.execute(
                                """
                                UPDATE spaces SET local_culture_note = ?
                                WHERE project_id = ? AND space_id = ?
                                """,
                                (note, project.id, sid),
                            )
                        for uid, fields in aftermath_res.sim_user_updates.items():
                            if "personal_history" in fields:
                                conn.execute(
                                    """
                                    UPDATE users SET personal_history_json = ?
                                    WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                    """,
                                    (json.dumps(fields["personal_history"]), uid, project.id),
                                )
                            if "current_lenses" in fields:
                                conn.execute(
                                    """
                                    UPDATE users SET current_lenses_json = ?
                                    WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                    """,
                                    (json.dumps(fields["current_lenses"]), uid, project.id),
                                )
                            if "reading_state" in fields:
                                conn.execute(
                                    """
                                    UPDATE users SET reading_state_json = ?
                                    WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                    """,
                                    (fields["reading_state"].model_dump_json(), uid, project.id),
                                )
                        # Safeguard #1: deduplicated ordered union of existing + founder + voluntary spaces
                        for uid in space_merge_uids:
                            existing_u = sim_by_id_after.get(uid)
                            if existing_u is None:
                                continue
                            merged_spaces = list(
                                dict.fromkeys(
                                    [
                                        *existing_u.active_spaces,
                                        *aftermath_res.founder_space_assignments.get(uid, ()),
                                        *aftermath_res.voluntary_space_joins.get(uid, ()),
                                    ]
                                )
                            )
                            conn.execute(
                                """
                                UPDATE users SET active_spaces_json = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (json.dumps(merged_spaces), uid, project.id),
                            )
                        # Upsert sparse directed user_relationships + prune Top 6 per user_a_id
                        touched_rel_users: set[str] = set()
                        for rel in aftermath_res.relationship_updates:
                            conn.execute(
                                """
                                INSERT INTO user_relationships (
                                    project_id, user_a_id, user_b_id,
                                    interaction_count, affinity, memory_note, last_sim_day
                                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(project_id, user_a_id, user_b_id) DO UPDATE SET
                                    interaction_count = excluded.interaction_count,
                                    affinity = excluded.affinity,
                                    memory_note = excluded.memory_note,
                                    last_sim_day = excluded.last_sim_day
                                """,
                                (
                                    rel.project_id,
                                    rel.user_a_id,
                                    rel.user_b_id,
                                    rel.interaction_count,
                                    rel.affinity,
                                    rel.memory_note,
                                    rel.last_sim_day,
                                ),
                            )
                            touched_rel_users.add(rel.user_a_id)
                        for ua_id in touched_rel_users:
                            rows = conn.execute(
                                """
                                SELECT user_b_id FROM user_relationships
                                WHERE project_id = ? AND user_a_id = ?
                                ORDER BY interaction_count DESC, ABS(affinity) DESC, last_sim_day DESC
                                """,
                                (project.id, ua_id),
                            ).fetchall()
                            to_drop = [r["user_b_id"] for r in rows[6:]]
                            if to_drop:
                                placeholders = ",".join("?" for _ in to_drop)
                                conn.execute(
                                    f"""
                                    DELETE FROM user_relationships
                                    WHERE project_id = ? AND user_a_id = ? AND user_b_id IN ({placeholders})
                                    """,
                                    [project.id, ua_id, *to_drop],
                                )
                        for pending_tid in aftermath_res.swept_pending_tick_ids:
                            row = conn.execute(
                                "SELECT metadata_json FROM simulation_ticks WHERE id = ?",
                                (pending_tid,),
                            ).fetchone()
                            if row is not None:
                                p_meta = TickMetadata.model_validate_json(
                                    row["metadata_json"] or "{}"
                                ).model_copy(update={"aftermath_pending": False})
                                conn.execute(
                                    "UPDATE simulation_ticks SET metadata_json = ? WHERE id = ?",
                                    (p_meta.model_dump_json(), pending_tid),
                                )

                        # Guard end-of-tick clock advancement with clock_advanced == 0
                        if not refreshed_tick.clock_advanced:
                            if advance_clock:
                                conn.execute(
                                    "UPDATE projects SET sim_day = ? WHERE id = ?",
                                    (refreshed_tick.sim_day, project.id),
                                )
                            conn.execute(
                                """
                                UPDATE simulation_ticks
                                SET last_completed_stage = 'aftermath',
                                    status = 'completed',
                                    clock_advanced = 1,
                                    metadata_json = ?
                                WHERE id = ?
                                """,
                                (merged_meta.model_dump_json(), tick.id),
                            )
                        else:
                            conn.execute(
                                """
                                UPDATE simulation_ticks
                                SET last_completed_stage = 'aftermath',
                                    status = 'completed',
                                    metadata_json = ?
                                WHERE id = ?
                                """,
                                (merged_meta.model_dump_json(), tick.id),
                            )

        except Exception as exc:
            self.db.fail_tick(tick.id, f"[{current_stage}] {exc}")
            raise TickExecutionError(tick.id, current_stage, exc) from exc

        completed = self.db.get_tick(tick.id)
        assert completed is not None
        return completed

    # -----------------------------------------------------------------------
    # Shared Aftermath Commit Helper (Used by time_skip, human_intervention, consolidate)
    # -----------------------------------------------------------------------

    async def _commit_aftermath_stage(
        self,
        tick: SimulationTick,
        *,
        project: Project,
        current_chapter_num: int,
        cartridges: Mapping[str, PlatformCartridge],
        tracker: TickUsageTracker,
        advance_clock: bool,
    ) -> SimulationTick:
        refreshed_tick = self.db.get_tick(tick.id)
        assert refreshed_tick is not None
        active_sim_after_rep = self.db.list_sim_users(project.id, active_only=True)
        known_fig_candidates = select_known_figures(active_sim_after_rep)
        aftermath_res = await run_aftermath(
            self.db,
            self.router,
            project=project,
            tick=refreshed_tick,
            current_chapter_num=max(1, current_chapter_num),
            cartridges=cartridges,
            known_figure_candidates=known_fig_candidates,
            tracker=tracker,
        )
        telemetry = tracker.to_tick_metadata_fields()
        merged_token_usage = dict(refreshed_tick.metadata.token_usage)
        for k, v in telemetry["token_usage"].items():
            merged_token_usage[k] = merged_token_usage.get(k, 0) + v
        merged_cache_stats = {
            **refreshed_tick.metadata.cache_stats,
            **telemetry["cache_stats"],
        }
        merged_meta = refreshed_tick.metadata.model_copy(
            update={
                "token_usage": merged_token_usage,
                "cache_stats": merged_cache_stats,
                "warnings": list(
                    dict.fromkeys(
                        [*refreshed_tick.metadata.warnings, *telemetry["warnings"]]
                    )
                ),
                "errors": [*refreshed_tick.metadata.errors, *telemetry["errors"]],
                "aftermath_pending": False,
            }
        )

        sim_by_id_after = {u.id: u for u in active_sim_after_rep}
        space_merge_uids = set(aftermath_res.founder_space_assignments.keys()) | set(
            aftermath_res.voluntary_space_joins.keys()
        )

        with self.db.transaction() as conn:
            for splinter in aftermath_res.new_splinter_spaces:
                conn.execute(
                    """
                    INSERT INTO spaces (
                        project_id, space_id, platform_id, display_name,
                        is_default, is_active, local_culture_note, created_sim_day
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        splinter.project_id,
                        splinter.space_id,
                        splinter.platform_id,
                        splinter.display_name,
                        int(splinter.is_default),
                        int(splinter.is_active),
                        splinter.local_culture_note,
                        splinter.created_sim_day,
                    ),
                )
            if aftermath_res.new_era is not None:
                era = aftermath_res.new_era
                conn.execute(
                    """
                    INSERT INTO fandom_eras (
                        id, project_id, era_index, title,
                        chapter_range, sim_day_range, summary
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        era.id,
                        era.project_id,
                        era.era_index,
                        era.title,
                        era.chapter_range,
                        era.sim_day_range,
                        era.summary,
                    ),
                )
            conn.execute(
                """
                INSERT INTO zeitgeist_state (project_id, updated_sim_day, state_json)
                VALUES (?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    updated_sim_day = excluded.updated_sim_day,
                    state_json = excluded.state_json
                """,
                (
                    project.id,
                    refreshed_tick.sim_day,
                    aftermath_res.zeitgeist.model_dump_json(),
                ),
            )
            for sid, note in aftermath_res.space_culture_notes.items():
                conn.execute(
                    """
                    UPDATE spaces SET local_culture_note = ?
                    WHERE project_id = ? AND space_id = ?
                    """,
                    (note, project.id, sid),
                )
            for uid, fields in aftermath_res.sim_user_updates.items():
                if "personal_history" in fields:
                    conn.execute(
                        """
                        UPDATE users SET personal_history_json = ?
                        WHERE id = ? AND project_id = ? AND account_role = 'sim'
                        """,
                        (json.dumps(fields["personal_history"]), uid, project.id),
                    )
                if "current_lenses" in fields:
                    conn.execute(
                        """
                        UPDATE users SET current_lenses_json = ?
                        WHERE id = ? AND project_id = ? AND account_role = 'sim'
                        """,
                        (json.dumps(fields["current_lenses"]), uid, project.id),
                    )
                if "reading_state" in fields:
                    conn.execute(
                        """
                        UPDATE users SET reading_state_json = ?
                        WHERE id = ? AND project_id = ? AND account_role = 'sim'
                        """,
                        (fields["reading_state"].model_dump_json(), uid, project.id),
                    )
            for uid in space_merge_uids:
                existing_u = sim_by_id_after.get(uid)
                if existing_u is None:
                    continue
                merged_spaces = list(
                    dict.fromkeys(
                        [
                            *existing_u.active_spaces,
                            *aftermath_res.founder_space_assignments.get(uid, ()),
                            *aftermath_res.voluntary_space_joins.get(uid, ()),
                        ]
                    )
                )
                conn.execute(
                    """
                    UPDATE users SET active_spaces_json = ?
                    WHERE id = ? AND project_id = ? AND account_role = 'sim'
                    """,
                    (json.dumps(merged_spaces), uid, project.id),
                )
            touched_rel_users: set[str] = set()
            for rel in aftermath_res.relationship_updates:
                conn.execute(
                    """
                    INSERT INTO user_relationships (
                        project_id, user_a_id, user_b_id,
                        interaction_count, affinity, memory_note, last_sim_day
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(project_id, user_a_id, user_b_id) DO UPDATE SET
                        interaction_count = excluded.interaction_count,
                        affinity = excluded.affinity,
                        memory_note = excluded.memory_note,
                        last_sim_day = excluded.last_sim_day
                    """,
                    (
                        rel.project_id,
                        rel.user_a_id,
                        rel.user_b_id,
                        rel.interaction_count,
                        rel.affinity,
                        rel.memory_note,
                        rel.last_sim_day,
                    ),
                )
                touched_rel_users.add(rel.user_a_id)
            for ua_id in touched_rel_users:
                rows = conn.execute(
                    """
                    SELECT user_b_id FROM user_relationships
                    WHERE project_id = ? AND user_a_id = ?
                    ORDER BY interaction_count DESC, ABS(affinity) DESC, last_sim_day DESC
                    """,
                    (project.id, ua_id),
                ).fetchall()
                to_drop = [r["user_b_id"] for r in rows[6:]]
                if to_drop:
                    placeholders = ",".join("?" for _ in to_drop)
                    conn.execute(
                        f"""
                        DELETE FROM user_relationships
                        WHERE project_id = ? AND user_a_id = ? AND user_b_id IN ({placeholders})
                        """,
                        [project.id, ua_id, *to_drop],
                    )
            for pending_tid in aftermath_res.swept_pending_tick_ids:
                row = conn.execute(
                    "SELECT metadata_json FROM simulation_ticks WHERE id = ?",
                    (pending_tid,),
                ).fetchone()
                if row is not None:
                    p_meta = TickMetadata.model_validate_json(
                        row["metadata_json"] or "{}"
                    ).model_copy(update={"aftermath_pending": False})
                    conn.execute(
                        "UPDATE simulation_ticks SET metadata_json = ? WHERE id = ?",
                        (p_meta.model_dump_json(), pending_tid),
                    )
            if not refreshed_tick.clock_advanced:
                if advance_clock:
                    conn.execute(
                        "UPDATE projects SET sim_day = ? WHERE id = ?",
                        (refreshed_tick.sim_day, project.id),
                    )
                conn.execute(
                    """
                    UPDATE simulation_ticks
                    SET last_completed_stage = 'aftermath',
                        status = 'completed',
                        clock_advanced = 1,
                        metadata_json = ?
                    WHERE id = ?
                    """,
                    (merged_meta.model_dump_json(), refreshed_tick.id),
                )
            else:
                conn.execute(
                    """
                    UPDATE simulation_ticks
                    SET last_completed_stage = 'aftermath',
                        status = 'completed',
                        metadata_json = ?
                    WHERE id = ?
                    """,
                    (merged_meta.model_dump_json(), refreshed_tick.id),
                )
        updated = self.db.get_tick(refreshed_tick.id)
        assert updated is not None
        return updated

    # -----------------------------------------------------------------------
    # B. "Pass Time" / Long-Tail & Hiatus Tick (tick_type = "time_skip")
    # -----------------------------------------------------------------------

    async def run_time_skip(
        self,
        project_id: str,
        *,
        delta_days: int,
    ) -> SimulationTick:
        if delta_days < 1:
            raise ValueError(f"delta_days must be >= 1, got {delta_days}")
        project = self.db.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")

        tick = self.db.create_tick(
            project_id=project_id,
            tick_type="time_skip",
            start_sim_day=project.sim_day,
            sim_day=project.sim_day + delta_days,
            chapter_num=None,
            clock_advanced=False,
            metadata=TickMetadata(
                advance_clock=True,
                cache_stats={"delta_days": delta_days},
            ),
        )
        return await self._run_time_skip_pipeline(tick)

    async def _run_time_skip_pipeline(self, tick: SimulationTick) -> SimulationTick:
        stages = CANONICAL_STAGES["time_skip"]
        last_idx = (
            stages.index(tick.last_completed_stage)
            if tick.last_completed_stage
            else -1
        )

        def _should_run(stage: str) -> bool:
            return stages.index(stage) > last_idx

        tracker = self.router.create_usage_tracker()
        current_stage = "init"
        cartridges = {c.platform_id: c for c in self.registry.list_all()}
        delta_days = max(
            1,
            int(
                tick.metadata.cache_stats.get(
                    "delta_days", max(1, tick.sim_day - tick.start_sim_day)
                )
            ),
        )

        try:
            async with self.router.cache_session(tracker) as session:
                project = self.db.get_project(tick.project_id)
                assert project is not None

                # 1. Stage 'time_skip_decay'
                if _should_run("time_skip_decay"):
                    current_stage = "time_skip_decay"
                    all_sim = self.db.list_sim_users(project.id, active_only=False)
                    days_since_last = (
                        max(0, tick.sim_day - project.last_chapter_sim_day)
                        if project.last_chapter_num > 0
                        else 0
                    )
                    prior_chapters = self.db.list_chapters(project.id)
                    author_user = self.db.get_human_author(project.id)
                    author_nodes = [
                        n
                        for n in self.db.list_content_nodes(project.id)
                        if n.author_id == author_user.id
                        and n.sim_day >= project.last_chapter_sim_day
                    ]
                    cadence_trend = build_cadence_trend(
                        prior_chapters,
                        current_word_count=(
                            prior_chapters[-1].word_count if prior_chapters else 0
                        ),
                        days_since_last_chapter=days_since_last,
                        recent_human_author_posts=len(author_nodes),
                    )
                    decay_res = compute_time_skip_decay(
                        project.dynamics,
                        all_sim,
                        delta_days=delta_days,
                        current_chapter_num=project.last_chapter_num,
                        days_since_last_chapter=days_since_last,
                        rng=self.rng,
                    )
                    reawakened_set = set(decay_res.reawakened_ids)
                    active_after = [
                        u.model_copy(update={"is_dormant": False})
                        if u.id in reawakened_set
                        else u
                        for u in all_sim
                        if (not u.is_dormant or u.id in reawakened_set)
                    ]
                    spaces = self.db.list_spaces(project.id, active_only=True)
                    latecomer_count = compute_time_skip_latecomer_count(
                        decay_res.dynamics,
                        delta_days=delta_days,
                        active_sim_count=len(active_after),
                        last_chapter_num=project.last_chapter_num,
                        catalysts=decay_res.catalysts,
                        rng=self.rng,
                    )
                    latecomers: list[User] = []
                    effective_checkpoint_k = decay_res.checkpoint_k
                    if latecomer_count > 0 and prior_chapters:
                        default_spaces_by_platform: dict[str, list[str]] = defaultdict(list)
                        for sp in spaces:
                            if sp.is_default:
                                default_spaces_by_platform[sp.platform_id].append(sp.space_id)
                        late_k = (
                            effective_checkpoint_k
                            if effective_checkpoint_k is not None
                            else (
                                max(1, project.last_chapter_num - 1)
                                if project.last_chapter_num > 1
                                else None
                            )
                        )
                        raw_latecomers = await spawn_user_cohort(
                            self.router,
                            project=project,
                            signals=prior_chapters[-1].signals,
                            count=latecomer_count,
                            current_chapter_num=project.last_chapter_num,
                            current_sim_day=tick.start_sim_day + 1,
                            checkpoint_k=late_k,
                            existing_users=self.db.list_users(project.id),
                            default_spaces_by_platform=default_spaces_by_platform,
                            registry=self.registry,
                            tracker=tracker,
                            rng=self.rng,
                        )
                        max_join_day = max(tick.start_sim_day + 1, tick.sim_day - 1)
                        for lu in raw_latecomers:
                            join_d = self.rng.randint(tick.start_sim_day + 1, max_join_day)
                            att = lu.reading_state.attention if lu.reading_state else 0.5
                            if (
                                project.last_chapter_num > 1
                                and late_k is not None
                                and self.rng.random() < 0.35
                            ):
                                rs_late = ReadingState(
                                    status="behind",
                                    last_chapter_read=late_k,
                                    attention=att,
                                )
                                if effective_checkpoint_k is None:
                                    effective_checkpoint_k = late_k
                            else:
                                rs_late = ReadingState(
                                    status="caught_up",
                                    last_chapter_read=project.last_chapter_num,
                                    attention=att,
                                )
                            rs_late.validate_against_chapter(project.last_chapter_num)
                            latecomers.append(
                                lu.model_copy(
                                    update={
                                        "joined_sim_day": join_d,
                                        "reading_state": rs_late,
                                    }
                                )
                            )

                    mod_changes = assign_space_moderators(
                        [*active_after, *latecomers], spaces, cartridges
                    )

                    new_cache_stats = dict(tick.metadata.cache_stats)
                    new_cache_stats["checkpoint_k"] = effective_checkpoint_k
                    new_cache_stats["latecomer_user_ids"] = [lu.id for lu in latecomers]
                    new_meta = tick.metadata.model_copy(
                        update={
                            "days_since_last_chapter": days_since_last,
                            "cadence_trend": cadence_trend,
                            "catalysts": decay_res.catalysts,
                            "cache_stats": new_cache_stats,
                        }
                    )
                    with self.db.transaction() as conn:
                        conn.execute(
                            "UPDATE projects SET dynamics_json = ? WHERE id = ?",
                            (decay_res.dynamics.model_dump_json(), project.id),
                        )
                        for lu in latecomers:
                            self.db._insert_user_conn(conn, lu)
                        for uid, new_rep in decay_res.reputation_updates.items():
                            conn.execute(
                                """
                                UPDATE users SET reputation_score = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (new_rep, uid, project.id),
                            )
                        for uid in decay_res.reawakened_ids:
                            conn.execute(
                                """
                                UPDATE users SET is_dormant = 0
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (uid, project.id),
                            )
                        for uid, rs in decay_res.reading_state_updates.items():
                            conn.execute(
                                """
                                UPDATE users SET reading_state_json = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (rs.model_dump_json(), uid, project.id),
                            )
                        for uid, mod_spaces in mod_changes.items():
                            conn.execute(
                                """
                                UPDATE users SET is_mod_spaces_json = ?
                                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                                """,
                                (json.dumps(mod_spaces), uid, project.id),
                            )
                        conn.execute(
                            """
                            UPDATE simulation_ticks
                            SET last_completed_stage = 'time_skip_decay', metadata_json = ?
                            WHERE id = ?
                            """,
                            (new_meta.model_dump_json(), tick.id),
                        )
                    tick = self.db.get_tick(tick.id)  # type: ignore[assignment]
                    assert tick is not None

                # Reload state after decay
                project = self.db.get_project(tick.project_id)
                assert project is not None
                active_sim_users = self.db.list_sim_users(project.id, active_only=True)
                spaces = self.db.list_spaces(project.id, active_only=True)
                spaces_by_id = {s.space_id: s for s in spaces}
                zeitgeist_rec = self.db.get_zeitgeist(project.id)
                zeitgeist = zeitgeist_rec.state if zeitgeist_rec else ZeitgeistState()
                eras = self.db.list_eras(project.id)
                all_users = self.db.list_users(project.id)
                handle_by_id = {u.id: u.handle for u in all_users}
                author_roles_by_id: dict[str, AccountRole] = {
                    u.id: u.account_role for u in all_users
                }
                all_relationships = self.db.list_project_relationships(project.id)
                rels_by_user: dict[str, list[UserRelationship]] = defaultdict(list)
                for rel in all_relationships:
                    rels_by_user[rel.user_a_id].append(rel)
                checkpoint_k: int | None = tick.metadata.cache_stats.get("checkpoint_k")
                chapter_num = project.last_chapter_num

                # 2. Stage 'time_skip_wave' (multi-day hiatus engine: latecomers + multi-root revivals + scaled bursts)
                if _should_run("time_skip_wave"):
                    current_stage = "time_skip_wave"
                    latecomer_ids = set(
                        tick.metadata.cache_stats.get("latecomer_user_ids", [])
                    )
                    latecomer_users = [
                        u for u in active_sim_users if u.id in latecomer_ids
                    ]
                    use_hiatus_bursts = (
                        delta_days >= 3
                        and len(active_sim_users) >= 6
                        and project.dynamics.visibility >= 0.15
                        and chapter_num >= 1
                    )
                    ts_budget = compute_time_skip_budget(
                        project.dynamics,
                        delta_days=delta_days,
                        active_sim_count=len(active_sim_users),
                        catalysts=tick.metadata.catalysts,
                        max_cached_calls=self.router.config.max_cached_calls_per_tick,
                        rng=self.rng,
                    )
                    r1_target = (
                        min(10, max(6, len(latecomer_users) + 4))
                        if use_hiatus_bursts
                        else ts_budget.round_1_count
                    )
                    featured_latecomers = latecomer_users[: (6 if delta_days >= 14 else 4)]
                    reg_needed = max(0, r1_target - len(featured_latecomers))
                    r1_regulars = self._sample_participants(
                        active_sim_users,
                        reg_needed,
                        newcomer_share=0.0,
                        current_chapter_num=max(1, chapter_num),
                        exclude_ids={u.id for u in featured_latecomers},
                    )
                    r1_users = [*featured_latecomers, *r1_regulars]
                    r2_users = (
                        self._sample_participants(
                            active_sim_users,
                            ts_budget.round_2_count,
                            newcomer_share=0.0,
                            current_chapter_num=max(1, chapter_num),
                        )
                        if (not use_hiatus_bursts and ts_budget.round_2_count > 0)
                        else []
                    )
                    all_planned_users = list(
                        {
                            u.id: u
                            for u in [
                                *r1_users,
                                *r2_users,
                                *(active_sim_users if use_hiatus_bursts else []),
                            ]
                        }.values()
                    )

                    # Lazy cache policy for time_skip_wave:
                    # - checkpoint K warmed only if N > 1 and >= 2 participating behind users at K
                    # - full story warmed above explicit threshold only if >= 2 participating caught_up users
                    full_cache: StoryCacheHandle | None = None
                    cp_cache: StoryCacheHandle | None = None
                    if chapter_num >= 1 and all_planned_users:
                        chapters_up_to_n = self.db.list_chapters(
                            project.id, up_to_chapter_num=chapter_num
                        )
                        if chapters_up_to_n:
                            caught_up_count = sum(
                                1
                                for u in all_planned_users
                                if u.reading_state is not None
                                and u.reading_state.status == "caught_up"
                            )
                            if caught_up_count > 0:
                                full_cache = await session.warm_full_story(
                                    chapters_up_to_n,
                                    work_type=project.work_type,
                                    fandom_context=project.fandom_context,
                                    participating_caught_up_count=caught_up_count,
                                    min_participants_for_explicit_cache=2,
                                )
                            if chapter_num > 1 and checkpoint_k is not None:
                                behind_at_k = sum(
                                    1
                                    for u in all_planned_users
                                    if u.reading_state is not None
                                    and u.reading_state.status == "behind"
                                    and u.reading_state.last_chapter_read == checkpoint_k
                                )
                                if behind_at_k > 0:
                                    cp_cache = await session.warm_checkpoint(
                                        chapters_up_to_n,
                                        checkpoint_k,
                                        chapter_num,
                                        participating_behind_count=behind_at_k,
                                        work_type=project.work_type,
                                        fandom_context=project.fandom_context,
                                    )

                    all_project_nodes = self.db.list_content_nodes(project.id)
                    nodes_by_id = {n.id: n for n in all_project_nodes}
                    tick_chapter_map = {
                        t.id: t.chapter_num for t in self.db.list_ticks(project.id)
                    }
                    rep_map = {u.id: u.reputation_score for u in active_sim_users}
                    latest_chapter = (
                        self.db.get_chapter(project.id, chapter_num)
                        if chapter_num >= 1
                        else None
                    )
                    has_memes = bool(zeitgeist.active_memes_with_age)

                    r1_schedule = _schedule_time_skip_round1(
                        len(r1_users),
                        start_sim_day=tick.start_sim_day,
                        end_sim_day=tick.sim_day,
                        rng=self.rng,
                    )
                    used_slots: set[tuple[int, int]] = {
                        (d, m) for d, m, _ in r1_schedule
                    }

                    # Round 1: latecomer discovery posts + multi-root revivals + fresh hiatus threads
                    priority_ids: set[str] = (
                        {r.node_id for r in zeitgeist.active_predictions}
                        | {r.node_id for r in zeitgeist.iconic_moments}
                        | {n.id for n in all_project_nodes if n.node_type == "fanwork"}
                    )
                    revived_root_counts: Counter[str] = Counter()
                    revived_node_counts: Counter[str] = Counter()
                    r1_prompts: list[BrokeredPrompt] = []
                    r1_days: list[int] = []
                    r1_timestamps: list[str] = []
                    for idx, u in enumerate(r1_users):
                        picked = self._pick_user_platform_and_space(u, spaces_by_id)
                        if picked is None:
                            continue
                        cart, sp = picked
                        node_day, _node_min, node_ts = r1_schedule[idx]
                        is_late = u.id in latecomer_ids
                        if is_late:
                            min_late_day = max(u.joined_sim_day, tick.start_sim_day + 1)
                            if node_day < min_late_day:
                                node_day = self.rng.randint(
                                    min_late_day, max(min_late_day, tick.sim_day)
                                )
                                node_ts = _format_sim_timestamp(node_day, _node_min)
                        ntype = sample_node_type_for_wave(
                            u, cart, "time_skip_wave", rng=self.rng
                        )
                        standalone_types: list[NodeType] = [
                            nt
                            for nt in cart.allowed_node_types
                            if nt in ("post", "thread", "fanwork")
                        ]
                        if (
                            is_late
                            and standalone_types
                            and self.rng.random() < 0.75
                        ):
                            non_fanwork = [
                                nt for nt in standalone_types if nt in ("post", "thread")
                            ]
                            ntype = self.rng.choice(non_fanwork or standalone_types)
                        elif (
                            (r2_users or use_hiatus_bursts)
                            and standalone_types
                            and ntype in ("reply", "quote")
                            and idx < max(1, len(r1_users) // 2)
                            and self.rng.random() < 0.55
                        ):
                            ntype = sample_node_type_for_wave(
                                u,
                                cart,
                                "time_skip_wave",
                                allowed_override=standalone_types,
                                rng=self.rng,
                            )

                        target_node: ContentNode | None = None
                        quoted_node: ContentNode | None = None
                        bleed_exposed = False
                        if ntype in ("reply", "quote"):
                            action: Any = "quote" if ntype == "quote" else "reply"
                            cands = select_feed_candidates(
                                u,
                                cart,
                                all_project_nodes,
                                nodes_by_id=nodes_by_id,
                                author_reputations=rep_map,
                                relationships=rels_by_user.get(u.id, ()),
                                action_type=action,
                                current_chapter_num=max(1, chapter_num),
                                tick_chapter_map=tick_chapter_map,
                                current_sim_day=node_day,
                                already_targeted_counts=revived_node_counts,
                                already_targeted_root_counts=revived_root_counts,
                                recency_decay_rate=0.02,
                                priority_node_ids=priority_ids,
                                rng=self.rng,
                                limit=8,
                            )
                            if cands:
                                roots_by_author: set[str] = {
                                    pn.root_id
                                    for pn in all_project_nodes
                                    if pn.author_id == u.id
                                }
                                unrevived = [
                                    c for c in cands if revived_root_counts[c.root_id] == 0
                                ]
                                fresh_for_u = (
                                    [c for c in unrevived if c.root_id not in roots_by_author]
                                    or [c for c in cands if c.root_id not in roots_by_author]
                                    or unrevived
                                    or cands
                                )
                                cand_pool = fresh_for_u[:5]
                                cand_weights = [4.0, 2.5, 1.5, 1.0, 0.7][: len(cand_pool)]
                                chosen = self.rng.choices(
                                    cand_pool, weights=cand_weights, k=1
                                )[0]
                                revived_root_counts[chosen.root_id] += 1
                                revived_node_counts[chosen.id] += 1
                                if ntype == "reply":
                                    target_node = chosen
                                else:
                                    quoted_node = chosen
                                bleed_exposed = is_candidate_bleed_for_behind(
                                    chosen, u, tick_chapter_map, max(1, chapter_num)
                                )
                            else:
                                ntype = (
                                    standalone_types[0]
                                    if standalone_types
                                    else cart.allowed_node_types[0]
                                )

                        access = resolve_story_access(
                            u,
                            current_chapter_num=max(1, chapter_num),
                            wave_stage="time_skip_wave",
                            full_story_cache=full_cache,
                            checkpoint_cache=cp_cache,
                            checkpoint_k=checkpoint_k,
                            latest_chapter=latest_chapter,
                            project=project,
                            force_detached=(chapter_num < 1),
                            rng=self.rng,
                        )
                        reg = compute_momentary_register(
                            u,
                            cart,
                            has_active_memes=has_memes,
                            is_reply=(ntype in ("reply", "quote")),
                            node_type=ntype,
                            rng=self.rng,
                        )
                        node_days_since = (
                            max(0, node_day - project.last_chapter_sim_day)
                            if chapter_num > 0
                            else 0
                        )
                        r1_prompts.append(
                            build_agent_prompt(
                                db=self.db,
                                project=project,
                                user=u,
                                cartridge=cart,
                                space=sp,
                                node_type=ntype,
                                wave_stage="time_skip_wave",
                                current_chapter_num=max(1, chapter_num),
                                current_sim_day=node_day,
                                current_tick_id=tick.id,
                                zeitgeist=zeitgeist,
                                story_access=access,
                                register=reg,
                                days_since_last_chapter=node_days_since,
                                cadence_trend=tick.metadata.cadence_trend,
                                target_node=target_node,
                                quoted_node=quoted_node,
                                relationships=rels_by_user.get(u.id, ()),
                                handle_by_id=handle_by_id,
                                author_roles_by_id=author_roles_by_id,
                                eras=eras,
                                outsider_bleed_exposed=bleed_exposed,
                            )
                        )
                        r1_days.append(node_day)
                        r1_timestamps.append(node_ts)

                    r1_nodes = await generate_wave_nodes(
                        self.router,
                        r1_prompts,
                        tick_id=tick.id,
                        stage="time_skip_wave",
                        sim_day=tick.sim_day,
                        sim_days=r1_days,
                        timestamps=r1_timestamps,
                        current_chapter_num=max(1, chapter_num),
                        tracker=tracker,
                        allow_detached_overflow=True,
                    )

                    # Round 2: peer replies/quotes directly answering Round 1 hiatus posts
                    r2_nodes: list[ContentNode] = []
                    if r2_users and r1_nodes:
                        r1_by_id = {n.id: n for n in r1_nodes}
                        r1_openers = extract_overused_openers(r1_nodes)
                        used_pairs: set[tuple[str, str]] = set()
                        r2_target_counts: Counter[str] = Counter()
                        r2_prompts: list[BrokeredPrompt] = []
                        r2_days: list[int] = []
                        r2_timestamps: list[str] = []

                        for u in r2_users:
                            eligible_r1 = [
                                cand
                                for cand in r1_nodes
                                if cand.author_id != u.id
                                and cand.space_id in u.active_spaces
                                and cand.status == "active"
                                and not cand.payload.is_megathread
                                and (u.id, cand.id) not in used_pairs
                            ]
                            if not eligible_r1:
                                continue
                            eligible_r1.sort(
                                key=lambda n: (
                                    0 if n.parent_id is None else 1,
                                    r2_target_counts[n.id],
                                    n.sim_day,
                                )
                            )
                            top_cands = eligible_r1[: min(4, len(eligible_r1))]
                            target = self.rng.choice(top_cands)
                            sp = spaces_by_id.get(target.space_id)
                            if sp is None:
                                continue
                            cart = cartridges[target.platform_id]
                            interactive_types: list[NodeType] = [
                                nt
                                for nt in cart.allowed_node_types
                                if nt in ("reply", "quote")
                            ]
                            if not interactive_types:
                                continue
                            r2_ntype = sample_node_type_for_wave(
                                u,
                                cart,
                                "time_skip_wave",
                                allowed_override=interactive_types,
                                rng=self.rng,
                            )
                            used_pairs.add((u.id, target.id))
                            r2_target_counts[target.id] += 1

                            parent_min = (
                                _parse_minute_for_day(
                                    target.sim_timestamp, target.sim_day
                                )
                                or 10 * 60
                            )
                            r2_day, _r2_min, r2_ts = _schedule_time_skip_reply(
                                target.sim_day,
                                parent_min,
                                max_day=tick.sim_day,
                                used_slots=used_slots,
                                rng=self.rng,
                            )
                            access = resolve_story_access(
                                u,
                                current_chapter_num=max(1, chapter_num),
                                wave_stage="time_skip_wave",
                                full_story_cache=full_cache,
                                checkpoint_cache=cp_cache,
                                checkpoint_k=checkpoint_k,
                                latest_chapter=latest_chapter,
                                project=project,
                                force_detached=(chapter_num < 1),
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                u,
                                cart,
                                has_active_memes=has_memes,
                                is_reply=True,
                                node_type=r2_ntype,
                                rng=self.rng,
                            )
                            own_intra = [n for n in r1_nodes if n.author_id == u.id]
                            r2_days_since = (
                                max(0, r2_day - project.last_chapter_sim_day)
                                if chapter_num > 0
                                else 0
                            )
                            r2_prompts.append(
                                build_agent_prompt(
                                    db=self.db,
                                    project=project,
                                    user=u,
                                    cartridge=cart,
                                    space=sp,
                                    node_type=r2_ntype,
                                    wave_stage="time_skip_wave",
                                    current_chapter_num=max(1, chapter_num),
                                    current_sim_day=r2_day,
                                    current_tick_id=tick.id,
                                    zeitgeist=zeitgeist,
                                    story_access=access,
                                    register=reg,
                                    days_since_last_chapter=r2_days_since,
                                    cadence_trend=tick.metadata.cadence_trend,
                                    overused_openers=r1_openers,
                                    intra_tick_own_nodes=own_intra,
                                    target_node=target if r2_ntype == "reply" else None,
                                    quoted_node=target if r2_ntype == "quote" else None,
                                    relationships=rels_by_user.get(u.id, ()),
                                    handle_by_id=handle_by_id,
                                    author_roles_by_id=author_roles_by_id,
                                    eras=eras,
                                    extra_nodes_by_id=r1_by_id,
                                )
                            )
                            r2_days.append(r2_day)
                            r2_timestamps.append(r2_ts)

                        if r2_prompts:
                            r2_nodes = await generate_wave_nodes(
                                self.router,
                                r2_prompts,
                                tick_id=tick.id,
                                stage="time_skip_wave",
                                sim_day=tick.sim_day,
                                sim_days=r2_days,
                                timestamps=r2_timestamps,
                                current_chapter_num=max(1, chapter_num),
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )

                    # Declarative scaled hiatus timeline bursts & nested subtrees
                    ts_tb_nodes: list[ContentNode] = []
                    ts_st_nodes: list[ContentNode] = []
                    if use_hiatus_bursts:
                        ts_tb_specs: list[TimelineBurstSpec] = []
                        ts_tb_days: list[list[int]] = []
                        ts_tb_ts: list[list[str]] = []
                        ts_st_specs: list[NestedSubtreeSpec] = []
                        ts_st_days: list[list[int]] = []
                        ts_st_ts: list[list[str]] = []

                        ts_burst_counts = Counter(n.author_id for n in r1_nodes)
                        ts_per_tick_cap = 2 if delta_days < 14 else 3
                        r1_by_id_map = {n.id: n for n in r1_nodes}
                        r1_openers_ts = extract_overused_openers(r1_nodes)

                        for sp in spaces:
                            cart = cartridges[sp.platform_id]
                            sp_cu_pool = [
                                u
                                for u in active_sim_users
                                if sp.space_id in u.active_spaces
                                and can_participate_in_chapter_megathread(u)
                            ]
                            lo_sz, hi_sz = cart.burst_size_range

                            if cart.batch_burst_mode == "timeline_burst":
                                n_hiatus_tb = (
                                    1
                                    if (delta_days < 14 and project.dynamics.visibility < 0.55)
                                    else 2
                                )
                                prior_sp_nodes = [
                                    n
                                    for n in all_project_nodes
                                    if n.space_id == sp.space_id
                                    and n.status == "active"
                                    and n.node_type != "mod_notice"
                                ]
                                prior_sp_nodes.sort(
                                    key=lambda n: (
                                        1 if (n.id in priority_ids or n.root_id in priority_ids) else 0,
                                        n.metrics.likes + n.metrics.replies_count * 2,
                                    ),
                                    reverse=True,
                                )
                                seen_seed_roots: set[str] = set()
                                seed_pool: list[ContentNode] = []
                                for pn in prior_sp_nodes:
                                    if pn.root_id not in seen_seed_roots:
                                        seen_seed_roots.add(pn.root_id)
                                        seed_pool.append(pn)
                                        if len(seed_pool) >= 5:
                                            break
                                for rn in r1_nodes:
                                    if rn.space_id == sp.space_id and rn.status == "active":
                                        seed_pool.append(rn)
                                        if len(seed_pool) >= 8:
                                            break

                                for _ in range(n_hiatus_tb):
                                    b_sz = min(hi_sz, max(lo_sz, 5))
                                    chosen_tb = self._pick_burst_users(
                                        sp_cu_pool,
                                        b_sz,
                                        author_counts=ts_burst_counts,
                                        per_tick_cap=ts_per_tick_cap,
                                    )
                                    if len(chosen_tb) < 2:
                                        break
                                    for cu in chosen_tb:
                                        ts_burst_counts[cu.id] += 1
                                    ts_tb_specs.append(
                                        build_timeline_burst_prompt(
                                            project=project,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen_tb,
                                            allowed_node_types=list(cart.allowed_node_types),
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=max(1, chapter_num),
                                            wave_stage="time_skip_wave",
                                            seed_nodes=seed_pool,
                                            handle_by_id=handle_by_id,
                                            overused_openers=r1_openers_ts,
                                            db=self.db,
                                            rng=self.rng,
                                        )
                                    )
                                    b_days = sorted(
                                        self.rng.randint(
                                            tick.start_sim_day + 1,
                                            max(tick.start_sim_day + 1, tick.sim_day),
                                        )
                                        for _ in range(len(chosen_tb))
                                    )
                                    b_ts: list[str] = []
                                    last_d = -1
                                    cur_m = 9 * 60 + 30
                                    for d_val in b_days:
                                        if d_val != last_d:
                                            cur_m = self.rng.randint(9 * 60, 18 * 60)
                                            last_d = d_val
                                        else:
                                            cur_m = min(1435, cur_m + self.rng.randint(5, 25))
                                        b_ts.append(_format_sim_timestamp(d_val, cur_m))
                                    ts_tb_days.append(b_days)
                                    ts_tb_ts.append(b_ts)
                            else:
                                # Old-thread revivals across distinct prior roots
                                n_revive_st = 2 if delta_days < 14 else 3
                                prior_roots = [
                                    n
                                    for n in all_project_nodes
                                    if n.space_id == sp.space_id
                                    and n.parent_id is None
                                    and n.status == "active"
                                    and n.node_type != "mod_notice"
                                ]
                                prior_roots.sort(
                                    key=lambda n: (
                                        0 if revived_root_counts[n.id] == 0 else 1,
                                        0 if (n.id in priority_ids or n.node_type == "fanwork") else 1,
                                        -(n.metrics.replies_count * 2 + n.metrics.likes),
                                    )
                                )
                                for old_r in prior_roots[:n_revive_st]:
                                    turns = self.rng.randint(3, min(5, hi_sz))
                                    chosen_rev = self._pick_burst_users(
                                        sp_cu_pool,
                                        turns,
                                        author_counts=ts_burst_counts,
                                        per_tick_cap=ts_per_tick_cap,
                                        exclude_ids={old_r.author_id},
                                    )
                                    if len(chosen_rev) < 2:
                                        continue
                                    revived_root_counts[old_r.id] += 1
                                    max_t_map = {
                                        ru.id: min(2, max(1, ts_per_tick_cap - ts_burst_counts[ru.id]))
                                        for ru in chosen_rev
                                    }
                                    for ru in chosen_rev:
                                        ts_burst_counts[ru.id] += 1
                                    rev_day = self.rng.randint(
                                        tick.start_sim_day + 1,
                                        max(tick.start_sim_day + 1, tick.sim_day),
                                    )
                                    rev_start_m = self.rng.randint(10 * 60, 19 * 60)
                                    ts_st_specs.append(
                                        build_nested_subtree_prompt(
                                            db=self.db,
                                            project=project,
                                            anchor_node=old_r,
                                            root_node=old_r,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen_rev,
                                            target_turns=turns,
                                            max_turns_by_user=max_t_map,
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=max(1, chapter_num),
                                            wave_stage="time_skip_wave",
                                            overused_openers=r1_openers_ts,
                                            author_roles_by_id=author_roles_by_id,
                                            rng=self.rng,
                                        )
                                    )
                                    ts_st_days.append([rev_day] * turns)
                                    ts_st_ts.append(
                                        self._build_burst_timestamps(rev_day, rev_start_m, turns)
                                    )

                                # Fresh hiatus & latecomer standalone thread follow-up subtrees
                                n_fresh_st = 2 if delta_days < 14 else 3
                                fresh_roots = [
                                    n
                                    for n in r1_nodes
                                    if n.space_id == sp.space_id
                                    and n.parent_id is None
                                    and n.status == "active"
                                    and n.node_type != "mod_notice"
                                ]
                                fresh_roots.sort(
                                    key=lambda n: (0 if n.author_id in latecomer_ids else 1, n.sim_day)
                                )
                                for fr in fresh_roots[:n_fresh_st]:
                                    turns = self.rng.randint(3, min(4, hi_sz))
                                    chosen_fr = self._pick_burst_users(
                                        sp_cu_pool,
                                        turns,
                                        author_counts=ts_burst_counts,
                                        per_tick_cap=ts_per_tick_cap,
                                        exclude_ids={fr.author_id},
                                    )
                                    if len(chosen_fr) < 2:
                                        continue
                                    max_t_map = {
                                        fu.id: min(2, max(1, ts_per_tick_cap - ts_burst_counts[fu.id]))
                                        for fu in chosen_fr
                                    }
                                    for fu in chosen_fr:
                                        ts_burst_counts[fu.id] += 1
                                    reply_day = min(
                                        tick.sim_day,
                                        max(fr.sim_day, fr.sim_day + self.rng.randint(0, 1)),
                                    )
                                    fr_min = (
                                        _parse_minute_for_day(fr.sim_timestamp, fr.sim_day)
                                        or 10 * 60
                                    )
                                    reply_start_m = (
                                        min(1410, fr_min + self.rng.randint(25, 90))
                                        if reply_day == fr.sim_day
                                        else self.rng.randint(9 * 60, 17 * 60)
                                    )
                                    ts_st_specs.append(
                                        build_nested_subtree_prompt(
                                            db=self.db,
                                            project=project,
                                            anchor_node=fr,
                                            root_node=fr,
                                            cartridge=cart,
                                            space=sp,
                                            users=chosen_fr,
                                            target_turns=turns,
                                            max_turns_by_user=max_t_map,
                                            cache_handle=full_cache,
                                            allow_discourse_model=full_cache is None,
                                            zeitgeist=zeitgeist,
                                            current_chapter_num=max(1, chapter_num),
                                            wave_stage="time_skip_wave",
                                            overused_openers=r1_openers_ts,
                                            author_roles_by_id=author_roles_by_id,
                                            extra_nodes_by_id=r1_by_id_map,
                                            rng=self.rng,
                                        )
                                    )
                                    ts_st_days.append([reply_day] * turns)
                                    ts_st_ts.append(
                                        self._build_burst_timestamps(reply_day, reply_start_m, turns)
                                    )

                        if ts_tb_specs:
                            ts_tb_nodes = await generate_timeline_burst_nodes(
                                self.router,
                                ts_tb_specs,
                                tick_id=tick.id,
                                stage="time_skip_wave",
                                sim_day=tick.sim_day,
                                timestamps_by_batch=ts_tb_ts,
                                sim_days_by_batch=ts_tb_days,
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )
                        if ts_st_specs:
                            ts_st_nodes = await generate_nested_subtree_nodes(
                                self.router,
                                ts_st_specs,
                                tick_id=tick.id,
                                stage="time_skip_wave",
                                sim_day=tick.sim_day,
                                timestamps_by_batch=ts_st_ts,
                                sim_days_by_batch=ts_st_days,
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )

                    raw_wave_nodes = [*r1_nodes, *r2_nodes, *ts_tb_nodes, *ts_st_nodes]
                    # Enforce strict temporal causality (reply/quote strictly after target) & unique timestamps
                    ref_map: dict[str, ContentNode] = {
                        **nodes_by_id,
                        **{n.id: n for n in raw_wave_nodes},
                    }
                    used_slots_final: set[tuple[int, int]] = set()
                    wave_nodes: list[ContentNode] = []
                    for n in raw_wave_nodes:
                        cur_day = n.sim_day
                        cur_min = _parse_minute_for_day(n.sim_timestamp, cur_day)
                        if cur_min is None:
                            cur_min = 12 * 60
                        ref_id = n.parent_id or n.payload.quoted_node_id
                        if ref_id and ref_id in ref_map:
                            ref_node = ref_map[ref_id]
                            r_day = ref_node.sim_day
                            r_min = _parse_minute_for_day(ref_node.sim_timestamp, r_day)
                            if r_min is None:
                                r_min = 12 * 60
                            if (cur_day, cur_min) <= (r_day, r_min):
                                cur_day = r_day
                                cur_min = r_min + 2
                                if cur_min > 1439:
                                    if cur_day < tick.sim_day:
                                        cur_day += 1
                                        cur_min = 8 * 60
                                    else:
                                        cur_min = min(1439, r_min + 1)
                        while (cur_day, cur_min) in used_slots_final:
                            cur_min += 1
                            if cur_min > 1439:
                                if cur_day < tick.sim_day:
                                    cur_day += 1
                                    cur_min = 8 * 60
                                else:
                                    cur_min = 1439
                                    break
                        used_slots_final.add((cur_day, cur_min))
                        repaired = n.model_copy(
                            update={
                                "sim_day": cur_day,
                                "sim_timestamp": _format_sim_timestamp(cur_day, cur_min),
                            }
                        )
                        ref_map[repaired.id] = repaired
                        wave_nodes.append(repaired)
                    friction_map = {
                        u.id: (u.temperament.friction if u.temperament else 0.5)
                        for u in active_sim_users
                    }
                    new_metrics = compute_pass2_metrics(
                        wave_nodes,
                        dynamics=project.dynamics,
                        author_reputations=rep_map,
                        author_frictions=friction_map,
                        cartridges=cartridges,
                        relationships=all_relationships,
                        all_project_nodes=[*all_project_nodes, *wave_nodes],
                        rng=self.rng,
                    )
                    self.db.commit_stage_nodes(
                        tick.id,
                        "time_skip_wave",
                        wave_nodes,
                        metric_updates=new_metrics or None,
                    )

                await session.evict_all()

                # 3. Stage 'aftermath' (sweeps pending + advances projects.sim_day symmetrically)
                if _should_run("aftermath"):
                    current_stage = "aftermath"
                    return await self._commit_aftermath_stage(
                        tick,
                        project=project,
                        current_chapter_num=max(1, chapter_num),
                        cartridges=cartridges,
                        tracker=tracker,
                        advance_clock=True,
                    )

        except Exception as exc:
            self.db.fail_tick(tick.id, f"[{current_stage}] {exc}")
            raise TickExecutionError(tick.id, current_stage, exc) from exc

        completed = self.db.get_tick(tick.id)
        assert completed is not None
        return completed

    # -----------------------------------------------------------------------
    # C. Human Participation Tick (tick_type = "human_intervention")
    # -----------------------------------------------------------------------

    async def run_human_intervention(
        self,
        project_id: str,
        *,
        author_id: str,
        platform_id: str,
        space_id: str,
        node_type: NodeType,
        body: str,
        title: str | None = None,
        parent_id: str | None = None,
        quoted_node_id: str | None = None,
        force_aftermath: bool = False,
        aftermath_coalesce_n: int = 3,
    ) -> SimulationTick:
        project = self.db.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")

        author = self.db.get_user(project_id, author_id)
        if author is None:
            raise KeyError(f"Unknown author_id {author_id!r} in project {project_id!r}")
        if author.account_role not in ("human_author", "human_burner"):
            raise ValueError(
                f"Human intervention requires human_author or human_burner, got {author.account_role!r}"
            )

        cartridge = self.registry.get(platform_id)
        spaces = self.db.list_spaces(project_id, active_only=True)
        space = next((s for s in spaces if s.space_id == space_id), None)
        if space is None or space.platform_id != platform_id:
            raise ValueError(
                f"Space {space_id!r} is not an active space on platform {platform_id!r}"
            )

        # Safeguard #1: strictly enforce validate_node_type_for_account
        # (author_post is allowed ONLY for human_author, NEVER human_burner)
        if not validate_node_type_for_account(cartridge, node_type, author.account_role):
            raise ValueError(
                f"node_type={node_type!r} is not allowed for account_role={author.account_role!r} "
                f"on platform {platform_id!r}"
            )

        clean_body = body.strip()
        if not clean_body:
            raise ValueError("body must be non-empty")

        need_title = requires_title(cartridge, node_type)
        clean_title = title.strip() if (title and title.strip()) else None
        if need_title and not clean_title:
            raise ValueError(
                f"node_type={node_type!r} on platform {platform_id!r} requires a non-empty title"
            )
        if not need_title:
            clean_title = None

        root_id_for_reply: str | None = None
        if node_type == "reply":
            if not parent_id:
                raise ValueError("parent_id is required when node_type == 'reply'")
            parent_node = self.db.get_content_node(project_id, parent_id)
            if parent_node is None:
                raise ValueError(f"Unknown parent_id {parent_id!r}")
            root_node = self.db.get_content_node(project_id, parent_node.root_id)
            if root_node is None:
                raise ValueError(f"Unknown root_id {parent_node.root_id!r}")
            if parent_node.status != "active" or root_node.status != "active":
                raise ValueError(
                    f"Cannot reply to inactive/locked thread "
                    f"(parent_status={parent_node.status!r}, root_status={root_node.status!r})"
                )
            if parent_node.platform_id != platform_id or parent_node.space_id != space_id:
                raise ValueError("Reply parent must belong to the same platform and space")
            root_id_for_reply = root_node.id
        else:
            if parent_id is not None:
                raise ValueError(f"parent_id must be None for node_type={node_type!r}")

        quoted_platform_id: str | None = None
        if quoted_node_id is not None:
            qnode = self.db.get_content_node(project_id, quoted_node_id)
            if qnode is None:
                raise ValueError(f"Unknown quoted_node_id {quoted_node_id!r}")
            if qnode.status == "removed":
                raise ValueError(f"Cannot quote removed node {quoted_node_id!r}")
            if qnode.platform_id != platform_id:
                quoted_platform_id = qnode.platform_id

        tick = self.db.create_tick(
            project_id=project_id,
            tick_type="human_intervention",
            start_sim_day=project.sim_day,
            sim_day=project.sim_day,
            chapter_num=None,
            clock_advanced=True,
            metadata=TickMetadata(
                advance_clock=False,
                cache_stats={
                    "human_post_input": {
                        "author_id": author.id,
                        "platform_id": platform_id,
                        "space_id": space_id,
                        "node_type": node_type,
                        "body": clean_body,
                        "title": clean_title,
                        "parent_id": parent_id,
                        "root_id": root_id_for_reply,
                        "quoted_node_id": quoted_node_id,
                        "quoted_platform_id": quoted_platform_id,
                        "force_aftermath": force_aftermath,
                        "aftermath_coalesce_n": max(1, aftermath_coalesce_n),
                    }
                },
            ),
        )
        return await self._run_human_intervention_pipeline(tick)

    async def _run_human_intervention_pipeline(
        self, tick: SimulationTick
    ) -> SimulationTick:
        stages = CANONICAL_STAGES["human_intervention"]
        last_idx = (
            stages.index(tick.last_completed_stage)
            if tick.last_completed_stage
            else -1
        )

        def _should_run(stage: str) -> bool:
            return stages.index(stage) > last_idx

        tracker = self.router.create_usage_tracker()
        current_stage = "init"
        cartridges = {c.platform_id: c for c in self.registry.list_all()}
        hp_input = tick.metadata.cache_stats.get("human_post_input", {})
        force_aftermath = bool(hp_input.get("force_aftermath", False))
        coalesce_n = max(1, int(hp_input.get("aftermath_coalesce_n", 3)))

        try:
            async with self.router.cache_session(tracker) as session:
                project = self.db.get_project(tick.project_id)
                assert project is not None

                # 1. Stage 'human_post'
                if _should_run("human_post"):
                    current_stage = "human_post"
                    author = self.db.get_user(project.id, hp_input["author_id"])
                    assert author is not None
                    cart = cartridges[hp_input["platform_id"]]
                    latest_min = _get_latest_minute_on_day(
                        self.db, project.id, tick.sim_day
                    )
                    human_min = min(
                        1439, (latest_min + 2) if latest_min is not None else 9 * 60
                    )
                    human_ts = _format_sim_timestamp(tick.sim_day, human_min)

                    nid = uuid.uuid4().hex
                    parent_id = hp_input.get("parent_id")
                    root_id = hp_input.get("root_id") or nid

                    human_node = ContentNode(
                        id=nid,
                        project_id=project.id,
                        platform_id=hp_input["platform_id"],
                        space_id=hp_input["space_id"],
                        parent_id=parent_id,
                        root_id=root_id,
                        node_type=hp_input["node_type"],
                        author_id=author.id,
                        tick_id=tick.id,
                        stage="human_post",
                        sim_day=tick.sim_day,
                        sim_timestamp=human_ts,
                        payload=ContentNodePayload(
                            title=hp_input.get("title"),
                            body=hp_input["body"],
                            tags=["community"],
                            quoted_node_id=hp_input.get("quoted_node_id"),
                            quoted_platform_id=hp_input.get("quoted_platform_id"),
                            is_megathread=False,
                        ),
                        metrics=ContentNodeMetrics(),
                        status="active",
                    )
                    baseline = compute_human_post_metrics(
                        human_node,
                        author_role=author.account_role,
                        dynamics=project.dynamics,
                        cartridge=cart,
                        rng=self.rng,
                    )
                    human_node = human_node.model_copy(update={"metrics": baseline})
                    existing_nodes_by_id = {
                        n.id: n for n in self.db.list_content_nodes(project.id)
                    }
                    target_updates = compute_target_count_updates(
                        [human_node], existing_nodes_by_id, cartridges
                    )
                    self.db.commit_stage_nodes(
                        tick.id,
                        "human_post",
                        [human_node],
                        metric_updates=target_updates or None,
                    )

                # 2. Stage 'reactive_wave'
                if _should_run("reactive_wave"):
                    current_stage = "reactive_wave"
                    hp_nodes = self.db.list_content_nodes(
                        project.id, tick_id=tick.id, stage="human_post"
                    )
                    if not hp_nodes:
                        self.db.commit_stage_nodes(tick.id, "reactive_wave", [])
                    else:
                        human_node = hp_nodes[0]
                        author = self.db.get_user(project.id, human_node.author_id)
                        assert author is not None
                        cart = cartridges[human_node.platform_id]
                        spaces_by_id = {
                            s.space_id: s
                            for s in self.db.list_spaces(project.id, active_only=True)
                        }
                        sp = spaces_by_id[human_node.space_id]
                        active_sim = self.db.list_sim_users(
                            project.id, active_only=True
                        )
                        space_members = [
                            u for u in active_sim if sp.space_id in u.active_spaces
                        ]
                        desired_reactors = (
                            min(5, max(2, len(space_members)))
                            if author.account_role == "human_author"
                            else min(3, max(1, len(space_members)))
                        )
                        reactors = self._sample_participants(
                            space_members,
                            desired_reactors,
                            newcomer_share=0.0,
                            current_chapter_num=max(1, project.last_chapter_num),
                        )

                        # Lazily warm short-TTL story cache when canon context is needed
                        full_cache: StoryCacheHandle | None = None
                        chapter_num = project.last_chapter_num
                        latest_chapter = (
                            self.db.get_chapter(project.id, chapter_num)
                            if chapter_num >= 1
                            else None
                        )
                        if chapter_num >= 1 and any(
                            u.reading_state is not None
                            and u.reading_state.status == "caught_up"
                            for u in reactors
                        ):
                            chapters_up_to_n = self.db.list_chapters(
                                project.id, up_to_chapter_num=chapter_num
                            )
                            if chapters_up_to_n:
                                full_cache = await session.warm_full_story(
                                    chapters_up_to_n,
                                    work_type=project.work_type,
                                    fandom_context=project.fandom_context,
                                    ttl_minutes_override=min(
                                        10, self.router.config.story_cache_ttl_minutes
                                    ),
                                )

                        zeitgeist_rec = self.db.get_zeitgeist(project.id)
                        zeitgeist = (
                            zeitgeist_rec.state if zeitgeist_rec else ZeitgeistState()
                        )
                        eras = self.db.list_eras(project.id)
                        all_users = self.db.list_users(project.id)
                        handle_by_id = {u.id: u.handle for u in all_users}
                        author_roles_by_id: dict[str, AccountRole] = {
                            u.id: u.account_role for u in all_users
                        }
                        all_relationships = self.db.list_project_relationships(
                            project.id
                        )
                        rels_by_user: dict[str, list[UserRelationship]] = defaultdict(
                            list
                        )
                        for rel in all_relationships:
                            rels_by_user[rel.user_a_id].append(rel)

                        true_days_since_last = (
                            max(0, tick.sim_day - project.last_chapter_sim_day)
                            if project.last_chapter_num > 0
                            else 0
                        )
                        parent_words = re.findall(
                            r"[a-z0-9]+", human_node.payload.body.lower()
                        )
                        base_openers: list[str] = (
                            [" ".join(parent_words[: min(3, len(parent_words))])]
                            if len(parent_words) >= 2
                            else []
                        )

                        def _build_reactive_prompt(
                            u: User,
                            *,
                            prior_nodes: Sequence[ContentNode] = (),
                            extra_openers: Sequence[str] = (),
                        ) -> BrokeredPrompt:
                            ntype = sample_node_type_for_wave(
                                u, cart, "reactive_wave", rng=self.rng
                            )
                            if ntype == "quote" and "quote" in cart.allowed_node_types:
                                t_node: ContentNode | None = None
                                q_node: ContentNode | None = human_node
                            elif "reply" in cart.allowed_node_types:
                                ntype = "reply"
                                t_node = human_node
                                q_node = None
                            else:
                                t_node = None
                                q_node = None

                            access = resolve_story_access(
                                u,
                                current_chapter_num=max(1, chapter_num),
                                wave_stage="reactive_wave",
                                full_story_cache=full_cache,
                                checkpoint_cache=None,
                                checkpoint_k=None,
                                latest_chapter=latest_chapter,
                                project=project,
                                force_detached=(chapter_num < 1),
                                rng=self.rng,
                            )
                            reg = compute_momentary_register(
                                u,
                                cart,
                                is_reply=(ntype in ("reply", "quote")),
                                node_type=ntype,
                                rng=self.rng,
                            )
                            combined_openers = list(
                                dict.fromkeys([*base_openers, *extra_openers])
                            )
                            return build_agent_prompt(
                                db=self.db,
                                project=project,
                                user=u,
                                cartridge=cart,
                                space=sp,
                                node_type=ntype,
                                wave_stage="reactive_wave",
                                current_chapter_num=max(1, chapter_num),
                                current_sim_day=tick.sim_day,
                                current_tick_id=tick.id,
                                zeitgeist=zeitgeist,
                                story_access=access,
                                register=reg,
                                days_since_last_chapter=true_days_since_last,
                                wave_1a_snippets=prior_nodes,
                                overused_openers=combined_openers,
                                target_node=t_node,
                                quoted_node=q_node,
                                relationships=rels_by_user.get(u.id, ()),
                                handle_by_id=handle_by_id,
                                author_roles_by_id=author_roles_by_id,
                                eras=eras,
                            )

                        human_min = (
                            _parse_minute_for_day(
                                human_node.sim_timestamp, tick.sim_day
                            )
                            or 9 * 60
                        )
                        r_timestamps = [
                            _format_sim_timestamp(
                                tick.sim_day, min(1439, human_min + 2 + idx * 2)
                            )
                            for idx in range(max(1, len(reactors)))
                        ]
                        reactive_nodes: list[ContentNode] = []
                        if reactors:
                            # Stagger responder 0 first so responders 1..N avoid parroting the same opener
                            first_prompt = _build_reactive_prompt(reactors[0])
                            first_nodes = await generate_wave_nodes(
                                self.router,
                                [first_prompt],
                                tick_id=tick.id,
                                stage="reactive_wave",
                                sim_day=tick.sim_day,
                                timestamps=[r_timestamps[0]],
                                current_chapter_num=max(1, chapter_num),
                                tracker=tracker,
                                allow_detached_overflow=True,
                            )
                            reactive_nodes.extend(first_nodes)
                            if len(reactors) > 1:
                                extra_op = extract_overused_openers(
                                    [human_node, *first_nodes]
                                )
                                for fn in first_nodes:
                                    fw = re.findall(r"[a-z0-9]+", fn.payload.body.lower())
                                    if len(fw) >= 2:
                                        extra_op.append(" ".join(fw[: min(3, len(fw))]))
                                rest_prompts = [
                                    _build_reactive_prompt(
                                        u,
                                        prior_nodes=first_nodes,
                                        extra_openers=extra_op,
                                    )
                                    for u in reactors[1:]
                                ]
                                rest_nodes = await generate_wave_nodes(
                                    self.router,
                                    rest_prompts,
                                    tick_id=tick.id,
                                    stage="reactive_wave",
                                    sim_day=tick.sim_day,
                                    timestamps=r_timestamps[1:],
                                    current_chapter_num=max(1, chapter_num),
                                    tracker=tracker,
                                    allow_detached_overflow=True,
                                )
                                reactive_nodes.extend(rest_nodes)

                        existing_nodes_by_id = {
                            n.id: n for n in self.db.list_content_nodes(project.id)
                        }
                        rep_map = {u.id: u.reputation_score for u in active_sim}
                        friction_map = {
                            u.id: (u.temperament.friction if u.temperament else 0.5)
                            for u in active_sim
                        }
                        reactive_metrics = compute_pass2_metrics(
                            reactive_nodes,
                            dynamics=project.dynamics,
                            author_reputations=rep_map,
                            author_frictions=friction_map,
                            cartridges=cartridges,
                            relationships=all_relationships,
                            rng=self.rng,
                        )
                        target_updates = compute_target_count_updates(
                            reactive_nodes, existing_nodes_by_id, cartridges
                        )
                        merged_metrics = {**target_updates, **reactive_metrics}
                        self.db.commit_stage_nodes(
                            tick.id,
                            "reactive_wave",
                            reactive_nodes,
                            metric_updates=merged_metrics or None,
                        )

                await session.evict_all()

                # 3. Aftermath Throttling vs Immediate Consolidation
                if _should_run("aftermath"):
                    prior_pending = [
                        t
                        for t in self.db.list_pending_aftermath_ticks(project.id)
                        if t.tick_type == "human_intervention" and t.id != tick.id
                    ]
                    should_consolidate = force_aftermath or (
                        len(prior_pending) + 1 >= coalesce_n
                    )
                    if should_consolidate:
                        current_stage = "aftermath"
                        return await self._commit_aftermath_stage(
                            tick,
                            project=project,
                            current_chapter_num=max(1, project.last_chapter_num),
                            cartridges=cartridges,
                            tracker=tracker,
                            advance_clock=False,
                        )
                    else:
                        refreshed_tick = self.db.get_tick(tick.id)
                        assert refreshed_tick is not None
                        telemetry = tracker.to_tick_metadata_fields()
                        merged_meta = refreshed_tick.metadata.model_copy(
                            update={
                                "token_usage": telemetry["token_usage"],
                                "cache_stats": {
                                    **refreshed_tick.metadata.cache_stats,
                                    **telemetry["cache_stats"],
                                },
                                "warnings": list(
                                    dict.fromkeys(
                                        [
                                            *refreshed_tick.metadata.warnings,
                                            *telemetry["warnings"],
                                        ]
                                    )
                                ),
                                "errors": [
                                    *refreshed_tick.metadata.errors,
                                    *telemetry["errors"],
                                ],
                                "aftermath_pending": True,
                            }
                        )
                        with self.db.transaction() as conn:
                            conn.execute(
                                """
                                UPDATE simulation_ticks
                                SET status = 'completed', metadata_json = ?
                                WHERE id = ?
                                """,
                                (merged_meta.model_dump_json(), tick.id),
                            )

        except Exception as exc:
            self.db.fail_tick(tick.id, f"[{current_stage}] {exc}")
            raise TickExecutionError(tick.id, current_stage, exc) from exc

        completed = self.db.get_tick(tick.id)
        assert completed is not None
        return completed

    async def consolidate_pending_aftermath(
        self, project_id: str
    ) -> SimulationTick | None:
        """Execute 'aftermath' directly on the latest pending human_intervention tick."""
        project = self.db.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")

        pending = [
            t
            for t in self.db.list_pending_aftermath_ticks(project_id)
            if t.tick_type == "human_intervention"
        ]
        if not pending:
            return None

        target_tick = pending[-1]
        tracker = self.router.create_usage_tracker()
        cartridges = {c.platform_id: c for c in self.registry.list_all()}
        return await self._commit_aftermath_stage(
            target_tick,
            project=project,
            current_chapter_num=max(1, project.last_chapter_num),
            cartridges=cartridges,
            tracker=tracker,
            advance_clock=False,
        )
