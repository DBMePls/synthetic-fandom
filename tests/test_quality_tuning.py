from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path
from typing import Any

from backend.agents.broker import (
    build_agent_prompt,
    compute_momentary_register,
    resolve_story_access,
    select_feed_candidates,
)
from backend.agents.llm_router import LLMRouter, LLMRouterConfig, ProviderResponse
from backend.agents.spawner import spawn_user_cohort
from backend.core.db import Database
from backend.core.dynamics import compute_pass2_metrics
from backend.core.engine import SimulationEngine
from backend.core.models import (
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    FandomEra,
    KnownFigure,
    MemeEntry,
    ReadingState,
    ReceiptRef,
    StorySignals,
    User,
    UserRelationship,
    UserTemperament,
    ZeitgeistState,
)
from backend.platforms.registry import get_registry
from tests.test_engine import _FullEngineMockAdapter


def _make_user(
    project_id: str,
    uid: str,
    handle: str,
    *,
    reading_status: str = "caught_up",
    last_chapter_read: int = 2,
    active_spaces: list[str],
) -> User:
    return User(
        id=uid,
        project_id=project_id,
        handle=handle,
        display_name=handle.title(),
        account_role="sim",
        joined_chapter=1,
        joined_sim_day=1,
        is_dormant=False,
        is_mod_spaces=[],
        reputation_score=3.0,
        activity_drive=0.7,
        identity_anchor="Impatient reader who loves messy character dynamics and hates filler.",
        style_fingerprint="lowercase, brief bursts, minimal punctuation",
        temperament=UserTemperament(
            irony_shield=0.5, friction=0.6, stubbornness=0.5, effort=0.45
        ),
        reading_state=ReadingState(
            status=reading_status,  # type: ignore[arg-type]
            last_chapter_read=last_chapter_read,
            attention=0.6,
        ),
        current_lenses=["character tension", "pacing"],
        personal_history=["First bullet", "Second bullet", "Third bullet"],
        active_platforms=["pwitter", "veddit"],
        active_spaces=active_spaces,
    )


def test_spawner_prompt_forbids_day_job_caricatures(tmp_path: Path) -> None:
    db = Database(tmp_path / "spawn_q.db")
    db.init_schema()
    proj = db.create_project("Quality Story", "original", "niche")
    captured_prompts: list[str] = []

    class _CaptureAdapter:
        async def generate(self, **kwargs: Any) -> ProviderResponse:
            captured_prompts.append(kwargs.get("prompt", ""))
            return ProviderResponse(
                text=json.dumps(
                    {
                        "users": [
                            {
                                "handle": "casual_fan_1",
                                "display_name": "Casual Fan",
                                "identity_anchor": "Reads serials late at night for character drama and ignores lore dumps.",
                                "style_fingerprint": "lowercase, short lines",
                                "temperament": {
                                    "stubbornness": 0.4,
                                    "friction": 0.5,
                                    "irony_shield": 0.6,
                                    "effort": 0.85,
                                },
                                "current_lenses": ["character drama"],
                                "activity_drive": 0.7,
                                "has_recurring_output_habit": False,
                            }
                        ]
                    }
                )
            )

        async def count_tokens(self, **kwargs: Any) -> int:
            return 100

        async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
            return "c1", 100

        async def delete_cache(self, cache_id: str) -> None:
            return None

    router = LLMRouter(LLMRouterConfig(), gemini_adapter=_CaptureAdapter())
    asyncio.run(
        spawn_user_cohort(
            router,
            project=proj,
            signals=StorySignals(),
            count=1,
            current_chapter_num=1,
            current_sim_day=1,
            checkpoint_k=None,
            existing_users=[],
            default_spaces_by_platform={"pwitter": ["pwitter:global"]},
            rng=random.Random(1),
        )
    )
    assert captured_prompts
    p = captured_prompts[0]
    assert "Do NOT define readers by niche technical professions" in p
    assert "reading taste" in p.lower()


def test_compact_wave2_reply_prompt_size_and_word_ceilings(tmp_path: Path) -> None:
    db = Database(tmp_path / "prompt_q.db")
    db.init_schema()
    proj = db.create_project("Compact Prompt Story", "original", "mid")
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    cart = get_registry().get("pwitter")

    u1 = _make_user(proj.id, "u1", "alice", active_spaces=[pw_space.space_id])
    u2 = _make_user(proj.id, "u2", "bob", active_spaces=[pw_space.space_id])
    db.insert_users([u1, u2])
    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=2)

    root = ContentNode(
        id="n_root",
        project_id=proj.id,
        platform_id="pwitter",
        space_id=pw_space.space_id,
        parent_id=None,
        root_id="n_root",
        node_type="post",
        author_id="u1",
        tick_id=tick.id,
        stage="wave_1b",
        sim_day=1,
        sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(body="That ending was wild.", tags=["ch2"]),
        metrics=ContentNodeMetrics(likes=10),
        status="active",
    )
    db.insert_content_nodes([root])

    # Rich Zeitgeist + Eras + Relationships that would previously bloat prompts > 6,000 chars
    rich_zg = ZeitgeistState(
        dominant_vibe="A" * 300,
        fault_lines=["F" * 200, "G" * 200],
        fanon_myths=["M" * 200],
        author_perception="P" * 250,
        active_memes_with_age=[
            MemeEntry(id=f"m{i}", phrase=f"phrase {i}", origin_chapter=1, age_ticks=1)
            for i in range(6)
        ],
        known_figures=[
            KnownFigure(user_id="u1", handle="alice", note="N" * 150)
        ],
        iconic_moments=[
            ReceiptRef(node_id="n_root", author_handle="alice", chapter_num=1, note="R" * 150)
        ],
    )
    eras = [
        FandomEra(
            id="e1",
            project_id=proj.id,
            era_index=1,
            title="Era One",
            chapter_range="Ch 1-2",
            sim_day_range="Day 1-5",
            summary="E" * 250,
        )
    ]
    rels = [
        UserRelationship(
            project_id=proj.id,
            user_a_id="u2",
            user_b_id="u1",
            interaction_count=3,
            affinity=0.5,
            memory_note="Agreed on chapter 1.",
            last_sim_day=1,
        )
    ]

    access = resolve_story_access(
        u2,
        current_chapter_num=2,
        wave_stage="wave_2a",
        full_story_cache=None,
        checkpoint_cache=None,
        checkpoint_k=None,
        latest_chapter=None,
        project=proj,
        force_detached=True,
    )
    reg = compute_momentary_register(u2, cart, rng=random.Random(1))
    bp = build_agent_prompt(
        db=db,
        project=proj,
        user=u2,
        cartridge=cart,
        space=pw_space,
        node_type="reply",
        wave_stage="wave_2a",
        current_chapter_num=2,
        current_sim_day=2,
        current_tick_id=tick.id,
        zeitgeist=rich_zg,
        story_access=access,
        register=reg,
        target_node=root,
        relationships=rels,
        handle_by_id={"u1": "alice", "u2": "bob"},
        eras=eras,
    )
    assert len(bp.prompt) <= 3000
    assert "Length (" in bp.prompt
    assert "Release metadata:" not in bp.prompt
    assert "Era One" not in bp.prompt
    assert "Notable past posts:" not in bp.prompt


def test_current_tick_wave2_targeting_and_cross_tick_replies_count(tmp_path: Path) -> None:
    db = Database(tmp_path / "target_q.db")
    db.init_schema()
    proj = db.create_project("Recency Story", "original", "mid")
    vd_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "veddit")
    cart = get_registry().get("veddit")

    u_cu = _make_user(
        proj.id, "ucu", "caught_user", reading_status="caught_up", last_chapter_read=2, active_spaces=[vd_space.space_id]
    )
    u_bh = _make_user(
        proj.id, "ubh", "behind_user", reading_status="behind", last_chapter_read=1, active_spaces=[vd_space.space_id]
    )
    u_op = _make_user(
        proj.id, "uop", "op_user", reading_status="caught_up", last_chapter_read=2, active_spaces=[vd_space.space_id]
    )
    db.insert_users([u_cu, u_bh, u_op])

    t1 = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)
    t2 = db.create_tick(proj.id, "chapter_drop", start_sim_day=2, sim_day=3, chapter_num=2)

    old_node = ContentNode(
        id="old_root",
        project_id=proj.id,
        platform_id="veddit",
        space_id=vd_space.space_id,
        parent_id=None,
        root_id="old_root",
        node_type="thread",
        author_id="uop",
        tick_id=t1.id,
        stage="wave_1b",
        sim_day=1,
        sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="Old Ch 1 Thread", body="Old body", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=50, replies_count=0),
        status="active",
    )
    new_node = ContentNode(
        id="new_root",
        project_id=proj.id,
        platform_id="veddit",
        space_id=vd_space.space_id,
        parent_id=None,
        root_id="new_root",
        node_type="thread",
        author_id="uop",
        tick_id=t2.id,
        stage="wave_1b",
        sim_day=2,
        sim_timestamp="Day 0002 10:00",
        payload=ContentNodePayload(title="New Ch 2 Thread", body="New body", tags=["ch2"]),
        metrics=ContentNodeMetrics(likes=5, replies_count=0),
        status="active",
    )
    db.insert_content_nodes([old_node, new_node])

    tick_ch_map = {t1.id: 1, t2.id: 2}
    # caught_up strictly gets current-tick node only
    cu_cands = select_feed_candidates(
        u_cu,
        cart,
        [old_node, new_node],
        nodes_by_id={"old_root": old_node, "new_root": new_node},
        author_reputations={"uop": 3.0},
        current_chapter_num=2,
        tick_chapter_map=tick_ch_map,
        current_tick_id=t2.id,
        restrict_to_current_tick=True,
        current_sim_day=2,
        rng=random.Random(1),
    )
    assert [c.id for c in cu_cands] == ["new_root"]

    # behind user can still target prior-tick Ch 1 node
    bh_cands = select_feed_candidates(
        u_bh,
        cart,
        [old_node, new_node],
        nodes_by_id={"old_root": old_node, "new_root": new_node},
        author_reputations={"uop": 3.0},
        current_chapter_num=2,
        tick_chapter_map=tick_ch_map,
        current_tick_id=t2.id,
        restrict_to_current_tick=True,
        current_sim_day=2,
        rng=random.Random(1),
    )
    assert "old_root" in [c.id for c in bh_cands]

    # Cross-tick Pass 2 replies_count zero-drift check
    cross_reply = ContentNode(
        id="cr1",
        project_id=proj.id,
        platform_id="veddit",
        space_id=vd_space.space_id,
        parent_id="old_root",
        root_id="old_root",
        node_type="reply",
        author_id="ubh",
        tick_id=t2.id,
        stage="wave_2a",
        sim_day=2,
        sim_timestamp="Day 0002 12:00",
        payload=ContentNodePayload(body="Just caught up to Ch 1!", tags=["ch1"]),
        metrics=ContentNodeMetrics(),
        status="active",
    )
    pass2 = compute_pass2_metrics(
        [new_node, cross_reply],
        dynamics=proj.dynamics,
        author_reputations={"uop": 3.0, "ubh": 1.0},
        author_frictions={"uop": 0.5, "ubh": 0.5},
        cartridges={"veddit": cart},
        all_project_nodes=[old_node, new_node, cross_reply],
        rng=random.Random(1),
    )
    assert "old_root" in pass2
    assert pass2["old_root"].replies_count == 1


def test_chapter_drop_zero_wave2_orphan_roots_and_staggered_reactive_wave(tmp_path: Path) -> None:
    db = Database(tmp_path / "density_q.db")
    db.init_schema()
    proj = db.create_project("Density Story", "original", "mid")
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    engine = SimulationEngine(db, router, rng=random.Random(11))

    tick = asyncio.run(
        engine.run_chapter_drop(proj.id, title="Chapter 1", raw_text="A sharp turn at the gate.")
    )
    assert isinstance(tick.metadata.cache_stats.get("caught_up_user_ids"), list)
    nodes = db.list_content_nodes(proj.id, tick_id=tick.id)
    w2_nodes = [n for n in nodes if n.stage in ("wave_2a", "wave_2b")]
    # Zero orphan roots in Wave 2a / 2b: every node must be a reply or quote
    assert all(n.node_type in ("reply", "quote") for n in w2_nodes)

    # Staggered reactive_wave + token_usage accumulation on consolidate
    author = db.get_human_author(proj.id)
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    hi_tick = asyncio.run(
        engine.run_human_intervention(
            proj.id,
            author_id=author.id,
            platform_id="pwitter",
            space_id=pw_space.space_id,
            node_type="post",
            body="Big reveal coming next chapter!",
        )
    )
    before_calls = hi_tick.metadata.token_usage.get("total_calls", 0)
    cons_tick = asyncio.run(engine.consolidate_pending_aftermath(proj.id))
    assert cons_tick is not None
    after_calls = cons_tick.metadata.token_usage.get("total_calls", 0)
    assert after_calls > before_calls


def test_bench_aliveness_live_cheap_token_cost_and_judge_fields(capsys: Any) -> None:
    from scripts.bench_aliveness import _BenchmarkMockAdapter, run_live_cheap_benchmark

    exit_code = asyncio.run(
        run_live_cheap_benchmark(
            num_chapters=1,
            model_name="gemini-3.5-flash-lite",
            judge_model="gemini-3.8-flash",
            usd_to_try=38.0,
            sim_adapter=_BenchmarkMockAdapter(),
            judge_adapter=_BenchmarkMockAdapter(),
        )
    )
    out = capsys.readouterr().out
    assert exit_code == 0
    assert "Tick Ch 1: in=" in out
    assert "in=0," not in out
    assert "Authenticity Judge (gemini-3.8-flash" in out
    assert "Total Run Cost: $" in out
    assert "$0.00000 USD" not in out
    assert "Overall Live Verdict: [PASS]" in out


def test_meme_gating_reading_status_and_author_reaction_prompts(tmp_path: Path) -> None:
    from backend.agents.broker import MomentaryRegister, build_zeitgeist_context

    db = Database(tmp_path / "audit_fixes.db")
    db.init_schema()
    proj = db.create_project("Audit Story", "original", "niche")
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    cart = get_registry().get("pwitter")

    u_cu = _make_user(proj.id, "ucu", "caught_fan", reading_status="caught_up", last_chapter_read=3, active_spaces=[pw_space.space_id])
    u_os = _make_user(proj.id, "uos", "osmosis_fan", reading_status="osmosis_only", last_chapter_read=0, active_spaces=[pw_space.space_id])
    u_dr = _make_user(proj.id, "udr", "dropped_fan", reading_status="dropped_lurking", last_chapter_read=1, active_spaces=[pw_space.space_id])
    author = db.get_human_author(proj.id)
    burner = db.create_burner_account(proj.id, handle="secret_burner", display_name="Secret")
    db.insert_users([u_cu, u_os, u_dr])

    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=3)
    ch1_node = ContentNode(
        id="n_ch1", project_id=proj.id, platform_id="pwitter", space_id=pw_space.space_id,
        parent_id=None, root_id="n_ch1", node_type="post", author_id="ucu", tick_id=tick.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(body="Chapter 1 receipt text", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=5), status="active",
    )
    ch3_node = ContentNode(
        id="n_ch3", project_id=proj.id, platform_id="pwitter", space_id=pw_space.space_id,
        parent_id=None, root_id="n_ch3", node_type="post", author_id="ucu", tick_id=tick.id,
        stage="wave_1b", sim_day=2, sim_timestamp="Day 0002 10:00",
        payload=ContentNodePayload(body="Chapter 3 spoiler receipt", tags=["ch3"]),
        metrics=ContentNodeMetrics(likes=5), status="active",
    )
    author_node = ContentNode(
        id="n_auth", project_id=proj.id, platform_id="pwitter", space_id=pw_space.space_id,
        parent_id=None, root_id="n_auth", node_type="author_post", author_id=author.id, tick_id=tick.id,
        stage="human_post", sim_day=2, sim_timestamp="Day 0002 11:00",
        payload=ContentNodePayload(body="Thanks for reading Chapter 3!", tags=["author"]),
        metrics=ContentNodeMetrics(likes=20), status="active",
    )
    burner_node = ContentNode(
        id="n_burn", project_id=proj.id, platform_id="pwitter", space_id=pw_space.space_id,
        parent_id=None, root_id="n_burn", node_type="post", author_id=burner.id, tick_id=tick.id,
        stage="human_post", sim_day=2, sim_timestamp="Day 0002 11:05",
        payload=ContentNodePayload(body="Just a normal peer take.", tags=["peer"]),
        metrics=ContentNodeMetrics(likes=3), status="active",
    )
    db.insert_content_nodes([ch1_node, ch3_node, author_node, burner_node])

    zg = ZeitgeistState(
        dominant_vibe="Lively",
        active_memes_with_age=[MemeEntry(id="m1", phrase="overused catchphrase", origin_chapter=1, age_ticks=1)],
        iconic_moments=[
            ReceiptRef(node_id="n_ch1", author_handle="caught_fan", chapter_num=1, note="ch1"),
            ReceiptRef(node_id="n_ch3", author_handle="caught_fan", chapter_num=3, note="ch3"),
        ],
    )
    access = resolve_story_access(
        u_cu, current_chapter_num=3, wave_stage="wave_2a", full_story_cache=None,
        checkpoint_cache=None, checkpoint_k=None, latest_chapter=None, project=proj, force_detached=True,
    )
    reg_gut = MomentaryRegister(0.5, 0.5, "baseline", "brief", "personal_gut_reaction", 0.85)
    reg_meme = MomentaryRegister(0.5, 0.5, "baseline", "brief", "community_and_meme_play", 0.85)

    # 1. Meme gating on replies and standalone posts
    p_reply_gut = build_agent_prompt(
        db=db, project=proj, user=u_cu, cartridge=cart, space=pw_space, node_type="reply",
        wave_stage="wave_2a", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_gut, target_node=ch3_node,
    )
    p_reply_meme = build_agent_prompt(
        db=db, project=proj, user=u_cu, cartridge=cart, space=pw_space, node_type="reply",
        wave_stage="wave_2a", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_meme, target_node=ch3_node,
    )
    assert "overused catchphrase" not in p_reply_gut.prompt
    assert "overused catchphrase" in p_reply_meme.prompt

    # 2. Reading status boundaries + zeitgeist receipt filtering
    p_os = build_agent_prompt(
        db=db, project=proj, user=u_os, cartridge=cart, space=pw_space, node_type="reply",
        wave_stage="wave_2a", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_gut, target_node=ch3_node,
    )
    p_dr = build_agent_prompt(
        db=db, project=proj, user=u_dr, cartridge=cart, space=pw_space, node_type="reply",
        wave_stage="wave_2a", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_gut, target_node=ch3_node,
    )
    assert "osmosis-only bystander" in p_os.prompt
    assert "dropped after Chapter 1" in p_dr.prompt

    zg_os = build_zeitgeist_context(db, proj.id, u_os, zg, current_chapter_num=3)
    zg_dr = build_zeitgeist_context(db, proj.id, u_dr, zg, current_chapter_num=3)
    assert "Chapter 1 receipt text" not in zg_os
    assert "Chapter 3 spoiler receipt" not in zg_os
    assert "Chapter 1 receipt text" in zg_dr
    assert "Chapter 3 spoiler receipt" not in zg_dr

    # 3. Official author reaction note vs strict burner isolation
    roles = {author.id: "human_author", burner.id: "human_burner", u_cu.id: "sim"}
    p_auth = build_agent_prompt(
        db=db, project=proj, user=u_cu, cartridge=cart, space=pw_space, node_type="quote",
        wave_stage="reactive_wave", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_gut, quoted_node=author_node,
        author_roles_by_id=roles,
    )
    p_burn = build_agent_prompt(
        db=db, project=proj, user=u_cu, cartridge=cart, space=pw_space, node_type="quote",
        wave_stage="reactive_wave", current_chapter_num=3, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=zg, story_access=access, register=reg_gut, quoted_node=burner_node,
        author_roles_by_id=roles,
    )
    assert "actual author speaking directly to readers" in p_auth.prompt
    assert "actual author speaking directly to readers" not in p_burn.prompt


def test_wave1b_excludes_osmosis_and_wave2b_caps_per_author(tmp_path: Path) -> None:
    from collections import Counter

    db = Database(tmp_path / "wave_caps.db")
    db.init_schema()
    proj = db.create_project("Cap Story", "original", "niche")
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    vd_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "veddit")

    # Seed caught_up + osmosis_only users
    users = [
        _make_user(
            proj.id, f"cu_{i}", f"reader_{i}", reading_status="caught_up", last_chapter_read=1,
            active_spaces=[pw_space.space_id, vd_space.space_id],
        )
        for i in range(6)
    ] + [
        _make_user(
            proj.id, f"os_{i}", f"bystander_{i}", reading_status="osmosis_only", last_chapter_read=0,
            active_spaces=[pw_space.space_id, vd_space.space_id],
        )
        for i in range(4)
    ]
    db.insert_users(users)
    osmosis_ids = {f"os_{i}" for i in range(4)}

    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=50000),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    engine = SimulationEngine(db, router, rng=random.Random(42))
    tick = asyncio.run(
        engine.run_chapter_drop(proj.id, title="Chapter 1", raw_text="A crisp opening scene.")
    )
    nodes = db.list_content_nodes(proj.id, tick_id=tick.id)
    users_after = {u.id: u for u in db.list_sim_users(proj.id)}
    w1b_authors = {n.author_id for n in nodes if n.stage == "wave_1b"}
    assert w1b_authors
    assert all(
        users_after[uid].reading_state is not None
        and users_after[uid].reading_state.status in ("caught_up", "behind")
        for uid in w1b_authors
    )

    w2b_counts = Counter(n.author_id for n in nodes if n.stage == "wave_2b")
    assert all(cnt <= 2 for cnt in w2b_counts.values())


def test_long_horizon_universal_fixes_unit_coverage(tmp_path: Path) -> None:
    from backend.agents.aftermath import run_aftermath
    from backend.agents.generator import generate_single_node
    from backend.core.dynamics import (
        compute_thread_friction,
        evaluate_moderation_candidates,
        update_project_dynamics,
    )
    from backend.core.models import ProjectDynamics

    # 1. No post-hiatus double-decay when unaccounted_gap_days=1 after a 60-day time_skip
    dyn = ProjectDynamics(
        visibility=0.38, stickiness=0.65, volatility=0.30, mood_inertia=0.50, active_reader_est=3000
    )
    res_rebound = update_project_dynamics(
        dyn,
        StorySignals(),
        scale_preset="niche",
        chapter_num=8,
        days_since_last_chapter=61,
        unaccounted_gap_days=1,
        rng=random.Random(1),
    )
    assert res_rebound.dynamics.visibility > dyn.visibility

    # 2. Thread friction triggers moderation at high volatility + peak-2 fighters, not at low cozy volatility
    db = Database(tmp_path / "long_horizon.db")
    db.init_schema()
    proj = db.create_project("Long Story", "original", "mid")
    vd_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "veddit")
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    cart_pw = get_registry().get("pwitter")
    carts = {c.platform_id: c for c in get_registry().list_all()}

    u1 = _make_user(proj.id, "u1", "alpha_1", active_spaces=[vd_space.space_id, pw_space.space_id])
    u2 = _make_user(proj.id, "u2", "beta_2", active_spaces=[vd_space.space_id, pw_space.space_id])
    db.insert_users([u1, u2])
    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=2)

    root = ContentNode(
        id="r1", project_id=proj.id, platform_id="veddit", space_id=vd_space.space_id,
        parent_id=None, root_id="r1", node_type="thread", author_id="u1", tick_id=tick.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="Debate", body="Heated topic", tags=["debate"]),
        metrics=ContentNodeMetrics(likes=5), status="active",
    )
    replies = [
        ContentNode(
            id=f"c{i}", project_id=proj.id, platform_id="veddit", space_id=vd_space.space_id,
            parent_id="r1", root_id="r1", node_type="reply", author_id=("u2" if i % 2 else "u1"),
            tick_id=tick.id, stage="wave_2a", sim_day=1, sim_timestamp=f"Day 0001 10:{10+i:02d}",
            payload=ContentNodePayload(body=f"Sharp pushback {i}", tags=["debate"]),
            metrics=ContentNodeMetrics(likes=3), status="active",
        )
        for i in range(8)
    ]
    db.insert_content_nodes([root, *replies])
    frictions = {"u1": 0.85, "u2": 0.90}
    f_cozy = compute_thread_friction([root, *replies], {"u1": 0.35, "u2": 0.40}, project_volatility=0.18)
    f_heated = compute_thread_friction([root, *replies], frictions, project_volatility=0.82)
    assert f_cozy < 0.70
    assert f_heated >= 0.75
    cands = evaluate_moderation_candidates(
        [root, *replies], cartridges=carts, author_frictions=frictions, project_volatility=0.82
    )
    assert len(cands) == 1 and cands[0].root_id == "r1"

    # 3. Aftermath rejects >7-word memes & preserves prior unresolved active_predictions
    db.upsert_zeitgeist(
        proj.id,
        1,
        ZeitgeistState(
            active_predictions=[
                ReceiptRef(node_id="r1", author_handle="alpha_1", chapter_num=1, note="Early Ch 1 bet")
            ],
            iconic_moments=[
                ReceiptRef(node_id="r1", author_handle="alpha_1", chapter_num=1, note="Early Ch 1 moment")
            ],
        ),
    )

    class _AftermathCaptureAdapter:
        async def generate(self, **kwargs: Any) -> ProviderResponse:
            prompt = kwargs.get("prompt", "")
            if "Update the global community cultural state" in prompt:
                return ProviderResponse(
                    text=json.dumps(
                        {
                            "demographic_balance": "Balanced",
                            "dominant_vibe": "Tense",
                            "retire_meme_ids": [],
                            "new_memes": [
                                {"phrase": "short punchy meme", "origin_chapter": 2},
                                {
                                    "phrase": "this is a way too long full sentence that should never be accepted as a meme",
                                    "origin_chapter": 2,
                                },
                            ],
                            "fault_lines": ["Split A"],
                            "fanon_myths": [],
                            "author_perception": "Strong",
                            "known_figure_notes": [],
                            "platform_splits": [],
                            "iconic_moments": [],
                            "active_predictions": [
                                {"node_id": "c0", "author_handle": "alpha_1", "chapter_num": 2, "note": "Ch 2 bet"}
                            ],
                            "resolve_prediction_node_ids": [],
                            "space_culture_updates": [],
                            "close_era": None,
                            "splinter_space": None,
                        }
                    )
                )
            return ProviderResponse(text=json.dumps({"user_updates": [], "relationship_updates": []}))

        async def count_tokens(self, **kwargs: Any) -> int:
            return 100

        async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
            return "c1", 100

        async def delete_cache(self, cache_id: str) -> None:
            return None

    router_am = LLMRouter(LLMRouterConfig(), gemini_adapter=_AftermathCaptureAdapter())
    am_res = asyncio.run(
        run_aftermath(db, router_am, project=proj, tick=tick, current_chapter_num=2, cartridges=carts)
    )
    meme_phrases = [m.phrase for m in am_res.zeitgeist.active_memes_with_age]
    assert meme_phrases == ["short punchy meme"]
    pred_ids = [p.node_id for p in am_res.zeitgeist.active_predictions]
    assert "r1" in pred_ids and "c0" in pred_ids

    # 4. Generator preserves optional media_desc on non-fanwork posts
    class _MediaAdapter(_AftermathCaptureAdapter):
        async def generate(self, **kwargs: Any) -> ProviderResponse:
            return ProviderResponse(
                text=json.dumps(
                    {
                        "title": None,
                        "body": "Look at this chart.",
                        "media_desc": "A scribbled napkin diagram with red arrows.",
                        "tags": ["theory"],
                    }
                )
            )

    router_m = LLMRouter(LLMRouterConfig(), gemini_adapter=_MediaAdapter())
    access = resolve_story_access(
        u1, current_chapter_num=2, wave_stage="wave_1b", full_story_cache=None,
        checkpoint_cache=None, checkpoint_k=None, latest_chapter=None, project=proj, force_detached=True,
    )
    reg_media_on = compute_momentary_register(u1, cart_pw, node_type="post", rng=random.Random(1))
    reg_media_on.attach_media = True
    bp_on = build_agent_prompt(
        db=db, project=proj, user=u1, cartridge=cart_pw, space=pw_space, node_type="post",
        wave_stage="wave_1b", current_chapter_num=2, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=ZeitgeistState(), story_access=access, register=reg_media_on,
    )
    gen_node = asyncio.run(
        generate_single_node(router_m, bp_on, tick_id=tick.id, stage="wave_1b", sim_day=2, sim_timestamp="Day 0002 10:00")
    )
    assert gen_node is not None
    assert gen_node.payload.media_desc == "A scribbled napkin diagram with red arrows."

    reg_media_off = compute_momentary_register(u1, cart_pw, node_type="post", rng=random.Random(1))
    reg_media_off.attach_media = False
    bp_off = build_agent_prompt(
        db=db, project=proj, user=u1, cartridge=cart_pw, space=pw_space, node_type="post",
        wave_stage="wave_1b", current_chapter_num=2, current_sim_day=2, current_tick_id=tick.id,
        zeitgeist=ZeitgeistState(), story_access=access, register=reg_media_off,
    )
    gen_node_off = asyncio.run(
        generate_single_node(router_m, bp_off, tick_id=tick.id, stage="wave_1b", sim_day=2, sim_timestamp="Day 0002 10:05")
    )
    assert gen_node_off is not None
    assert gen_node_off.payload.media_desc is None


def test_spawner_prompt_anonymous_handles_and_no_formal_punctuation(tmp_path: Path) -> None:
    db = Database(tmp_path / "spawn_anon.db")
    db.init_schema()
    proj = db.create_project("Anon Story", "original", "niche")
    captured_prompts: list[str] = []

    class _CaptureAdapter:
        async def generate(self, **kwargs: Any) -> ProviderResponse:
            captured_prompts.append(kwargs.get("prompt", ""))
            return ProviderResponse(text=json.dumps({"users": []}))

        async def count_tokens(self, **kwargs: Any) -> int:
            return 100

        async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
            return "c1", 100

        async def delete_cache(self, cache_id: str) -> None:
            return None

    router = LLMRouter(LLMRouterConfig(), gemini_adapter=_CaptureAdapter())
    asyncio.run(
        spawn_user_cohort(
            router,
            project=proj,
            signals=StorySignals(),
            count=2,
            current_chapter_num=1,
            current_sim_day=1,
            checkpoint_k=None,
            existing_users=[],
            default_spaces_by_platform={"pwitter": ["pwitter:global"]},
            rng=random.Random(2),
        )
    )
    assert captured_prompts
    p = captured_prompts[0]
    assert "anonymous internet pseudonyms" in p
    assert "FirstName_LastInitial_Year" in p
    assert "semicolons" in p and "em-dashes" in p and "polished punctuation" in p
    assert "Do NOT define readers by niche technical professions" in p
    assert "reading taste" in p.lower()


def test_length_band_distributions_and_anti_dead_internet_rules(tmp_path: Path) -> None:
    from backend.agents.broker import _LENGTH_BAND_DIRECTIONS, roll_length_band

    cart_pw = get_registry().get("pwitter")
    cart_vd = get_registry().get("veddit")

    rng_pw = random.Random(101)
    n_draws = 1000
    pw_bands = [
        roll_length_band(
            rng_pw.uniform(0.05, 0.50),
            cart_pw,
            "baseline",
            is_reply=(i % 2 == 0),
            rng=rng_pw,
        )
        for i in range(n_draws)
    ]
    pw_short = sum(1 for b in pw_bands if b in ("fragment", "brief")) / n_draws
    pw_frag = sum(1 for b in pw_bands if b == "fragment") / n_draws
    assert pw_short >= 0.75
    assert pw_frag >= 0.35

    rng_vd = random.Random(202)
    vd_reply_bands = [
        roll_length_band(
            rng_vd.uniform(0.25, 0.85),
            cart_vd,
            "baseline",
            is_reply=True,
            rng=rng_vd,
        )
        for _ in range(n_draws)
    ]
    vd_reply_short = sum(1 for b in vd_reply_bands if b in ("fragment", "brief")) / n_draws
    assert 0.38 <= vd_reply_short <= 0.65

    assert "2-10 words" in _LENGTH_BAND_DIRECTIONS["fragment"]
    assert "10-25 words" in _LENGTH_BAND_DIRECTIONS["brief"]
    assert "25-75 words" in _LENGTH_BAND_DIRECTIONS["standard"]
    assert "75-180 words" in _LENGTH_BAND_DIRECTIONS["deep"]

    db = Database(tmp_path / "cadence.db")
    db.init_schema()
    proj = db.create_project("Cadence Story", "original", "niche")
    pw_space = next(s for s in db.list_spaces(proj.id) if s.platform_id == "pwitter")
    u1 = _make_user(proj.id, "u1", "moss_9", active_spaces=[pw_space.space_id])
    db.insert_users([u1])
    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)
    access = resolve_story_access(
        u1, current_chapter_num=1, wave_stage="wave_1b", full_story_cache=None,
        checkpoint_cache=None, checkpoint_k=None, latest_chapter=None, project=proj, force_detached=True,
    )
    reg = compute_momentary_register(u1, cart_pw, is_reply=False, rng=random.Random(3))
    bp = build_agent_prompt(
        db=db, project=proj, user=u1, cartridge=cart_pw, space=pw_space, node_type="post",
        wave_stage="wave_1b", current_chapter_num=1, current_sim_day=1, current_tick_id=tick.id,
        zeitgeist=ZeitgeistState(), story_access=access, register=reg,
    )
    assert "ordinary online community member" in bp.system_instruction
    assert "Stay grounded inside the story's own world" in bp.system_instruction
    assert "NEVER use semicolons (;)" not in bp.system_instruction
    assert len(bp.system_instruction) < 1500


def test_cast_diversity_per_tick_cap_and_softened_skew(tmp_path: Path) -> None:
    from collections import Counter

    from backend.core.dynamics import compute_participation_budget, manage_active_cast
    from backend.core.models import default_dynamics_for_scale

    niche_dyn = default_dynamics_for_scale("niche")
    budget = compute_participation_budget(
        niche_dyn, active_sim_count=0, chapter_num=1, rng=random.Random(4)
    )
    assert 22 <= budget.spawn_count <= 28

    cast_res = manage_active_cast([], dynamics=niche_dyn, rng=random.Random(4))
    assert 35 <= cast_res.target_soft_cap <= 85

    db = Database(tmp_path / "diversity.db")
    db.init_schema()
    proj = db.create_project("Diverse Story", "original", "niche")
    spaces = db.list_spaces(proj.id)
    space_ids = [s.space_id for s in spaces]
    seed_users = [
        _make_user(
            proj.id,
            f"u_{i}",
            f"anon_{i}",
            last_chapter_read=1,
            active_spaces=space_ids,
        ).model_copy(update={"activity_drive": 0.90 if i < 5 else 0.25})
        for i in range(30)
    ]
    db.insert_users(seed_users)

    router = LLMRouter(LLMRouterConfig(), gemini_adapter=_FullEngineMockAdapter())
    engine = SimulationEngine(db, router, rng=random.Random(7))

    # Tiny-cast fallback: 4-user pool with 2 already at cap still fills count=4
    tiny = seed_users[:4]
    picked_tiny = engine._sample_participants(
        tiny,
        4,
        newcomer_share=0.0,
        current_chapter_num=2,
        tick_author_counts={tiny[0].id: 2, tiny[1].id: 2},
        max_per_tick=2,
    )
    assert len(picked_tiny) == 4

    tick = asyncio.run(
        engine.run_chapter_drop(
            proj.id,
            title="Ch 1",
            raw_text="A brisk opening chapter with sharp conflict and dialogue.",
        )
    )
    sim_nodes = [
        n
        for n in db.list_content_nodes(proj.id, tick_id=tick.id)
        if not n.payload.is_megathread and n.node_type != "mod_notice"
    ]
    author_counts = Counter(n.author_id for n in sim_nodes)
    assert max(author_counts.values()) <= 2
    assert len(author_counts) >= 16


def test_audit_quality_dead_internet_checks(tmp_path: Path) -> None:
    from scripts.audit_quality import audit_quality

    # 1. Realistic short-form DB passes
    good_db_path = tmp_path / "good_audit.db"
    db_ok = Database(good_db_path)
    db_ok.init_schema()
    p_ok = db_ok.create_project("Good Story", "original", "obscure")
    pw_sp = next(s for s in db_ok.list_spaces(p_ok.id) if s.platform_id == "pwitter")
    vd_sp = next(s for s in db_ok.list_spaces(p_ok.id) if s.platform_id == "veddit")
    users_ok = [
        _make_user(p_ok.id, f"u{i}", f"user_{i}", active_spaces=[pw_sp.space_id, vd_sp.space_id])
        for i in range(6)
    ]
    db_ok.insert_users(users_ok)
    t_ok = db_ok.create_tick(p_ok.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)
    pw_root = ContentNode(
        id="pw_r", project_id=p_ok.id, platform_id="pwitter", space_id=pw_sp.space_id,
        parent_id=None, root_id="pw_r", node_type="post", author_id="u0", tick_id=t_ok.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(body="wait he actually did it lol", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=5, replies_count=1), status="active",
    )
    pw_rep = ContentNode(
        id="pw_c1", project_id=p_ok.id, platform_id="pwitter", space_id=pw_sp.space_id,
        parent_id="pw_r", root_id="pw_r", node_type="reply", author_id="u1", tick_id=t_ok.id,
        stage="wave_2a", sim_day=1, sim_timestamp="Day 0001 10:05",
        payload=ContentNodePayload(body="no way that holds up next week", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=2, replies_count=0), status="active",
    )
    vd_root = ContentNode(
        id="vd_r", project_id=p_ok.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id=None, root_id="vd_r", node_type="thread", author_id="u2", tick_id=t_ok.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:01",
        payload=ContentNodePayload(title="Ch 1 thoughts", body="Loved the pacing in the second half.", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=8, replies_count=3), status="active",
    )
    vd_c1 = ContentNode(
        id="vd_c1", project_id=p_ok.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id="vd_r", root_id="vd_r", node_type="reply", author_id="u3", tick_id=t_ok.id,
        stage="wave_2a", sim_day=1, sim_timestamp="Day 0001 10:10",
        payload=ContentNodePayload(body="Same, that kitchen scene hit hard.", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=4, replies_count=1), status="active",
    )
    vd_c2 = ContentNode(
        id="vd_c2", project_id=p_ok.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id="vd_c1", root_id="vd_r", node_type="reply", author_id="u4", tick_id=t_ok.id,
        stage="wave_2b", sim_day=1, sim_timestamp="Day 0001 10:15",
        payload=ContentNodePayload(body="Totally disagreed at first tbh.", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=2, replies_count=1), status="active",
    )
    vd_c3 = ContentNode(
        id="vd_c3", project_id=p_ok.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id="vd_c2", root_id="vd_r", node_type="reply", author_id="u5", tick_id=t_ok.id,
        stage="wave_2b", sim_day=1, sim_timestamp="Day 0001 10:20",
        payload=ContentNodePayload(body="Fair enough, see how Ch 2 plays it.", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=1, replies_count=0), status="active",
    )
    db_ok.insert_content_nodes([pw_root, pw_rep, vd_root, vd_c1, vd_c2, vd_c3])
    assert audit_quality(good_db_path, p_ok.id) == 0

    # 2. Dead-Internet DB (semicolons, 'Honestly,' openers, zero short posts) fails
    bad_db_path = tmp_path / "bad_audit.db"
    db_bad = Database(bad_db_path)
    db_bad.init_schema()
    p_bad = db_bad.create_project("Bad Story", "original", "obscure")
    pw_sp_b = next(s for s in db_bad.list_spaces(p_bad.id) if s.platform_id == "pwitter")
    u_b = _make_user(p_bad.id, "ub0", "bot_0", active_spaces=[pw_sp_b.space_id])
    db_bad.insert_users([u_b])
    t_bad = db_bad.create_tick(p_bad.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)
    bad_post = ContentNode(
        id="bad_1", project_id=p_bad.id, platform_id="pwitter", space_id=pw_sp_b.space_id,
        parent_id=None, root_id="bad_1", node_type="post", author_id="ub0", tick_id=t_bad.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(
            body="Honestly, this chapter demonstrates remarkable restraint; every single character choice reinforces the broader thematic tension cleanly.",
            tags=["ch1"],
        ),
        metrics=ContentNodeMetrics(likes=3, replies_count=0), status="active",
    )
    db_bad.insert_content_nodes([bad_post])
    assert audit_quality(bad_db_path, p_bad.id) == 1


def test_standout_cross_platform_filter_and_low_rate() -> None:
    from backend.core.engine import _is_standout_cross_platform_candidate

    base = ContentNode(
        id="n1", project_id="p1", platform_id="veddit", space_id="veddit:v/s",
        parent_id=None, root_id="n1", node_type="thread", author_id="u1", tick_id="t1",
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="T", body="B", tags=["x"]),
        metrics=ContentNodeMetrics(likes=2, replies_count=0), status="active",
    )
    assert _is_standout_cross_platform_candidate(base, median_engagement=4.0) is False
    assert _is_standout_cross_platform_candidate(
        base.model_copy(update={"status": "locked"}), median_engagement=10.0
    ) is True
    assert _is_standout_cross_platform_candidate(
        base.model_copy(update={"metrics": ContentNodeMetrics(likes=1, replies_count=5)}),
        median_engagement=10.0,
    ) is True
    assert _is_standout_cross_platform_candidate(
        base.model_copy(update={"metrics": ContentNodeMetrics(likes=15, replies_count=3)}),
        median_engagement=4.0,
    ) is True
    assert _is_standout_cross_platform_candidate(
        base.model_copy(update={"status": "removed", "metrics": ContentNodeMetrics(likes=99)}),
        median_engagement=2.0,
    ) is False
    assert _is_standout_cross_platform_candidate(
        base.model_copy(
            update={
                "payload": ContentNodePayload(title="Mega", body="B", is_megathread=True),
                "metrics": ContentNodeMetrics(likes=99),
            }
        ),
        median_engagement=2.0,
    ) is False


def test_visibility_and_chapter_scaled_fanwork_rarity() -> None:
    from backend.agents.generator import sample_node_type_for_wave

    cart_pw = get_registry().get("pwitter")
    plain = _make_user("p1", "u1", "plain_1", active_spaces=["pwitter:global"])
    rng = random.Random(55)
    n = 1000
    obs_ch1 = sum(
        1
        for _ in range(n)
        if sample_node_type_for_wave(plain, cart_pw, "wave_1b", visibility=0.08, chapter_num=1, rng=rng)
        == "fanwork"
    )
    niche_ch1 = sum(
        1
        for _ in range(n)
        if sample_node_type_for_wave(plain, cart_pw, "wave_1b", visibility=0.22, chapter_num=1, rng=rng)
        == "fanwork"
    )
    breakout_ch5 = sum(
        1
        for _ in range(n)
        if sample_node_type_for_wave(plain, cart_pw, "wave_1b", visibility=0.75, chapter_num=5, rng=rng)
        == "fanwork"
    )
    assert obs_ch1 / n <= 0.03
    assert niche_ch1 / n <= 0.03
    assert breakout_ch5 / n >= 0.08
    assert breakout_ch5 > niche_ch1 * 4


def test_python_rolled_attach_media_rates_and_strict_enforcement() -> None:
    from backend.agents.broker import roll_attach_media

    cart_pw = get_registry().get("pwitter")
    cart_vd = get_registry().get("veddit")
    rng = random.Random(77)
    n = 1000

    assert all(roll_attach_media("fanwork", cart_pw, "personal_gut_reaction", rng=rng) for _ in range(50))
    pw_rate = sum(1 for _ in range(n) if roll_attach_media("post", cart_pw, "personal_gut_reaction", rng=rng)) / n
    vd_rate = sum(1 for _ in range(n) if roll_attach_media("reply", cart_vd, "personal_gut_reaction", rng=rng)) / n
    meme_rate = sum(1 for _ in range(n) if roll_attach_media("post", cart_pw, "community_and_meme_play", rng=rng)) / n

    assert 0.10 <= pw_rate <= 0.19
    assert 0.04 <= vd_rate <= 0.11
    assert 0.22 <= meme_rate <= 0.34


def test_hybrid_batched_crowd_density_knowledge_walls_and_prior_tick(tmp_path: Path) -> None:
    from backend.agents.broker import build_crowd_batch_prompt
    from backend.agents.generator import generate_crowd_batch_nodes

    class _CountingMockAdapter(_FullEngineMockAdapter):
        def __init__(self) -> None:
            super().__init__()
            self.crowd_calls = 0

        async def generate(self, **kwargs: Any) -> ProviderResponse:
            rm = kwargs.get("response_model")
            prompt = kwargs.get("prompt", "")
            if rm is not None and (
                rm.__name__ == "_CrowdBatchOutput"
                or (
                    rm.__name__ in ("_TimelineBurstOutput", "_NestedSubtreeOutput")
                    and "Stage: wave_2b" in prompt
                )
            ):
                self.crowd_calls += 1
            return await super().generate(**kwargs)

    # 1. compact -> 0 crowd calls
    db_c = Database(tmp_path / "compact.db")
    db_c.init_schema()
    p_c = db_c.create_project("Compact Story", "original", "niche")
    ad_c = _CountingMockAdapter()
    r_c = LLMRouter(
        LLMRouterConfig(crowd_density="compact", min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=ad_c,
    )
    eng_c = SimulationEngine(db_c, r_c, rng=random.Random(10))
    asyncio.run(eng_c.run_chapter_drop(p_c.id, title="Ch 1", raw_text="Chapter one prose."))
    assert ad_c.crowd_calls == 0

    # 2. bustling on mid project with 40 users across Ch 1 + Ch 2
    db_b = Database(tmp_path / "bustling.db")
    db_b.init_schema()
    p_b = db_b.create_project("Bustling Story", "original", "mid")
    spaces_b = db_b.list_spaces(p_b.id)
    sp_ids = [s.space_id for s in spaces_b]
    seed_u = [
        _make_user(p_b.id, f"bu_{i}", f"buser_{i}", last_chapter_read=1, active_spaces=sp_ids)
        for i in range(40)
    ]
    db_b.insert_users(seed_u)
    ad_b = _CountingMockAdapter()
    r_b = LLMRouter(
        LLMRouterConfig(
            crowd_density="bustling",
            max_cached_calls_per_tick=45,
            min_explicit_cache_tokens=1000,
            retry_base_delay_seconds=0.0,
        ),
        gemini_adapter=ad_b,
    )
    eng_b = SimulationEngine(db_b, r_b, rng=random.Random(20))
    t1 = asyncio.run(eng_b.run_chapter_drop(p_b.id, title="Ch 1", raw_text="Chapter one prose."))
    assert 1 <= ad_b.crowd_calls <= 5

    # Lock one Ch 1 root and leave a Ch 1 fanwork active so Ch 2 prior-tick crowd must respect status
    vd_sp = next(s for s in spaces_b if s.platform_id == "veddit")
    locked_root = ContentNode(
        id="locked_ch1", project_id=p_b.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id=None, root_id="locked_ch1", node_type="thread", author_id="bu_0", tick_id=t1.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="Locked", body="Locked thread", tags=["ch1"]),
        metrics=ContentNodeMetrics(likes=500), status="locked",
    )
    fw_ch1 = ContentNode(
        id="fw_ch1", project_id=p_b.id, platform_id="veddit", space_id=vd_sp.space_id,
        parent_id=None, root_id="fw_ch1", node_type="fanwork", author_id="bu_1", tick_id=t1.id,
        stage="wave_1b", sim_day=1, sim_timestamp="Day 0001 10:05",
        payload=ContentNodePayload(title="Fanart", body="Drew the harbor", media_desc="Ink sketch", tags=["art"]),
        metrics=ContentNodeMetrics(likes=120), status="active",
    )
    db_b.insert_content_nodes([locked_root, fw_ch1])

    crowd_before_ch2 = ad_b.crowd_calls
    t2 = asyncio.run(eng_b.run_chapter_drop(p_b.id, title="Ch 2", raw_text="Chapter two prose."))
    ch2_crowd_calls = ad_b.crowd_calls - crowd_before_ch2
    assert 2 <= ch2_crowd_calls <= 5

    t2_nodes = db_b.list_content_nodes(p_b.id, tick_id=t2.id)
    mega_t2 = next(n for n in t2_nodes if n.payload.is_megathread)
    mega_replies = [n for n in t2_nodes if n.root_id == mega_t2.id and n.id != mega_t2.id]
    assert len(mega_replies) >= 18
    # Locked prior-tick root must receive 0 replies
    assert not any(n.root_id == "locked_ch1" for n in t2_nodes)

    # 3. Direct unit check: hallucinated author_id rejected & disallowed media_desc stripped
    class _HallucinatingCrowdAdapter:
        async def generate(self, **kwargs: Any) -> ProviderResponse:
            return ProviderResponse(
                text=json.dumps(
                    {
                        "replies": [
                            {"author_id": "bu_0", "body": "Valid reply", "media_desc": "Should be stripped", "tags": ["a"]},
                            {"author_id": "bu_0", "body": "Duplicate author", "media_desc": None, "tags": ["a"]},
                            {"author_id": "ghost_999", "body": "Hallucinated user", "media_desc": None, "tags": ["a"]},
                        ]
                    }
                )
            )

        async def count_tokens(self, **kwargs: Any) -> int:
            return 100

        async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
            return "c1", 100

        async def delete_cache(self, cache_id: str) -> None:
            return None

    spec = build_crowd_batch_prompt(
        db=db_b,
        project=p_b,
        target_node=fw_ch1,
        root_node=fw_ch1,
        cartridge=get_registry().get("veddit"),
        space=vd_sp,
        users=[seed_u[0], seed_u[1]],
        cache_handle=None,
        allow_discourse_model=True,
        zeitgeist=ZeitgeistState(),
        current_chapter_num=2,
        rng=random.Random(1),
    )
    spec.attach_media_by_user["bu_0"] = False
    r_hal = LLMRouter(LLMRouterConfig(), gemini_adapter=_HallucinatingCrowdAdapter())
    out = asyncio.run(
        generate_crowd_batch_nodes(
            r_hal,
            [spec],
            tick_id=t2.id,
            stage="wave_2b",
            sim_day=2,
            timestamps_by_batch=[["Day 0002 12:00", "Day 0002 12:02"]],
        )
    )
    assert len(out) == 1
    assert out[0].author_id == "bu_0"
    assert out[0].payload.media_desc is None
