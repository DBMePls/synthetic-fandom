from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from backend.core.models import (
    AccountRole,
    ChapterMetrics,
    ContentNode,
    ContentNodeMetrics,
    KnownFigure,
    ProjectDynamics,
    ReadingState,
    ScalePreset,
    Space,
    StorySignals,
    User,
    UserRelationship,
)
from backend.platforms.base import PlatformCartridge

_SCALE_DISCOVERY_PRIOR: dict[ScalePreset, float] = {
    "obscure": 0.015,
    "niche": 0.030,
    "mid": 0.045,
    "breakout": 0.060,
}


def _clamp(value: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, value))


@dataclass
class DynamicsUpdateResult:
    dynamics: ProjectDynamics
    catalysts: list[str]
    chapter_metrics: ChapterMetrics


@dataclass
class ParticipationBudget:
    total_participants: int
    wave_1_count: int
    wave_1a_count: int
    wave_1b_count: int
    wave_2a_count: int
    wave_2b_count: int
    wave_3_count: int
    newcomer_share: float
    spawn_count: int


@dataclass
class CastRotationResult:
    rotated_dormant_ids: list[str]
    reawakened_ids: list[str]
    target_soft_cap: int


@dataclass
class ReadingLifecycleResult:
    updated_states: dict[str, ReadingState]
    checkpoint_k: int | None


# ---------------------------------------------------------------------------
# Soft Momentum, Catalysts & Silent-Majority Chapter Metrics
# ---------------------------------------------------------------------------


def update_project_dynamics(
    dynamics: ProjectDynamics,
    signals: StorySignals,
    *,
    scale_preset: ScalePreset,
    chapter_num: int,
    days_since_last_chapter: int,
    unaccounted_gap_days: int | None = None,
    rng: random.Random | None = None,
) -> DynamicsUpdateResult:
    """Update soft momentum dynamics, roll optional Catalysts, and compute ChapterMetrics."""
    gen = rng if rng is not None else random
    discovery_prior = _SCALE_DISCOVERY_PRIOR[scale_preset]

    # Hiatus decay on visibility ONLY for gap days not already decayed by time_skip ticks
    vis = dynamics.visibility
    decay_gap = (
        days_since_last_chapter
        if unaccounted_gap_days is None
        else max(0, unaccounted_gap_days)
    )
    if decay_gap > 7:
        vis *= math.exp(-0.012 * (decay_gap - 7))
    elif chapter_num >= 2 and days_since_last_chapter >= 14:
        # Returning after a time_skip hiatus triggers a gentle comeback rebound
        vis = _clamp(vis + gen.uniform(0.03, 0.06), 0.02, 0.98)

    # Soft momentum growth (no artificial ceiling)
    momentum_delta = (
        discovery_prior * (0.5 + dynamics.stickiness)
        + 0.03 * signals.volatility_potential
        + 0.02 * signals.drift_score
        + gen.gauss(0.0, 0.015)
    )
    vis = _clamp(vis + momentum_delta, 0.02, 0.98)

    # Stochastic Catalyst rolls
    catalysts: list[str] = []
    discovery_chance = 0.04 + 0.08 * signals.volatility_potential + 0.05 * signals.drift_score
    if gen.random() < discovery_chance:
        catalysts.append("discovery_spike")
        vis = _clamp(vis + gen.uniform(0.10, 0.18), 0.02, 0.98)

    if signals.volatility_potential >= 0.65 or signals.drift_score >= 0.55:
        if gen.random() < 0.12 + 0.15 * signals.volatility_potential:
            catalysts.append("viral_controversy")
            vis = _clamp(vis + gen.uniform(0.04, 0.09), 0.02, 0.98)

    if chapter_num >= 3 and days_since_last_chapter >= 14:
        if gen.random() < 0.18:
            catalysts.append("nostalgia_revival")
            vis = _clamp(vis + gen.uniform(0.03, 0.07), 0.02, 0.98)

    # Stickiness: smooth continuity strengthens retention; sharp whiplash tests it
    smoothness = 1.0 - signals.drift_score
    stickiness_target = _clamp(0.35 + 0.50 * smoothness, 0.10, 0.95)
    inertia = dynamics.mood_inertia
    new_stickiness = _clamp(
        inertia * dynamics.stickiness
        + (1.0 - inertia) * stickiness_target
        + gen.gauss(0.0, 0.02),
        0.05,
        0.98,
    )

    # Volatility: inertia-damped blend of prior volatility, chapter volatility & drift
    vol_target = 0.65 * signals.volatility_potential + 0.35 * signals.drift_score
    new_volatility = _clamp(
        inertia * dynamics.volatility
        + (1.0 - inertia) * vol_target
        + (0.12 if "viral_controversy" in catalysts else 0.0),
        0.05,
        0.98,
    )

    # Mood inertia grows gently with community age, dips slightly on sharp drift
    new_inertia = _clamp(
        dynamics.mood_inertia + 0.02 - 0.06 * signals.drift_score,
        0.20,
        0.85,
    )

    # Smooth active_reader_est
    target_readers = int(round(18 + (vis**2.2) * 18000 * (0.6 + new_stickiness)))
    blended_readers = int(
        round(0.45 * max(1, dynamics.active_reader_est) + 0.55 * target_readers)
    )
    active_reader_est = max(5, int(round(blended_readers * gen.uniform(0.90, 1.12))))

    updated_dynamics = ProjectDynamics(
        visibility=round(vis, 4),
        stickiness=round(new_stickiness, 4),
        volatility=round(new_volatility, 4),
        mood_inertia=round(new_inertia, 4),
        active_reader_est=active_reader_est,
    )

    # Silent-majority ChapterMetrics (decoupled from vocal comment sentiment)
    views = max(1, int(round(active_reader_est * gen.uniform(1.05, 1.65))))
    like_rate = _clamp(0.08 + 0.22 * new_stickiness * (0.7 + 0.3 * smoothness), 0.03, 0.45)
    likes = max(0, int(round(views * like_rate * gen.uniform(0.85, 1.15))))
    bookmark_rate = _clamp(0.02 + 0.08 * new_stickiness, 0.005, 0.18)
    bookmarks = max(0, int(round(views * bookmark_rate * gen.uniform(0.80, 1.20))))
    drop_rate = _clamp(0.01 + 0.10 * signals.drift_score + 0.05 * (1.0 - new_stickiness), 0.005, 0.35)
    drop_offs = max(0, int(round(views * drop_rate * gen.uniform(0.80, 1.25))))

    return DynamicsUpdateResult(
        dynamics=updated_dynamics,
        catalysts=catalysts,
        chapter_metrics=ChapterMetrics(
            views=views,
            likes=likes,
            bookmarks=bookmarks,
            drop_offs=drop_offs,
        ),
    )


# ---------------------------------------------------------------------------
# Visibility-Scaled Participation Budget & Cast Cap Management
# ---------------------------------------------------------------------------


def compute_participation_budget(
    dynamics: ProjectDynamics,
    *,
    active_sim_count: int,
    catalysts: Sequence[str] = (),
    chapter_num: int = 1,
    rng: random.Random | None = None,
) -> ParticipationBudget:
    """Scale per-tick Wave 1-3 participation and spawn counts from visibility & volatility."""
    gen = rng if rng is not None else random
    vis = dynamics.visibility
    vol = dynamics.volatility

    # Keep obscure tight-knit (~8-14) with recurring regulars, niche lively (~28-36)
    if vis < 0.15:
        base_total = 7.5 + (vis**0.9) * 35.0 + vol * 4.0
    else:
        base_total = 26.0 + ((vis - 0.15) ** 0.85) * 38.0 + vol * 6.0
    if "discovery_spike" in catalysts or "viral_controversy" in catalysts:
        base_total *= 1.25
    total = max(2, int(round(base_total * gen.uniform(0.92, 1.08))))
    if vis < 0.15 and not catalysts:
        total = max(8, min(14, total))
    if active_sim_count > 0:
        # Allow headroom so tight-knit casts can sustain multi-turn replies across waves
        total = min(total, max(12, active_sim_count + 12))

    # Rebalance to ~20% Wave 1 roots, ~65% Wave 2a+2b replies/quotes, ~15% Wave 3
    if vis < 0.15:
        wave_1_count = min(2, max(1, round(total * 0.20)))
    else:
        wave_1_count = max(1, round(total * 0.20))

    if wave_1_count <= 2:
        # ARCHITECTURE.md: skip wave_1a cleanly as a no-op when Wave 1 count <= 2
        wave_1a_count = 0
        wave_1b_count = wave_1_count
    else:
        wave_1a_count = max(1, round(wave_1_count * 0.30))
        wave_1b_count = wave_1_count - wave_1a_count

    remainder = max(0, total - wave_1_count)
    if remainder == 0:
        wave_2a_count, wave_2b_count, wave_3_count = 0, 0, 0
    elif remainder == 1:
        wave_2a_count, wave_2b_count, wave_3_count = 1, 0, 0
    elif remainder == 2:
        wave_2a_count, wave_2b_count, wave_3_count = 1, 0, 1
    else:
        wave_2a_count = max(1, round(total * 0.35))
        wave_2b_count = max(1, round(total * 0.30))
        if wave_2a_count + wave_2b_count > remainder - 1:
            overflow = (wave_2a_count + wave_2b_count) - (remainder - 1)
            trim_2b = min(wave_2b_count, overflow)
            wave_2b_count -= trim_2b
            overflow -= trim_2b
            if overflow > 0:
                wave_2a_count = max(1, wave_2a_count - overflow)
        wave_3_count = max(1, remainder - wave_2a_count - wave_2b_count)

    newcomer_share = round(_clamp(0.10 + 0.35 * vis, 0.10, 0.40), 3)

    target_soft_cap = int(35 + 50 * vis + max(0.0, (vis - 0.45) * 90.0))
    if chapter_num == 1 or active_sim_count == 0:
        if vis < 0.15:
            spawn_count = max(6, min(10, int(round(5 + vis * 40))))
        elif vis < 0.40:
            spawn_count = max(22, min(28, int(round(18 + vis * 22))))
        elif vis < 0.65:
            spawn_count = max(28, min(36, int(round(20 + vis * 24))))
        else:
            spawn_count = max(38, min(48, int(round(24 + vis * 30))))
    else:
        headroom = max(0, target_soft_cap - active_sim_count)
        organic_influx = int(
            round(3 + vis * 11 + (4 if "discovery_spike" in catalysts else 0))
        )
        spawn_count = min(max(1, organic_influx), max(2, headroom + 4))
        if vis < 0.12 and active_sim_count >= 10 and not catalysts:
            spawn_count = min(spawn_count, 2)

    return ParticipationBudget(
        total_participants=total,
        wave_1_count=wave_1_count,
        wave_1a_count=wave_1a_count,
        wave_1b_count=wave_1b_count,
        wave_2a_count=wave_2a_count,
        wave_2b_count=wave_2b_count,
        wave_3_count=wave_3_count,
        newcomer_share=newcomer_share,
        spawn_count=spawn_count,
    )


def manage_active_cast(
    users: Sequence[User],
    *,
    dynamics: ProjectDynamics,
    catalysts: Sequence[str] = (),
    days_since_last_chapter: int = 0,
    min_cap: int = 35,
    max_cap: int = 115,
    protected_user_ids: Collection[str] = (),
    rng: random.Random | None = None,
) -> CastRotationResult:
    """Manage Active Cast Soft Budget (35-115) with dormancy rotation & re-awakening (sim-only)."""
    gen = rng if rng is not None else random
    sim_users = [u for u in users if u.account_role == "sim"]
    active_sim = [u for u in sim_users if not u.is_dormant]
    dormant_sim = [u for u in sim_users if u.is_dormant]

    raw_cap = int(
        min_cap + 50 * dynamics.visibility + max(0.0, (dynamics.visibility - 0.45) * 90.0)
    )
    target_soft_cap = max(min_cap, min(max_cap, raw_cap))

    reawaken_prob = min(
        0.30,
        0.04
        + (0.08 if dynamics.volatility >= 0.60 else 0.0)
        + (0.08 if catalysts else 0.0)
        + (0.07 if days_since_last_chapter >= 14 else 0.0),
    )
    reawakened_ids: list[str] = [
        u.id for u in dormant_sim if gen.random() < reawaken_prob
    ]

    projected_active = len(active_sim) + len(reawakened_ids)
    excess = projected_active - target_soft_cap
    rotated_dormant_ids: list[str] = []
    if excess > 0:
        protected = set(protected_user_ids)
        rotatable = [u for u in active_sim if u.id not in protected]

        def _retention_score(u: User) -> float:
            dropped_penalty = (
                -0.35
                if u.reading_state is not None
                and u.reading_state.status == "dropped_lurking"
                else 0.0
            )
            return (
                u.activity_drive
                + 0.02 * u.reputation_score
                + dropped_penalty
                + gen.uniform(-0.08, 0.08)
            )

        rotatable.sort(key=_retention_score)
        rotated_dormant_ids = [u.id for u in rotatable[:excess]]

    return CastRotationResult(
        rotated_dormant_ids=rotated_dormant_ids,
        reawakened_ids=reawakened_ids,
        target_soft_cap=target_soft_cap,
    )


# ---------------------------------------------------------------------------
# Bidirectional Reading State Lifecycle & Single Checkpoint K
# ---------------------------------------------------------------------------


def evolve_reading_states(
    active_sim_users: Sequence[User],
    *,
    current_chapter_num: int,
    dynamics: ProjectDynamics,
    drift_score: float,
    days_since_last_chapter: int,
    catalysts: Sequence[str] = (),
    rng: random.Random | None = None,
) -> ReadingLifecycleResult:
    """Run bidirectional stochastic reading_state transitions and checkpoint-K advancement."""
    gen = rng if rng is not None else random
    updated: dict[str, ReadingState] = {}

    for u in active_sim_users:
        if u.account_role != "sim" or u.is_dormant or u.reading_state is None:
            continue
        old = u.reading_state
        status = old.status
        last_read = old.last_chapter_read
        attention = old.attention

        if status == "caught_up":
            drop_prob = _clamp(
                0.02
                + 0.14 * drift_score
                + (0.08 if days_since_last_chapter >= 14 else 0.0)
                + 0.06 * (1.0 - dynamics.stickiness),
                0.0,
                0.45,
            )
            behind_prob = (
                _clamp(
                    0.05
                    + 0.18 * (1.0 - dynamics.stickiness)
                    + 0.12 * (1.0 - u.activity_drive)
                    + (0.10 if days_since_last_chapter >= 14 else 0.0),
                    0.0,
                    0.50,
                )
                if current_chapter_num > 1
                else 0.0
            )
            roll = gen.random()
            if roll < drop_prob:
                status = "dropped_lurking"
                last_read = max(1, min(current_chapter_num, last_read))
            elif roll < drop_prob + behind_prob:
                status = "behind"
                last_read = min(last_read, current_chapter_num - 1)
            else:
                status = "caught_up"
                last_read = current_chapter_num

        elif status == "behind":
            gap = max(1, current_chapter_num - last_read)
            binge_prob = min(
                0.65,
                (0.12 + 0.30 * dynamics.stickiness + 0.20 * u.activity_drive)
                / (gap**0.5),
            )
            drop_prob = (0.03 + 0.10 * drift_score) if last_read >= 1 else 0.0
            roll = gen.random()
            if roll < binge_prob:
                status = "caught_up"
                last_read = current_chapter_num
            elif roll < binge_prob + drop_prob:
                status = "dropped_lurking"
                last_read = max(1, min(current_chapter_num, last_read))

        elif status == "dropped_lurking":
            if dynamics.volatility >= 0.55 or catalysts:
                comeback_prob = min(
                    0.35,
                    0.08
                    + 0.10 * dynamics.volatility
                    + (0.08 if catalysts else 0.0),
                )
                if gen.random() < comeback_prob:
                    if current_chapter_num == 1 or gen.random() < 0.50:
                        status = "caught_up"
                        last_read = current_chapter_num
                    else:
                        status = "behind"
                        last_read = min(last_read, current_chapter_num - 1)

        elif status == "osmosis_only":
            onboard_prob = min(
                0.25,
                0.04 + 0.10 * dynamics.visibility + (0.06 if catalysts else 0.0),
            )
            if gen.random() < onboard_prob:
                if current_chapter_num == 1:
                    status = "caught_up"
                    last_read = 1
                else:
                    status = "behind"
                    last_read = 0

        # Deterministic caught_up sync to N
        if status == "caught_up":
            last_read = current_chapter_num

        updated[u.id] = ReadingState(
            status=status, last_chapter_read=last_read, attention=attention
        )

    # Single shared checkpoint K strictly when N > 1 (forward-only advancement)
    checkpoint_k: int | None = None
    if current_chapter_num > 1:
        behind_ids = [uid for uid, rs in updated.items() if rs.status == "behind"]
        if behind_ids:
            anchors = sorted(max(1, updated[uid].last_chapter_read) for uid in behind_ids)
            median_anchor = anchors[len(anchors) // 2]
            checkpoint_k = max(1, min(current_chapter_num - 1, median_anchor))
            for uid in behind_ids:
                rs = updated[uid]
                if rs.last_chapter_read <= checkpoint_k:
                    if rs.last_chapter_read == 0 or gen.random() < 0.60:
                        updated[uid] = ReadingState(
                            status="behind",
                            last_chapter_read=checkpoint_k,
                            attention=rs.attention,
                        )

    for rs in updated.values():
        rs.validate_against_chapter(current_chapter_num)

    return ReadingLifecycleResult(updated_states=updated, checkpoint_k=checkpoint_k)


def initialize_newcomer_reading_state(
    *,
    current_chapter_num: int,
    checkpoint_k: int | None,
    visibility: float = 0.25,
    rng: random.Random | None = None,
) -> ReadingState:
    """Deterministically initialize reading_state with visibility-scaled osmosis_only ratios."""
    gen = rng if rng is not None else random
    attention = round(gen.uniform(0.15, 0.95), 3)
    vis = _clamp(visibility)

    if vis < 0.35:
        osmosis_prob = _clamp((vis / 0.35) * 0.03, 0.0, 0.03)
    elif vis < 0.65:
        osmosis_prob = 0.08 + ((vis - 0.35) / 0.30) * 0.04
    else:
        osmosis_prob = 0.18 + min(1.0, (vis - 0.65) / 0.35) * 0.07

    roll = gen.random()
    if roll < osmosis_prob:
        return ReadingState(status="osmosis_only", last_chapter_read=0, attention=attention)

    if current_chapter_num <= 1:
        return ReadingState(status="caught_up", last_chapter_read=1, attention=attention)

    # Remaining non-osmosis readers split ~70% caught_up / ~30% behind
    reader_roll = (roll - osmosis_prob) / max(1e-6, 1.0 - osmosis_prob)
    if reader_roll < 0.70:
        return ReadingState(
            status="caught_up", last_chapter_read=current_chapter_num, attention=attention
        )
    target_k = (
        checkpoint_k
        if checkpoint_k is not None and 1 <= checkpoint_k < current_chapter_num
        else gen.randint(1, current_chapter_num - 1)
    )
    return ReadingState(status="behind", last_chapter_read=target_k, attention=attention)


# ---------------------------------------------------------------------------
# Two-Pass Engagement Metrics, Thread Friction & Post-Wave-3 Reputation
# ---------------------------------------------------------------------------


def compute_thread_friction(
    thread_nodes: Sequence[ContentNode],
    author_frictions: Mapping[str, float],
    *,
    relationships: Sequence[UserRelationship] = (),
    project_volatility: float = 0.0,
) -> float:
    """Compute deterministic thread friction in [0.0, 1.0] from agent friction, rivalry & intensity."""
    if not thread_nodes:
        return 0.0
    frictions = [author_frictions.get(n.author_id, 0.5) for n in thread_nodes]
    mean_friction = sum(frictions) / len(frictions)
    sorted_f = sorted(frictions, reverse=True)
    peak2_friction = sum(sorted_f[:2]) / min(2, len(sorted_f))

    # Negative directed relationship affinity between distinct thread participants
    participants = {n.author_id for n in thread_nodes}
    neg_affinities = [
        abs(rel.affinity)
        for rel in relationships
        if rel.affinity < 0.0
        and rel.user_a_id in participants
        and rel.user_b_id in participants
        and rel.user_a_id != rel.user_b_id
    ]
    rivalry_score = (
        min(1.0, sum(neg_affinities) / max(1, len(neg_affinities)))
        if neg_affinities
        else 0.0
    )

    reply_count = max(0, len(thread_nodes) - 1)
    quote_count = sum(1 for n in thread_nodes if n.payload.quoted_node_id is not None)
    root_likes = max(1, thread_nodes[0].metrics.likes)
    ratio_intensity = min(1.0, (reply_count + quote_count) / max(4.0, root_likes * 0.5))
    volume_intensity = min(1.0, (reply_count + quote_count) / 8.0)
    intensity = max(volume_intensity, ratio_intensity * 0.85)
    vol_boost = 0.16 * max(0.0, project_volatility - 0.35) / 0.65

    return round(
        _clamp(
            0.20 * mean_friction
            + 0.25 * peak2_friction
            + 0.25 * rivalry_score
            + 0.30 * intensity
            + vol_boost
        ),
        4,
    )


def compute_pass1_metrics(
    nodes: Sequence[ContentNode],
    *,
    dynamics: ProjectDynamics,
    author_reputations: Mapping[str, float],
    cartridges: Mapping[str, PlatformCartridge],
    rng: random.Random | None = None,
) -> dict[str, ContentNodeMetrics]:
    """Metric Pass 1: modest initial baseline views/likes/dislikes/reposts on Wave 1 nodes."""
    gen = rng if rng is not None else random
    results: dict[str, ContentNodeMetrics] = {}

    for node in nodes:
        cartridge = cartridges[node.platform_id]
        caps = cartridge.metric_capabilities
        mult = float(caps.get("engagement_multiplier", 1.0))
        rep = max(0.0, author_reputations.get(node.author_id, 0.0))
        rep_factor = 1.5 if node.payload.is_megathread else (1.0 + math.log1p(rep) * 0.25)

        base_views = max(
            5,
            int(
                round(
                    (12 + dynamics.visibility * 260)
                    * mult
                    * rep_factor
                    * gen.uniform(0.75, 1.30)
                )
            ),
        )
        if node.payload.is_megathread:
            likes = max(1, int(round(base_views * gen.uniform(0.10, 0.16))))
            dislikes = (
                min(int(likes * 0.08), max(0, int(round(likes * gen.uniform(0.01, 0.06)))))
                if caps.get("supports_dislikes")
                else None
            )
        else:
            likes = max(0, int(round(base_views * gen.uniform(0.04, 0.14))))
            dislikes = (
                max(0, int(round(likes * gen.uniform(0.02, 0.18))))
                if caps.get("supports_dislikes")
                else None
            )
        reposts = (
            max(0, int(round(likes * gen.uniform(0.05, 0.22))))
            if caps.get("supports_reposts")
            else None
        )
        quotes_count = 0 if caps.get("supports_quotes") else None

        results[node.id] = ContentNodeMetrics(
            likes=likes,
            dislikes=dislikes,
            reposts=reposts,
            quotes_count=quotes_count,
            views=base_views,
            replies_count=0,
        )
    return results


def compute_pass2_metrics(
    all_tick_nodes: Sequence[ContentNode],
    *,
    dynamics: ProjectDynamics,
    author_reputations: Mapping[str, float],
    author_frictions: Mapping[str, float],
    cartridges: Mapping[str, PlatformCartridge],
    external_quote_counts: Mapping[str, int] | None = None,
    relationships: Sequence[UserRelationship] = (),
    all_project_nodes: Sequence[ContentNode] | None = None,
    rng: random.Random | None = None,
) -> dict[str, ContentNodeMetrics]:
    """Metric Pass 2: recalculate metrics from actual Wave 2-3 reply/quote volume & friction."""
    gen = rng if rng is not None else random
    direct_children: dict[str, int] = defaultdict(int)
    subtree_descendants: dict[str, int] = defaultdict(int)
    quote_counts: dict[str, int] = defaultdict(int)
    thread_groups: dict[str, list[ContentNode]] = defaultdict(list)

    if external_quote_counts:
        for nid, cnt in external_quote_counts.items():
            quote_counts[nid] += max(0, cnt)

    # Deduplicate full graph by node.id when all_project_nodes is provided
    if all_project_nodes is not None:
        graph_by_id: dict[str, ContentNode] = {n.id: n for n in all_project_nodes}
        for n in all_tick_nodes:
            graph_by_id[n.id] = n
        graph_nodes: Sequence[ContentNode] = list(graph_by_id.values())
    else:
        graph_nodes = all_tick_nodes

    for node in graph_nodes:
        thread_groups[node.root_id].append(node)
        if node.parent_id is not None:
            direct_children[node.parent_id] += 1
        if node.id != node.root_id:
            subtree_descendants[node.root_id] += 1
        if node.payload.quoted_node_id is not None:
            quote_counts[node.payload.quoted_node_id] += 1

    thread_friction_by_root = {
        rid: compute_thread_friction(
            group,
            author_frictions,
            relationships=relationships,
            project_volatility=dynamics.volatility,
        )
        for rid, group in thread_groups.items()
    }
    neg_rel_pairs: set[tuple[str, str]] = set()
    for rel in relationships:
        if rel.affinity < -0.15 and rel.user_a_id != rel.user_b_id:
            neg_rel_pairs.add((rel.user_a_id, rel.user_b_id))
            neg_rel_pairs.add((rel.user_b_id, rel.user_a_id))
    graph_by_id_lookup = {n.id: n for n in graph_nodes}
    child_authors_by_parent: dict[str, set[str]] = defaultdict(set)
    for gn in graph_nodes:
        if gn.parent_id is not None:
            child_authors_by_parent[gn.parent_id].add(gn.author_id)

    results: dict[str, ContentNodeMetrics] = {}
    for node in all_tick_nodes:
        cartridge = cartridges[node.platform_id]
        caps = cartridge.metric_capabilities
        mult = float(caps.get("engagement_multiplier", 1.0))
        virality_exp = float(caps.get("virality_exponent", 1.15))

        if cartridge.replies_count_mode == "subtree" and node.id == node.root_id:
            replies_count = subtree_descendants[node.id]
        else:
            replies_count = direct_children[node.id]

        raw_quotes = quote_counts[node.id]
        quotes_count = raw_quotes if caps.get("supports_quotes") else None

        rep = max(0.0, author_reputations.get(node.author_id, 0.0))
        rep_factor = (
            max(1.6, 1.0 + math.log1p(rep) * 0.30)
            if node.payload.is_megathread
            else (1.0 + math.log1p(rep) * 0.30)
        )
        discourse_activity = 1.0 + replies_count * 1.4 + raw_quotes * 2.2
        heavy_tail = gen.lognormvariate(0.0, 0.35)
        friction = thread_friction_by_root.get(node.root_id, 0.3)

        views = max(
            node.metrics.views,
            int(
                round(
                    (18 + dynamics.visibility * 340)
                    * mult
                    * rep_factor
                    * (discourse_activity ** (0.55 * virality_exp))
                    * heavy_tail
                )
            ),
        )

        if node.payload.is_megathread:
            # Pinned chapter megathreads reflect community visibility upvotes rather than comment friction
            like_rate = _clamp(gen.uniform(0.12, 0.22), 0.10, 0.28)
            likes = max(node.metrics.likes, int(round(views * like_rate)))
            dislikes: int | None = None
            if caps.get("supports_dislikes"):
                raw_dislikes = int(round(views * gen.uniform(0.004, 0.02)))
                dislikes = min(max(0, int(likes * 0.15)), max(node.metrics.dislikes or 0, raw_dislikes))
        else:
            author_friction = author_frictions.get(node.author_id, 0.5)
            exchange_intensity = min(1.0, (replies_count + raw_quotes) / 4.0)
            has_hostile_rivalry = False
            if neg_rel_pairs:
                if node.parent_id in graph_by_id_lookup:
                    p_auth = graph_by_id_lookup[node.parent_id].author_id
                    if (node.author_id, p_auth) in neg_rel_pairs:
                        has_hostile_rivalry = True
                if not has_hostile_rivalry:
                    for ca in child_authors_by_parent.get(node.id, ()):
                        if (node.author_id, ca) in neg_rel_pairs:
                            has_hostile_rivalry = True
                            break

            if caps.get("supports_dislikes"):
                controversy = _clamp(
                    0.38 * friction
                    + 0.32 * author_friction
                    + 0.16 * dynamics.volatility
                    + 0.14 * exchange_intensity
                    + (0.20 if has_hostile_rivalry else 0.0)
                )
                can_backlash = controversy >= 0.52 and (
                    author_friction >= 0.65 or has_hostile_rivalry
                )
                excess = max(0.0, (controversy - 0.52) / 0.48)
                backlash_prob = (
                    _clamp(0.14 + 0.38 * excess, 0.0, 0.52)
                    if can_backlash
                    else 0.0
                )
                is_downvoted = can_backlash and gen.random() < backlash_prob
                if is_downvoted:
                    ratio_drag = max(0.45, 1.0 - 0.40 * excess)
                    like_rate = _clamp(0.065 * ratio_drag * gen.uniform(0.70, 1.25), 0.012, 0.18)
                    likes = max(node.metrics.likes, int(round(views * like_rate)))
                    max_neg = 22 if has_hostile_rivalry else 18
                    neg_margin = max(
                        2,
                        min(max_neg, int(round((2 + 14 * excess) * gen.uniform(0.7, 1.25)))),
                    )
                    dislikes = max(node.metrics.dislikes or 0, likes + neg_margin)
                else:
                    ratio_drag = 1.0 - 0.20 * controversy * exchange_intensity
                    like_rate = _clamp(0.085 * ratio_drag * gen.uniform(0.75, 1.35), 0.02, 0.25)
                    likes = max(1, node.metrics.likes, int(round(views * like_rate)))
                    dislike_ratio = gen.uniform(0.03, 0.20 + 0.16 * controversy)
                    dislikes = min(
                        max(0, likes - 1),
                        max(node.metrics.dislikes or 0, int(round(likes * dislike_ratio))),
                    )
            else:
                node_friction = _clamp(0.50 * friction + 0.50 * author_friction)
                ratio_drag = 1.0 - 0.50 * node_friction * exchange_intensity
                like_rate = _clamp(0.08 * ratio_drag * gen.uniform(0.70, 1.35), 0.008, 0.25)
                likes = max(node.metrics.likes, int(round(views * like_rate)))
                dislikes = None

        reposts: int | None = None
        if caps.get("supports_reposts"):
            repost_rate = _clamp(0.18 * (0.6 + 0.4 * dynamics.volatility), 0.05, 0.35)
            reposts = max(
                node.metrics.reposts or 0,
                int(round(likes * repost_rate * gen.uniform(0.7, 1.4))),
            )

        results[node.id] = ContentNodeMetrics(
            likes=likes,
            dislikes=dislikes,
            reposts=reposts,
            quotes_count=quotes_count,
            views=views,
            replies_count=replies_count,
        )

    # Propagate exact replies_count & target-gated quotes_count onto any prior-tick targets
    if all_project_nodes is not None:
        tick_ids = {n.id for n in all_tick_nodes}
        for node in graph_nodes:
            if node.id in tick_ids:
                continue
            cartridge = cartridges.get(node.platform_id)
            if cartridge is None:
                continue
            caps = cartridge.metric_capabilities
            if cartridge.replies_count_mode == "subtree" and node.id == node.root_id:
                expected_replies = subtree_descendants[node.id]
            else:
                expected_replies = direct_children[node.id]
            expected_quotes = (
                quote_counts[node.id] if caps.get("supports_quotes") else None
            )
            if (
                expected_replies != node.metrics.replies_count
                or expected_quotes != node.metrics.quotes_count
            ):
                results[node.id] = node.metrics.model_copy(
                    update={
                        "replies_count": expected_replies,
                        "quotes_count": expected_quotes,
                    }
                )
    return results


def compute_reputation_updates(
    sim_users: Sequence[User],
    tick_nodes: Sequence[ContentNode],
    finalized_metrics: Mapping[str, ContentNodeMetrics],
    *,
    decay_factor: float = 0.92,
) -> dict[str, float]:
    """Apply per-tick decay + Pass 2 engagement gain for sim users (excluding megathreads/mod_notice)."""
    gains: dict[str, float] = defaultdict(float)
    for node in tick_nodes:
        if node.payload.is_megathread or node.node_type == "mod_notice":
            continue
        m = finalized_metrics.get(node.id, node.metrics)
        engagement = (
            m.likes
            + 2.0 * (m.reposts or 0)
            + 1.5 * (m.quotes_count or 0)
            + 1.2 * m.replies_count
        )
        gains[node.author_id] += math.log1p(max(0.0, engagement)) * 0.5

    updated: dict[str, float] = {}
    for u in sim_users:
        if u.account_role != "sim":
            continue
        decayed = max(0.0, u.reputation_score * decay_factor)
        updated[u.id] = round(decayed + gains.get(u.id, 0.0), 4)
    return updated


# ---------------------------------------------------------------------------
# Phase 2: Known Figures, Space Moderation & Mod Trigger Evaluation
# ---------------------------------------------------------------------------


def select_known_figures(
    sim_users: Sequence[User],
    *,
    top_k: int = 5,
    min_reputation: float = 1.5,
) -> list[KnownFigure]:
    """Promote top non-dormant sim users by reputation_score as known_figures candidates."""
    eligible = [
        u
        for u in sim_users
        if u.account_role == "sim"
        and not u.is_dormant
        and u.reputation_score >= min_reputation
    ]
    eligible.sort(key=lambda u: (-u.reputation_score, u.handle))
    return [
        KnownFigure(user_id=u.id, handle=u.handle, note="")
        for u in eligible[: max(0, top_k)]
    ]


def assign_space_moderators(
    active_sim_users: Sequence[User],
    spaces: Sequence[Space],
    cartridges: Mapping[str, PlatformCartridge],
    *,
    mods_per_space: int = 2,
) -> dict[str, list[str]]:
    """Ensure every active moderation-capable space has 1-2 active non-dormant sim moderators.

    Returns a mapping of `user_id -> updated is_mod_spaces` for users whose assignments changed.
    """
    sim_active = [
        u for u in active_sim_users if u.account_role == "sim" and not u.is_dormant
    ]
    sim_by_id = {u.id: u for u in sim_active}
    desired_mod_spaces: dict[str, set[str]] = {
        u.id: set(u.is_mod_spaces) for u in sim_active
    }

    active_mod_space_ids = {
        s.space_id
        for s in spaces
        if s.is_active
        and s.platform_id in cartridges
        and cartridges[s.platform_id].supports_moderation
    }

    # Prune references to inactive or non-moderation spaces
    for uid in list(desired_mod_spaces):
        desired_mod_spaces[uid] &= active_mod_space_ids

    for space in spaces:
        if not space.is_active:
            continue
        cartridge = cartridges.get(space.platform_id)
        if cartridge is None or not cartridge.supports_moderation:
            continue

        current_mods = [
            uid
            for uid, sp_set in desired_mod_spaces.items()
            if space.space_id in sp_set
        ]
        if len(current_mods) >= mods_per_space:
            continue

        needed = mods_per_space - len(current_mods)
        current_mod_set = set(current_mods)

        # Prefer active sim users already in this space, else active on this platform
        space_members = [
            u
            for u in sim_active
            if u.id not in current_mod_set and space.space_id in u.active_spaces
        ]
        platform_members = [
            u
            for u in sim_active
            if u.id not in current_mod_set
            and space.space_id not in u.active_spaces
            and space.platform_id in u.active_platforms
        ]

        def _mod_suitability(u: User) -> tuple[float, str]:
            friction = u.temperament.friction if u.temperament is not None else 0.5
            score = u.reputation_score + 1.5 * u.activity_drive - 0.8 * friction
            return (-score, u.handle)

        space_members.sort(key=_mod_suitability)
        platform_members.sort(key=_mod_suitability)
        candidates = [*space_members, *platform_members]

        for chosen in candidates[:needed]:
            desired_mod_spaces[chosen.id].add(space.space_id)

    changes: dict[str, list[str]] = {}
    for uid, new_set in desired_mod_spaces.items():
        new_list = sorted(new_set)
        if new_list != sorted(sim_by_id[uid].is_mod_spaces):
            changes[uid] = new_list
    return changes


@dataclass
class ModTriggerCandidate:
    root_id: str
    platform_id: str
    space_id: str
    friction: float
    remove_node_id: str | None = None


def evaluate_moderation_candidates(
    tick_nodes: Sequence[ContentNode],
    *,
    cartridges: Mapping[str, PlatformCartridge],
    author_frictions: Mapping[str, float],
    relationships: Sequence[UserRelationship] = (),
    project_volatility: float = 0.0,
) -> list[ModTriggerCandidate]:
    """Identify active threads on moderation-capable platforms that exceed mod_trigger_threshold."""
    thread_groups: dict[str, list[ContentNode]] = defaultdict(list)
    for node in tick_nodes:
        thread_groups[node.root_id].append(node)

    candidates: list[ModTriggerCandidate] = []
    for root_id, group in thread_groups.items():
        root = next((n for n in group if n.id == root_id), None)
        if root is None or root.status != "active":
            continue
        cartridge = cartridges.get(root.platform_id)
        if (
            cartridge is None
            or not cartridge.supports_moderation
            or not cartridge.mod_trigger_threshold
        ):
            continue
        min_replies = int(cartridge.mod_trigger_threshold.get("min_replies", 3))
        min_friction = float(cartridge.mod_trigger_threshold.get("min_friction", 0.75))
        reply_count = sum(1 for n in group if n.id != root_id)
        if reply_count < min_replies:
            continue

        friction = compute_thread_friction(
            group,
            author_frictions,
            relationships=relationships,
            project_volatility=project_volatility,
        )
        if friction < min_friction:
            continue

        remove_node_id: str | None = None
        if friction >= 0.85:
            child_candidates = [
                n
                for n in group
                if n.id != root_id
                and n.status == "active"
                and n.node_type != "mod_notice"
                and not n.payload.is_megathread
            ]
            if child_candidates:
                child_candidates.sort(
                    key=lambda n: (
                        -author_frictions.get(n.author_id, 0.5),
                        n.id,
                    )
                )
                remove_node_id = child_candidates[0].id

        candidates.append(
            ModTriggerCandidate(
                root_id=root.id,
                platform_id=root.platform_id,
                space_id=root.space_id,
                friction=friction,
                remove_node_id=remove_node_id,
            )
        )

    candidates.sort(key=lambda c: (-c.friction, c.root_id))
    return candidates


# ---------------------------------------------------------------------------
# Phase 2 Milestone 2: Time-Skip Decay, Human Metrics & Target Count Updates
# ---------------------------------------------------------------------------


@dataclass
class TimeSkipBudget:
    total_nodes: int
    round_1_count: int
    round_2_count: int


def compute_time_skip_budget(
    dynamics: ProjectDynamics,
    *,
    delta_days: int,
    active_sim_count: int,
    catalysts: Sequence[str] = (),
    max_cached_calls: int = 40,
    rng: random.Random | None = None,
) -> TimeSkipBudget:
    """Scale time_skip node count smoothly with visibility, delta_days, and soft stochastic variance."""
    gen = rng if rng is not None else random
    days = max(1, delta_days)
    t = math.log1p(days)
    vis = _clamp(dynamics.visibility, 0.02, 0.98)
    base = 1.2 + 4.8 * t + vis * (2.0 + 2.6 * t)
    raw = base * gen.uniform(0.75, 1.30) + (2.0 if catalysts else 0.0)
    cache_safe_cap = min(28, max(6, max_cached_calls - 6))
    cast_cap = max(2, active_sim_count * 2) if active_sim_count > 0 else 2
    total = max(2, min(cache_safe_cap, cast_cap, int(round(raw))))

    if active_sim_count < 2:
        round_1_count = total
        round_2_count = 0
    else:
        round_1_count = max(1, int(round(total * 0.48)))
        round_2_count = max(0, total - round_1_count)
    return TimeSkipBudget(
        total_nodes=round_1_count + round_2_count,
        round_1_count=round_1_count,
        round_2_count=round_2_count,
    )


def compute_time_skip_latecomer_count(
    dynamics: ProjectDynamics,
    *,
    delta_days: int,
    active_sim_count: int,
    last_chapter_num: int,
    catalysts: Sequence[str] = (),
    rng: random.Random | None = None,
) -> int:
    """Return number of latecomer/binger accounts to spawn during a multi-day time skip."""
    if delta_days < 3 or last_chapter_num < 1 or active_sim_count < 4:
        return 0
    gen = rng if rng is not None else random
    vis = _clamp(dynamics.visibility, 0.02, 0.98)
    raw = (1.0 + 0.95 * math.log1p(delta_days / 3.0)) * (0.80 + 1.85 * vis)
    if "discovery_spike" in catalysts or "nostalgia_revival" in catalysts:
        raw += 1.0
    raw *= gen.uniform(0.85, 1.15)
    cap = min(10, max(2, active_sim_count // 3))
    return max(1, min(cap, int(round(raw))))


@dataclass
class TimeSkipDecayResult:
    dynamics: ProjectDynamics
    catalysts: list[str]
    reputation_updates: dict[str, float]
    reading_state_updates: dict[str, ReadingState]
    reawakened_ids: list[str]
    checkpoint_k: int | None


def compute_time_skip_decay(
    dynamics: ProjectDynamics,
    sim_users: Sequence[User],
    *,
    delta_days: int,
    current_chapter_num: int,
    days_since_last_chapter: int,
    rng: random.Random | None = None,
) -> TimeSkipDecayResult:
    """Compute hiatus decay, Catalysts, dormant re-awakening & reading_state drift for time_skip."""
    gen = rng if rng is not None else random
    days = max(1, delta_days)

    vis_floor = min(
        dynamics.visibility,
        _clamp(0.03 + 0.14 * (dynamics.stickiness**1.5), 0.03, 0.25),
    )
    vis_decay = math.exp(-0.018 * (days**0.85))
    vis = _clamp(
        vis_floor + (dynamics.visibility - vis_floor) * vis_decay, 0.02, 0.98
    )

    vol_floor = min(dynamics.volatility, 0.12)
    vol_decay = math.exp(-0.028 * (days**0.85))
    vol = _clamp(
        vol_floor + (dynamics.volatility - vol_floor) * vol_decay, 0.05, 0.98
    )
    stickiness = dynamics.stickiness
    if days_since_last_chapter >= 14:
        stickiness = _clamp(
            stickiness - 0.002 * min(30, days_since_last_chapter - 13), 0.08, 0.98
        )

    catalysts: list[str] = []
    if (days_since_last_chapter >= 14 or days >= 7) and gen.random() < 0.22:
        catalysts.append("nostalgia_revival")
        vis = _clamp(vis + gen.uniform(0.03, 0.07), 0.02, 0.98)
    if gen.random() < min(0.25, 0.04 + 0.01 * days):
        catalysts.append("discovery_spike")
        vis = _clamp(vis + gen.uniform(0.05, 0.12), 0.02, 0.98)
    if days_since_last_chapter >= 21 and gen.random() < 0.25:
        catalysts.append("hiatus_frustration")
        vol = _clamp(vol + gen.uniform(0.06, 0.14), 0.05, 0.98)

    target_readers = int(round(18 + (vis**2.2) * 18000 * (0.6 + stickiness)))
    blended = int(
        round(0.55 * max(1, dynamics.active_reader_est) + 0.45 * target_readers)
    )
    active_reader_est = max(5, blended)

    updated_dynamics = ProjectDynamics(
        visibility=round(vis, 4),
        stickiness=round(stickiness, 4),
        volatility=round(vol, 4),
        mood_inertia=dynamics.mood_inertia,
        active_reader_est=active_reader_est,
    )

    rep_decay = 0.97 ** max(1, days // 3)
    reputation_updates: dict[str, float] = {}
    reawakened_ids: list[str] = []
    reawaken_prob = min(
        0.30,
        0.03 + (0.09 if catalysts else 0.0) + (0.06 if days >= 7 else 0.0),
    )

    sim_only = [u for u in sim_users if u.account_role == "sim"]
    for u in sim_only:
        reputation_updates[u.id] = round(max(0.0, u.reputation_score * rep_decay), 4)
        if u.is_dormant and gen.random() < reawaken_prob:
            reawakened_ids.append(u.id)

    reawakened_set = set(reawakened_ids)
    reading_updates: dict[str, ReadingState] = {}
    checkpoint_k: int | None = None

    if current_chapter_num >= 1:
        active_pool = [
            u
            for u in sim_only
            if (not u.is_dormant or u.id in reawakened_set)
            and u.reading_state is not None
        ]
        for u in active_pool:
            old = u.reading_state
            assert old is not None
            status = old.status
            last_read = old.last_chapter_read
            attention = old.attention

            if status == "caught_up":
                churn_prob = _clamp(
                    0.015 * min(14, days) * (1.1 - stickiness), 0.0, 0.35
                )
                if gen.random() < churn_prob:
                    status = "dropped_lurking"
                    last_read = max(1, min(current_chapter_num, last_read))
                else:
                    last_read = current_chapter_num
            elif status == "behind":
                binge_prob = min(
                    0.70,
                    0.10
                    + (0.18 if days >= 7 else 0.05)
                    + (0.15 if catalysts else 0.0)
                    + 0.15 * u.activity_drive,
                )
                if gen.random() < binge_prob:
                    status = "caught_up"
                    last_read = current_chapter_num
            elif status == "osmosis_only":
                onboard_prob = min(
                    0.25,
                    0.03 + (0.08 if catalysts else 0.0) + (0.05 if days >= 7 else 0.0),
                )
                if gen.random() < onboard_prob:
                    if current_chapter_num == 1:
                        status = "caught_up"
                        last_read = 1
                    else:
                        status = "behind"
                        last_read = 0

            reading_updates[u.id] = ReadingState(
                status=status, last_chapter_read=last_read, attention=attention
            )

        if current_chapter_num > 1:
            behind_ids = [
                uid for uid, rs in reading_updates.items() if rs.status == "behind"
            ]
            if behind_ids:
                anchors = sorted(
                    max(1, reading_updates[uid].last_chapter_read) for uid in behind_ids
                )
                checkpoint_k = max(
                    1, min(current_chapter_num - 1, anchors[len(anchors) // 2])
                )
                for uid in behind_ids:
                    rs = reading_updates[uid]
                    if rs.last_chapter_read <= checkpoint_k and (
                        rs.last_chapter_read == 0 or gen.random() < 0.60
                    ):
                        reading_updates[uid] = ReadingState(
                            status="behind",
                            last_chapter_read=checkpoint_k,
                            attention=rs.attention,
                        )

        for rs in reading_updates.values():
            rs.validate_against_chapter(current_chapter_num)

    return TimeSkipDecayResult(
        dynamics=updated_dynamics,
        catalysts=catalysts,
        reputation_updates=reputation_updates,
        reading_state_updates=reading_updates,
        reawakened_ids=reawakened_ids,
        checkpoint_k=checkpoint_k,
    )


def compute_human_post_metrics(
    node: ContentNode,
    *,
    author_role: AccountRole,
    dynamics: ProjectDynamics,
    cartridge: PlatformCartridge,
    rng: random.Random | None = None,
) -> ContentNodeMetrics:
    """Compute baseline metrics for a human node; author clout applies ONLY to human_author."""
    gen = rng if rng is not None else random
    caps = cartridge.metric_capabilities
    mult = float(caps.get("engagement_multiplier", 1.0))
    # Strict isolation: human_burner receives ZERO author clout scaling
    clout_factor = 1.85 if author_role == "human_author" else 1.0

    views = max(
        node.metrics.views,
        max(
            6,
            int(
                round(
                    (14 + dynamics.visibility * 260)
                    * mult
                    * clout_factor
                    * gen.uniform(0.85, 1.25)
                )
            ),
        ),
    )
    like_rate = (
        gen.uniform(0.10, 0.20)
        if author_role == "human_author"
        else gen.uniform(0.04, 0.12)
    )
    likes = max(node.metrics.likes, int(round(views * like_rate)))
    dislikes: int | None = None
    if caps.get("supports_dislikes"):
        dislikes = max(
            node.metrics.dislikes or 0,
            int(round(likes * gen.uniform(0.02, 0.14))),
        )
    reposts: int | None = None
    if caps.get("supports_reposts"):
        reposts = max(
            node.metrics.reposts or 0,
            int(round(likes * gen.uniform(0.06, 0.22))),
        )
    quotes_count: int | None = (
        (node.metrics.quotes_count or 0) if caps.get("supports_quotes") else None
    )

    return ContentNodeMetrics(
        likes=likes,
        dislikes=dislikes,
        reposts=reposts,
        quotes_count=quotes_count,
        views=views,
        replies_count=node.metrics.replies_count,
    )


def compute_target_count_updates(
    new_nodes: Sequence[ContentNode],
    existing_nodes_by_id: Mapping[str, ContentNode],
    cartridges: Mapping[str, PlatformCartridge],
) -> dict[str, ContentNodeMetrics]:
    """Increment replies_count (per replies_count_mode) and target-gated quotes_count on targets."""
    reply_deltas: dict[str, int] = defaultdict(int)
    quote_deltas: dict[str, int] = defaultdict(int)

    for node in new_nodes:
        if node.parent_id is not None and node.parent_id in existing_nodes_by_id:
            parent = existing_nodes_by_id[node.parent_id]
            reply_deltas[parent.id] += 1
            parent_cart = cartridges.get(parent.platform_id)
            if (
                parent_cart is not None
                and parent_cart.replies_count_mode == "subtree"
                and node.root_id != parent.id
                and node.root_id in existing_nodes_by_id
            ):
                reply_deltas[node.root_id] += 1

        qid = node.payload.quoted_node_id
        if qid is not None and qid in existing_nodes_by_id:
            target = existing_nodes_by_id[qid]
            target_cart = cartridges.get(target.platform_id)
            if target_cart is not None and target_cart.metric_capabilities.get(
                "supports_quotes"
            ):
                quote_deltas[target.id] += 1

    touched = set(reply_deltas.keys()) | set(quote_deltas.keys())
    updates: dict[str, ContentNodeMetrics] = {}
    for tid in touched:
        target = existing_nodes_by_id[tid]
        m = target.metrics
        target_cart = cartridges.get(target.platform_id)
        supports_quotes = bool(
            target_cart and target_cart.metric_capabilities.get("supports_quotes")
        )
        new_quotes = (
            (m.quotes_count or 0) + quote_deltas.get(tid, 0)
            if supports_quotes
            else None
        )
        updates[tid] = m.model_copy(
            update={
                "replies_count": m.replies_count + reply_deltas.get(tid, 0),
                "quotes_count": new_quotes,
            }
        )
    return updates
