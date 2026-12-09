from __future__ import annotations

import random

from backend.core.db import Database
from backend.core.dynamics import (
    compute_participation_budget,
    compute_pass1_metrics,
    compute_pass2_metrics,
    compute_reputation_updates,
    evolve_reading_states,
    initialize_newcomer_reading_state,
    manage_active_cast,
    update_project_dynamics,
)
from backend.core.models import (
    ProjectDynamics,
    ReadingState,
    StorySignals,
    User,
    UserTemperament,
    default_dynamics_for_scale,
)
from backend.platforms.registry import get_cartridge
from tests.conftest import make_content_node, make_sim_user


def test_update_project_dynamics_and_chapter_metrics() -> None:
    rng = random.Random(7)
    dyn = default_dynamics_for_scale("obscure")
    sig = StorySignals(tone_maturity=0.6, volatility_potential=0.7, pacing_tempo=0.6, drift_score=0.2)

    res = update_project_dynamics(
        dyn, sig, scale_preset="obscure", chapter_num=1, days_since_last_chapter=0, rng=rng
    )
    assert 0.02 <= res.dynamics.visibility <= 0.98
    assert res.chapter_metrics.views >= 1
    assert res.chapter_metrics.likes >= 0

    # Long hiatus applies visibility decay
    res_hiatus = update_project_dynamics(
        ProjectDynamics(visibility=0.60, stickiness=0.5, volatility=0.2, mood_inertia=0.5, active_reader_est=2000),
        StorySignals(volatility_potential=0.1, drift_score=0.0),
        scale_preset="obscure",
        chapter_num=4,
        days_since_last_chapter=60,
        rng=random.Random(1),
    )
    assert res_hiatus.dynamics.visibility < 0.60


def test_participation_budget_sparse_obscure_skips_wave1a() -> None:
    obscure_dyn = default_dynamics_for_scale("obscure")
    budget_obs = compute_participation_budget(
        obscure_dyn, active_sim_count=6, chapter_num=1, rng=random.Random(3)
    )
    assert 8 <= budget_obs.total_participants <= 14
    assert budget_obs.wave_1_count <= 2
    assert budget_obs.wave_1a_count == 0
    assert budget_obs.wave_1b_count == budget_obs.wave_1_count
    assert 0.10 <= budget_obs.newcomer_share <= 0.18

    niche_dyn = default_dynamics_for_scale("niche")
    budget_niche = compute_participation_budget(
        niche_dyn, active_sim_count=22, chapter_num=1, rng=random.Random(3)
    )
    assert 26 <= budget_niche.total_participants <= 38
    assert (budget_niche.wave_2a_count + budget_niche.wave_2b_count) >= budget_niche.wave_1_count * 2

    breakout_dyn = default_dynamics_for_scale("breakout")
    budget_brk = compute_participation_budget(
        breakout_dyn, active_sim_count=50, chapter_num=3, rng=random.Random(3)
    )
    assert budget_brk.total_participants > budget_obs.total_participants * 3
    assert budget_brk.wave_1a_count >= 1
    assert budget_brk.newcomer_share >= 0.30


def test_visibility_scaled_osmosis_only_ratios() -> None:
    rng = random.Random(19)
    n_draws = 500
    low_vis_osm = sum(
        1
        for _ in range(n_draws)
        if initialize_newcomer_reading_state(
            current_chapter_num=3, checkpoint_k=1, visibility=0.10, rng=rng
        ).status
        == "osmosis_only"
    )
    mid_vis_osm = sum(
        1
        for _ in range(n_draws)
        if initialize_newcomer_reading_state(
            current_chapter_num=3, checkpoint_k=1, visibility=0.50, rng=rng
        ).status
        == "osmosis_only"
    )
    high_vis_osm = sum(
        1
        for _ in range(n_draws)
        if initialize_newcomer_reading_state(
            current_chapter_num=3, checkpoint_k=1, visibility=0.80, rng=rng
        ).status
        == "osmosis_only"
    )
    assert low_vis_osm / n_draws <= 0.05
    assert 0.05 <= mid_vis_osm / n_draws <= 0.16
    assert 0.15 <= high_vis_osm / n_draws <= 0.30


def test_manage_active_cast_sim_only_rotation_and_reawakening() -> None:
    users: list[User] = [
        User(id="sys", project_id="p1", handle="system", display_name="System", account_role="system"),
        User(id="auth", project_id="p1", handle="author", display_name="Author", account_role="human_author"),
    ]
    for i in range(50):
        users.append(make_sim_user("p1", f"active_{i}", user_id=f"a_{i}"))
    for i in range(10):
        u = make_sim_user("p1", f"dormant_{i}", user_id=f"d_{i}")
        users.append(u.model_copy(update={"is_dormant": True}))

    dyn = ProjectDynamics(visibility=0.10, stickiness=0.5, volatility=0.75, mood_inertia=0.5, active_reader_est=100)
    res = manage_active_cast(
        users,
        dynamics=dyn,
        catalysts=["discovery_spike"],
        days_since_last_chapter=20,
        rng=random.Random(11),
    )
    assert "sys" not in res.rotated_dormant_ids
    assert "auth" not in res.rotated_dormant_ids
    assert res.target_soft_cap == 40
    assert len(res.rotated_dormant_ids) >= 10
    assert len(res.reawakened_ids) >= 1


def test_bidirectional_reading_lifecycle_and_checkpoint_k() -> None:
    dyn = ProjectDynamics(visibility=0.5, stickiness=0.7, volatility=0.75, mood_inertia=0.5, active_reader_est=1000)

    # Chapter 1: checkpoint_k MUST be None, caught_up synced to 1
    ch1_users = [
        make_sim_user("p1", f"u_{i}", user_id=f"u_{i}", reading_state=ReadingState(status="caught_up", last_chapter_read=1))
        for i in range(10)
    ]
    res1 = evolve_reading_states(
        ch1_users, current_chapter_num=1, dynamics=dyn, drift_score=0.0, days_since_last_chapter=0, rng=random.Random(4)
    )
    assert res1.checkpoint_k is None
    for rs in res1.updated_states.values():
        rs.validate_against_chapter(1)

    # Chapter 5: behind users advance forward onto K (never backwards!)
    ch5_users = [
        make_sim_user("p1", "cu1", user_id="cu1", reading_state=ReadingState(status="caught_up", last_chapter_read=4)),
        make_sim_user("p1", "b0", user_id="b0", reading_state=ReadingState(status="behind", last_chapter_read=0)),
        make_sim_user("p1", "b1", user_id="b1", reading_state=ReadingState(status="behind", last_chapter_read=1)),
        make_sim_user("p1", "b2", user_id="b2", reading_state=ReadingState(status="behind", last_chapter_read=2)),
        make_sim_user("p1", "b4", user_id="b4", reading_state=ReadingState(status="behind", last_chapter_read=4)),
        make_sim_user("p1", "dl", user_id="dl", reading_state=ReadingState(status="dropped_lurking", last_chapter_read=2)),
        make_sim_user("p1", "os", user_id="os", reading_state=ReadingState(status="osmosis_only", last_chapter_read=0)),
    ]
    res5 = evolve_reading_states(
        ch5_users,
        current_chapter_num=5,
        dynamics=dyn,
        drift_score=0.2,
        days_since_last_chapter=3,
        catalysts=["discovery_spike"],
        rng=random.Random(9),
    )
    if res5.checkpoint_k is not None:
        assert 1 <= res5.checkpoint_k < 5
    # b4 started at 4 -> must never move backwards below 4
    assert res5.updated_states["b4"].last_chapter_read >= 4
    for rs in res5.updated_states.values():
        rs.validate_against_chapter(5)

    # Newcomer reading state init
    for ch_n, cp in ((1, None), (5, 3)):
        rs_new = initialize_newcomer_reading_state(
            current_chapter_num=ch_n, checkpoint_k=cp, rng=random.Random(12)
        )
        rs_new.validate_against_chapter(ch_n)


def test_two_pass_metrics_and_reputation_exclusions(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(make_sim_user(p.id, "u1", temperament=UserTemperament(friction=0.8)))
    u2 = tmp_db.insert_user(make_sim_user(p.id, "u2", temperament=UserTemperament(friction=0.9)))
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    pw = get_cartridge("pwitter")
    vd = get_cartridge("veddit")
    cartridges = {"pwitter": pw, "veddit": vd}

    # Pwitter: direct replies_count, supports_quotes=True, supports_dislikes=False
    p_root = make_content_node(p, tick, u1.id, node_id="pr", platform_id="pwitter", space_id="pwitter:global")
    p_rep1 = make_content_node(p, tick, u2.id, node_id="pr1", platform_id="pwitter", space_id="pwitter:global", node_type="reply", parent_id="pr", root_id="pr")
    p_rep2 = make_content_node(p, tick, u1.id, node_id="pr2", platform_id="pwitter", space_id="pwitter:global", node_type="reply", parent_id="pr1", root_id="pr")
    p_quote = make_content_node(p, tick, u2.id, node_id="pq", platform_id="pwitter", space_id="pwitter:global", node_type="quote", quoted_node_id="pr")

    # Veddit: subtree replies_count on root, supports_dislikes=True, supports_quotes=False
    v_root = make_content_node(p, tick, u1.id, node_id="vr", platform_id="veddit", space_id="veddit:v/story", node_type="thread", title="T", is_megathread=True)
    v_rep1 = make_content_node(p, tick, u2.id, node_id="vr1", platform_id="veddit", space_id="veddit:v/story", node_type="reply", parent_id="vr", root_id="vr")
    v_rep2 = make_content_node(p, tick, u1.id, node_id="vr2", platform_id="veddit", space_id="veddit:v/story", node_type="reply", parent_id="vr1", root_id="vr")
    v_mod = make_content_node(p, tick, u1.id, node_id="vm", platform_id="veddit", space_id="veddit:v/story", node_type="mod_notice", parent_id="vr", root_id="vr")

    m1 = compute_pass1_metrics([p_root, v_root], dynamics=p.dynamics, author_reputations={}, cartridges=cartridges, rng=random.Random(1))
    assert m1["pr"].dislikes is None
    assert m1["pr"].quotes_count == 0
    assert m1["vr"].dislikes is not None
    assert m1["vr"].quotes_count is None

    all_nodes = [p_root, p_rep1, p_rep2, p_quote, v_root, v_rep1, v_rep2, v_mod]
    m2 = compute_pass2_metrics(
        all_nodes,
        dynamics=p.dynamics,
        author_reputations={u1.id: 2.0, u2.id: 1.0},
        author_frictions={u1.id: 0.8, u2.id: 0.9},
        cartridges=cartridges,
        rng=random.Random(2),
    )
    # Direct vs subtree replies_count
    assert m2["pr"].replies_count == 1  # only pr1 is direct child
    assert m2["pr"].quotes_count == 1
    assert m2["vr"].replies_count == 3  # vr1, vr2, vm all descendants in subtree
    assert m2["vr1"].replies_count == 1  # child reply uses direct children
    assert m2["vr"].quotes_count is None
    # Pinned megathread net score stays >= 0 even under high comment friction
    assert (m2["vr"].likes - (m2["vr"].dislikes or 0)) >= 0

    # Reputation excludes is_megathread and mod_notice
    rep_only_excluded = compute_reputation_updates(
        [u1.model_copy(update={"reputation_score": 10.0})],
        [v_root, v_mod],
        m2,
        decay_factor=0.90,
    )
    assert rep_only_excluded[u1.id] == 9.0


def test_high_friction_dislike_enabled_nodes_produce_negative_net_scores(
    tmp_db: Database,
) -> None:
    from backend.core.models import UserRelationship

    p = tmp_db.create_project("Controversial Story", "original", "mid")
    u_hot = tmp_db.insert_user(
        make_sim_user(p.id, "hot_take", temperament=UserTemperament(friction=0.92))
    )
    u_rival = tmp_db.insert_user(
        make_sim_user(p.id, "rival_fan", temperament=UserTemperament(friction=0.88))
    )
    u_chill = tmp_db.insert_user(
        make_sim_user(p.id, "chill_fan", temperament=UserTemperament(friction=0.15))
    )
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)
    vd = get_cartridge("veddit")
    vd_space = next(s for s in tmp_db.list_spaces(p.id) if s.platform_id == "veddit")

    # 1. Normal/moderate users stay 100% positive; high-friction contrarians stay mostly positive with occasional modest negatives (-2..-18)
    calm_chill = [
        make_content_node(
            p, tick, u_chill.id, node_id=f"chill_{i}", platform_id="veddit",
            space_id=vd_space.space_id, node_type="thread", title=f"Chill take {i}",
        )
        for i in range(15)
    ]
    m_chill = compute_pass2_metrics(
        calm_chill,
        dynamics=p.dynamics.model_copy(update={"volatility": 0.45}),
        author_reputations={u_chill.id: 1.0},
        author_frictions={u_chill.id: 0.15},
        cartridges={"veddit": vd},
        rng=random.Random(10),
    )
    assert all(
        m_chill[f"chill_{i}"].likes - (m_chill[f"chill_{i}"].dislikes or 0) > 0
        for i in range(15)
    )

    calm_nodes = [
        make_content_node(
            p, tick, u_hot.id, node_id=f"calm_{i}", platform_id="veddit",
            space_id=vd_space.space_id, node_type="thread", title=f"Normal take {i}",
        )
        for i in range(25)
    ]
    m_calm = compute_pass2_metrics(
        calm_nodes,
        dynamics=p.dynamics.model_copy(update={"volatility": 0.45}),
        author_reputations={u_hot.id: 1.0},
        author_frictions={u_hot.id: 0.92},
        cartridges={"veddit": vd},
        rng=random.Random(11),
    )
    calm_nets = [m_calm[f"calm_{i}"].likes - (m_calm[f"calm_{i}"].dislikes or 0) for i in range(25)]
    assert sum(1 for net in calm_nets if net > 0) >= 16
    assert min(calm_nets) >= -18

    # 2. Genuinely high-controversy / hostile-rivalry clash can produce modest negative scores (-2..-25)
    root = make_content_node(
        p, tick, u_hot.id, node_id="vd_root", platform_id="veddit",
        space_id=vd_space.space_id, node_type="thread", title="Polarizing Take",
    )
    clash_replies = [
        make_content_node(
            p, tick, u_rival.id if i % 2 == 0 else u_hot.id, node_id=f"vd_rep_{i}",
            platform_id="veddit", space_id=vd_space.space_id, node_type="reply",
            parent_id="vd_root", root_id="vd_root",
        )
        for i in range(12)
    ]
    rels = [
        UserRelationship(
            project_id=p.id, user_a_id=u_hot.id, user_b_id=u_rival.id,
            interaction_count=4, affinity=-0.75, memory_note="Bitter rivals", last_sim_day=1,
        )
    ]
    m2 = compute_pass2_metrics(
        [root, *clash_replies],
        dynamics=p.dynamics.model_copy(update={"volatility": 0.78}),
        author_reputations={u_hot.id: 0.5, u_rival.id: 0.5, u_chill.id: 1.0},
        author_frictions={u_hot.id: 0.92, u_rival.id: 0.88, u_chill.id: 0.15},
        cartridges={"veddit": vd},
        relationships=rels,
        rng=random.Random(7),
    )
    clash_nets = [m2[n.id].likes - (m2[n.id].dislikes or 0) for n in [root, *clash_replies]]
    neg_nets = [net for net in clash_nets if net < 0]
    assert len(neg_nets) >= 1
    assert all(-25 <= net < 0 for net in neg_nets)
