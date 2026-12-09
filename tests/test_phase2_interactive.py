from __future__ import annotations

import asyncio
import random
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.agents.broker import (
    build_agent_prompt,
    compute_momentary_register,
    resolve_story_access,
)
from backend.agents.llm_router import LLMRouter, LLMRouterConfig
from backend.core.db import Database
from backend.core.dynamics import (
    compute_human_post_metrics,
    compute_target_count_updates,
    compute_time_skip_decay,
)
from backend.core.engine import SimulationEngine, TickExecutionError
from backend.core.models import (
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    ReadingState,
    User,
    UserTemperament,
    ZeitgeistState,
)
from backend.main import create_app
from backend.platforms.registry import get_registry
from tests.test_engine import _FullEngineMockAdapter


def _make_sim_user(
    project_id: str,
    uid: str,
    handle: str,
    *,
    reputation: float = 4.0,
    reading_status: str = "caught_up",
    last_chapter_read: int = 1,
    active_spaces: list[str],
    is_dormant: bool = False,
) -> User:
    return User(
        id=uid,
        project_id=project_id,
        handle=handle,
        display_name=handle.title(),
        account_role="sim",
        joined_chapter=1,
        joined_sim_day=1,
        is_dormant=is_dormant,
        is_mod_spaces=[],
        reputation_score=reputation,
        activity_drive=0.7,
        identity_anchor=f"Reader {handle}",
        style_fingerprint="casual direct",
        temperament=UserTemperament(
            irony_shield=0.4, friction=0.5, stubbornness=0.5, effort=0.5
        ),
        reading_state=ReadingState(
            status=reading_status,  # type: ignore[arg-type]
            last_chapter_read=last_chapter_read,
            attention=0.7,
        ),
        current_lenses=["pacing"],
        personal_history=[],
        active_platforms=["pwitter", "veddit"],
        active_spaces=active_spaces,
    )


def test_time_skip_decay_lazy_cache_guardrail_and_crash_resume(tmp_path: Path) -> None:
    db = Database(tmp_path / "ts.db")
    db.init_schema()
    proj = db.create_project("Hiatus Story", "original", "mid")
    spaces = db.list_spaces(proj.id)
    space_ids = [s.space_id for s in spaces]

    # Seed 2 chapters so behind checkpoint K=1 is valid
    db.insert_chapter(proj.id, 1, "Ch 1", "word " * 1500, published_sim_day=1)
    db.insert_chapter(proj.id, 2, "Ch 2", "word " * 1500, published_sim_day=2)
    db.update_project_chapter_state(proj.id, sim_day=2, last_chapter_num=2, last_chapter_sim_day=2)

    # Only 1 caught_up user and 1 behind user -> both < 2 above min_explicit_cache_tokens=500!
    u1 = _make_sim_user(
        proj.id, "u1", "caught_one", reputation=6.0, reading_status="caught_up", last_chapter_read=2, active_spaces=space_ids
    )
    u2 = _make_sim_user(
        proj.id, "u2", "behind_one", reputation=4.0, reading_status="behind", last_chapter_read=1, active_spaces=space_ids
    )
    db.insert_users([u1, u2])

    adapter = _FullEngineMockAdapter()
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=500, retry_base_delay_seconds=0.0),
        gemini_adapter=adapter,
    )
    engine = SimulationEngine(db, router, rng=random.Random(7))

    tick = asyncio.run(engine.run_time_skip(proj.id, delta_days=14))
    assert tick.tick_type == "time_skip"
    assert tick.status == "completed"
    assert tick.last_completed_stage == "aftermath"
    assert tick.start_sim_day == 2
    assert tick.sim_day == 16
    assert tick.clock_advanced is True

    updated_proj = db.get_project(proj.id)
    assert updated_proj is not None
    assert updated_proj.sim_day == 16
    # Visibility decayed over 14-day gap (unless a catalyst bumped it slightly, still bounded)
    assert 0.02 <= updated_proj.dynamics.visibility <= 0.98
    # Reputation decayed for sim users
    u1_after = db.get_user(proj.id, "u1")
    assert u1_after is not None and u1_after.reputation_score < 6.0
    # Cache lifecycle clean (created == evicted)
    cs = tick.metadata.cache_stats
    assert cs.get("explicit_caches_created", 0) == cs.get("explicit_caches_evicted", 0)

    # Verify symmetric clock_advanced on crash + resume:
    # Create a failed time_skip tick stuck at 'time_skip_decay' and resume it
    failed_tick = db.create_tick(
        proj.id,
        "time_skip",
        start_sim_day=16,
        sim_day=23,
        clock_advanced=False,
        metadata=tick.metadata.model_copy(update={"cache_stats": {"delta_days": 7}}),
    )
    db.fail_tick(failed_tick.id, "simulated crash")
    assert db.get_project(proj.id).sim_day == 16  # clock NOT prematurely jumped!

    resumed = asyncio.run(engine.resume_tick(failed_tick.id))
    assert resumed.status == "completed"
    assert resumed.last_completed_stage == "aftermath"
    assert resumed.clock_advanced is True
    assert db.get_project(proj.id).sim_day == 23


def test_human_author_vs_burner_isolation_and_target_counts(tmp_path: Path) -> None:
    db = Database(tmp_path / "human.db")
    db.init_schema()
    proj = db.create_project("Human Story", "original", "mid")
    spaces = db.list_spaces(proj.id)
    pw_space = next(s for s in spaces if s.platform_id == "pwitter")
    vd_space = next(s for s in spaces if s.platform_id == "veddit")
    registry = get_registry()
    cartridges = {c.platform_id: c for c in registry.list_all()}

    author = db.get_human_author(proj.id)
    burner = db.create_burner_account(proj.id, handle="@secret_alt", display_name="Just A Fan")
    assert burner.handle == "secret_alt"
    assert burner.account_role == "human_burner"
    assert burner.temperament is None
    assert burner.reading_state is None

    # Duplicate handle rejected
    with pytest.raises(ValueError):
        db.create_burner_account(proj.id, handle="secret_alt")

    # Clout isolation in dynamics.py
    sample_node = ContentNode(
        id="hn1",
        project_id=proj.id,
        platform_id="pwitter",
        space_id=pw_space.space_id,
        parent_id=None,
        root_id="hn1",
        node_type="post",
        author_id=author.id,
        tick_id="t0",
        stage="human_post",
        sim_day=1,
        sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(body="Hello everyone", tags=["community"]),
        metrics=ContentNodeMetrics(),
        status="active",
    )
    m_author = compute_human_post_metrics(
        sample_node,
        author_role="human_author",
        dynamics=proj.dynamics,
        cartridge=cartridges["pwitter"],
        rng=random.Random(42),
    )
    m_burner = compute_human_post_metrics(
        sample_node.model_copy(update={"author_id": burner.id}),
        author_role="human_burner",
        dynamics=proj.dynamics,
        cartridge=cartridges["pwitter"],
        rng=random.Random(42),
    )
    assert m_author.views > m_burner.views
    assert m_author.likes > m_burner.likes

    # Prompt isolation in broker.py
    sim_u = _make_sim_user(
        proj.id, "s1", "reader_one", active_spaces=[pw_space.space_id, vd_space.space_id]
    )
    db.insert_user(sim_u)
    roles_map = {author.id: "human_author", burner.id: "human_burner", sim_u.id: "sim"}
    access = resolve_story_access(
        sim_u,
        current_chapter_num=1,
        wave_stage="reactive_wave",
        full_story_cache=None,
        checkpoint_cache=None,
        checkpoint_k=None,
        latest_chapter=None,
        project=proj,
        force_detached=True,
    )
    reg = compute_momentary_register(sim_u, cartridges["pwitter"], rng=random.Random(1))

    prompt_author = build_agent_prompt(
        db=db,
        project=proj,
        user=sim_u,
        cartridge=cartridges["pwitter"],
        space=pw_space,
        node_type="quote",
        wave_stage="reactive_wave",
        current_chapter_num=1,
        current_sim_day=1,
        current_tick_id="t1",
        zeitgeist=ZeitgeistState(),
        story_access=access,
        register=reg,
        quoted_node=sample_node,
        author_roles_by_id=roles_map,  # type: ignore[arg-type]
    )
    assert "OFFICIAL AUTHOR" in prompt_author.prompt

    prompt_burner = build_agent_prompt(
        db=db,
        project=proj,
        user=sim_u,
        cartridge=cartridges["pwitter"],
        space=pw_space,
        node_type="quote",
        wave_stage="reactive_wave",
        current_chapter_num=1,
        current_sim_day=1,
        current_tick_id="t1",
        zeitgeist=ZeitgeistState(),
        story_access=access,
        register=reg,
        quoted_node=sample_node.model_copy(update={"author_id": burner.id}),
        author_roles_by_id=roles_map,  # type: ignore[arg-type]
    )
    assert "OFFICIAL AUTHOR" not in prompt_burner.prompt
    assert "burner" not in prompt_burner.prompt.lower()

    # Target count updates: subtree on veddit, direct + supports_quotes on pwitter
    vd_root = sample_node.model_copy(
        update={
            "id": "vroot",
            "platform_id": "veddit",
            "space_id": vd_space.space_id,
            "root_id": "vroot",
            "node_type": "thread",
            "payload": ContentNodePayload(title="Root", body="Body", tags=["t"]),
            "metrics": ContentNodeMetrics(likes=5, replies_count=1, quotes_count=None),
        }
    )
    vd_child = vd_root.model_copy(
        update={
            "id": "vchild",
            "parent_id": "vroot",
            "node_type": "reply",
            "payload": ContentNodePayload(body="Child", tags=["t"]),
            "metrics": ContentNodeMetrics(likes=2, replies_count=0, quotes_count=None),
        }
    )
    vd_grandchild = vd_child.model_copy(
        update={"id": "vgc", "parent_id": "vchild"}
    )
    pw_quote_of_veddit = sample_node.model_copy(
        update={
            "id": "pq1",
            "root_id": "pq1",
            "node_type": "quote",
            "payload": ContentNodePayload(
                body="Look at this thread", tags=["t"], quoted_node_id="vroot", quoted_platform_id="veddit"
            ),
        }
    )
    updates = compute_target_count_updates(
        [vd_grandchild, pw_quote_of_veddit],
        {"vroot": vd_root, "vchild": vd_child},
        cartridges,
    )
    assert updates["vchild"].replies_count == 1
    assert updates["vroot"].replies_count == 2  # subtree mode incremented root too
    assert updates["vroot"].quotes_count is None  # veddit supports_quotes == False


def test_human_intervention_coalescing_safeguards_and_api_settings(tmp_path: Path) -> None:
    db_path = tmp_path / "api_p2m2.db"
    router = LLMRouter(
        LLMRouterConfig(
            gemini_api_key="secret-gemini-key-123",
            min_explicit_cache_tokens=1000,
            retry_base_delay_seconds=0.0,
        ),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_path, router=router)
    client = TestClient(app)

    # Masked GET /api/settings + PUT /api/settings
    s_get = client.get("/api/settings")
    assert s_get.status_code == 200
    s_data = s_get.json()
    assert s_data["has_gemini_key"] is True
    assert s_data["has_openai_key"] is False
    assert "secret-gemini-key-123" not in s_get.text

    s_put = client.put(
        "/api/settings",
        json={
            "discourse_model": "openai/local-model",
            "max_cached_calls_per_tick": 25,
            "openai_api_key": "sk-secret-openai-999",
        },
    )
    assert s_put.status_code == 200
    s_updated = s_put.json()
    assert s_updated["discourse_model"] == "openai/local-model"
    assert s_updated["max_cached_calls_per_tick"] == 25
    assert s_updated["has_openai_key"] is True
    assert "sk-secret-openai-999" not in s_put.text

    # Create project + drop Ch 1 so sim cast exists
    proj_resp = client.post(
        "/api/projects",
        json={"title": "Interactive Story", "work_type": "original", "scale_preset": "niche"},
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    drop_resp = client.post(
        f"/api/projects/{project_id}/chapters",
        json={"title": "Chapter 1", "raw_text": "The gate opened at dusk."},
    )
    assert drop_resp.status_code == 201
    day_before = drop_resp.json()["project"]["sim_day"]

    # Create burner via API
    b_resp = client.post(
        f"/api/projects/{project_id}/burners",
        json={"handle": "incognito_reader", "display_name": "Incognito"},
    )
    assert b_resp.status_code == 201
    burner_id = b_resp.json()["id"]

    # Safeguard #2: GET /api/projects/{id} includes human_accounts & pending_aftermath_count
    detail = client.get(f"/api/projects/{project_id}").json()
    roles = {u["account_role"] for u in detail["human_accounts"]}
    assert roles == {"human_author", "human_burner"}
    assert detail["pending_aftermath_count"] == 0

    author_id = next(u["id"] for u in detail["human_accounts"] if u["account_role"] == "human_author")
    pw_space_id = next(s["space_id"] for s in detail["spaces"] if s["platform_id"] == "pwitter")
    vd_space_id = next(s["space_id"] for s in detail["spaces"] if s["platform_id"] == "veddit")

    # Safeguard #1: author_post strictly rejected for human_burner
    bad_burner = client.post(
        f"/api/projects/{project_id}/interventions",
        json={
            "author_id": burner_id,
            "platform_id": "veddit",
            "space_id": vd_space_id,
            "node_type": "author_post",
            "title": "Announcement",
            "body": "Trying to spoof official author_post",
        },
    )
    assert bad_burner.status_code == 400

    # author_post on veddit requires title (titled_node_types non-empty)
    missing_title = client.post(
        f"/api/projects/{project_id}/interventions",
        json={
            "author_id": author_id,
            "platform_id": "veddit",
            "space_id": vd_space_id,
            "node_type": "author_post",
            "body": "Missing title on forum",
        },
    )
    assert missing_title.status_code == 400

    # 1st human intervention (author_post on veddit with title) -> throttled (aftermath_pending=True)
    i1 = client.post(
        f"/api/projects/{project_id}/interventions",
        json={
            "author_id": author_id,
            "platform_id": "veddit",
            "space_id": vd_space_id,
            "node_type": "author_post",
            "title": "Quick Q&A",
            "body": "Thanks for reading Chapter 1!",
        },
    )
    assert i1.status_code == 201
    t1 = i1.json()["tick"]
    assert t1["status"] == "completed"
    assert t1["last_completed_stage"] == "reactive_wave"
    assert t1["metadata"]["aftermath_pending"] is True
    assert i1.json()["pending_aftermath_count"] == 1

    # 2nd human intervention (burner post on pwitter) -> still throttled (pending=2), sim_day unchanged
    i2 = client.post(
        f"/api/projects/{project_id}/interventions",
        json={
            "author_id": burner_id,
            "platform_id": "pwitter",
            "space_id": pw_space_id,
            "node_type": "post",
            "body": "Honestly the ending of chapter 1 caught me off guard.",
        },
    )
    assert i2.status_code == 201
    assert i2.json()["pending_aftermath_count"] == 2
    detail_mid = client.get(f"/api/projects/{project_id}").json()
    assert detail_mid["project"]["sim_day"] == day_before
    assert detail_mid["pending_aftermath_count"] == 2

    # Explicit consolidation advances latest pending human_intervention tick to 'aftermath'
    cons = client.post(f"/api/projects/{project_id}/consolidate")
    assert cons.status_code == 200
    cons_data = cons.json()
    assert cons_data["consolidated"] is True
    assert cons_data["tick"]["last_completed_stage"] == "aftermath"
    assert cons_data["tick"]["tick_type"] == "human_intervention"
    assert cons_data["pending_aftermath_count"] == 0

    # Time skip via API advances sim_day
    ts_resp = client.post(
        f"/api/projects/{project_id}/time-skip",
        json={"delta_days": 7},
    )
    assert ts_resp.status_code == 200
    assert ts_resp.json()["project"]["sim_day"] == day_before + 7


def test_time_skip_soft_decay_floor_and_budget_scaling() -> None:
    from backend.core.dynamics import compute_time_skip_budget
    from backend.core.models import ProjectDynamics

    dyn = ProjectDynamics(
        visibility=0.32, stickiness=0.65, volatility=0.50, mood_inertia=0.50, active_reader_est=800
    )
    # Soft visibility floor derived purely from stickiness (0.03 + 0.14 * 0.65^1.5 ~= 0.103)
    res_30 = compute_time_skip_decay(
        dyn, [], delta_days=30, current_chapter_num=3, days_since_last_chapter=30,
        rng=random.Random(1),
    )
    res_90 = compute_time_skip_decay(
        dyn, [], delta_days=90, current_chapter_num=3, days_since_last_chapter=90,
        rng=random.Random(1),
    )
    assert res_30.dynamics.visibility >= 0.10
    assert res_90.dynamics.visibility >= 0.10

    # Budget scales cleanly with delta_days, varies organically across seeds, and stays under cap
    b_1d = compute_time_skip_budget(
        dyn, delta_days=1, active_sim_count=20, max_cached_calls=40, rng=random.Random(7)
    )
    b_7d = compute_time_skip_budget(
        dyn, delta_days=7, active_sim_count=20, max_cached_calls=40, rng=random.Random(7)
    )
    b_30d = compute_time_skip_budget(
        dyn, delta_days=30, active_sim_count=20, max_cached_calls=40, rng=random.Random(7)
    )
    assert 3 <= b_1d.total_nodes <= 8
    assert 10 <= b_7d.total_nodes <= 20
    assert 15 <= b_30d.total_nodes <= 28
    assert b_1d.total_nodes < b_7d.total_nodes < b_30d.total_nodes
    assert b_30d.total_nodes <= 34
    assert b_30d.round_1_count >= 1 and b_30d.round_2_count >= 1

    samples_30d = {
        compute_time_skip_budget(
            dyn, delta_days=30, active_sim_count=20, max_cached_calls=40, rng=random.Random(seed)
        ).total_nodes
        for seed in range(20)
    }
    assert len(samples_30d) >= 3


def test_time_skip_multiday_spread_and_two_round_hiatus_replies(tmp_path: Path) -> None:
    db = Database(tmp_path / "ts_spread.db")
    db.init_schema()
    proj = db.create_project("Long Hiatus Serial", "original", "niche")
    spaces = db.list_spaces(proj.id)
    space_ids = [s.space_id for s in spaces]

    db.insert_chapter(proj.id, 1, "Ch 1", "Opening prose. " * 200, published_sim_day=1)
    db.update_project_chapter_state(proj.id, sim_day=1, last_chapter_num=1, last_chapter_sim_day=1)

    users = [
        _make_sim_user(
            proj.id, f"u{i}", f"reader_{i}", reputation=4.0 + i * 0.2,
            reading_status="caught_up", last_chapter_read=1, active_spaces=space_ids,
        )
        for i in range(16)
    ]
    db.insert_users(users)

    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=50000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    engine = SimulationEngine(db, router, rng=random.Random(101))

    t_1d = asyncio.run(engine.run_time_skip(proj.id, delta_days=1))
    nodes_1d = db.list_content_nodes(proj.id, tick_id=t_1d.id)

    t_30d = asyncio.run(engine.run_time_skip(proj.id, delta_days=30))
    nodes_30d = db.list_content_nodes(proj.id, tick_id=t_30d.id)

    # +30d produces substantially more nodes than +1d
    assert len(nodes_30d) > len(nodes_1d) * 2
    assert all(n.stage == "time_skip_wave" for n in nodes_30d)

    # Multi-day spread strictly within [start_sim_day + 1, tick.sim_day]
    days_30d = {n.sim_day for n in nodes_30d}
    assert len(days_30d) >= 3
    assert all(t_30d.start_sim_day + 1 <= n.sim_day <= t_30d.sim_day for n in nodes_30d)

    # Strictly unique timestamps across the entire time_skip_wave
    timestamps_30d = [n.sim_timestamp for n in nodes_30d]
    assert len(timestamps_30d) == len(set(timestamps_30d))

    # Round 2 replies/quotes exist targeting Round 1 hiatus roots, strictly after parent
    by_id = {n.id: n for n in nodes_30d}
    in_tick_interactions = []
    for n in nodes_30d:
        target_id = n.parent_id if n.parent_id in by_id else (
            n.payload.quoted_node_id if n.payload.quoted_node_id in by_id else None
        )
        if target_id is not None:
            target = by_id[target_id]
            in_tick_interactions.append((n, target))
            assert n.author_id != target.author_id
            assert (n.sim_day, n.sim_timestamp) > (target.sim_day, target.sim_timestamp)

    assert len(in_tick_interactions) >= 4


def test_time_skip_overhaul_latecomers_multi_root_revival_and_bursts(tmp_path: Path) -> None:
    from backend.core.models import ReceiptRef

    db = Database(tmp_path / "ts_overhaul.db")
    db.init_schema()
    proj = db.create_project("Hiatus Overhaul Story", "original", "niche")
    spaces = db.list_spaces(proj.id)
    space_ids = [s.space_id for s in spaces]
    pw_sp = next(s for s in spaces if s.platform_id == "pwitter")
    vd_sp = next(s for s in spaces if s.platform_id == "veddit")

    db.insert_chapter(proj.id, 1, "Ch 1", "word " * 150, published_sim_day=1)
    db.insert_chapter(proj.id, 2, "Ch 2", "word " * 150, published_sim_day=4)
    db.update_project_chapter_state(proj.id, sim_day=4, last_chapter_num=2, last_chapter_sim_day=4)

    users = [
        _make_sim_user(
            proj.id,
            f"u{i}",
            f"reader_{i}",
            reading_status="caught_up",
            last_chapter_read=2,
            active_spaces=space_ids,
        )
        for i in range(16)
    ]
    db.insert_users(users)

    t1 = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)
    t2 = db.create_tick(proj.id, "chapter_drop", start_sim_day=4, sim_day=5, chapter_num=2)
    prior_roots = [
        ContentNode(
            id=f"old_vd_{i}",
            project_id=proj.id,
            platform_id="veddit",
            space_id=vd_sp.space_id,
            parent_id=None,
            root_id=f"old_vd_{i}",
            node_type="fanwork" if i == 1 else "thread",
            author_id=users[i].id,
            tick_id=t1.id if i < 2 else t2.id,
            stage="wave_1b",
            sim_day=1 if i < 2 else 4,
            sim_timestamp=f"Day 000{1 if i < 2 else 4} 10:0{i}",
            payload=ContentNodePayload(
                title=f"Old thread {i}",
                body=f"Prior discussion body {i}.",
                tags=["theory"],
            ),
            metrics=ContentNodeMetrics(likes=25 + i * 5, replies_count=3),
            status="active",
        )
        for i in range(4)
    ] + [
        ContentNode(
            id=f"old_pw_{i}",
            project_id=proj.id,
            platform_id="pwitter",
            space_id=pw_sp.space_id,
            parent_id=None,
            root_id=f"old_pw_{i}",
            node_type="post",
            author_id=users[4 + i].id,
            tick_id=t1.id if i == 0 else t2.id,
            stage="wave_1b",
            sim_day=1 if i == 0 else 4,
            sim_timestamp=f"Day 000{1 if i == 0 else 4} 11:0{i}",
            payload=ContentNodePayload(body=f"Prior microblog take {i}.", tags=["ch2"]),
            metrics=ContentNodeMetrics(likes=40 + i * 10, replies_count=2),
            status="active",
        )
        for i in range(2)
    ]
    db.insert_content_nodes(prior_roots)
    db.upsert_zeitgeist(
        proj.id,
        4,
        ZeitgeistState(
            active_predictions=[
                ReceiptRef(
                    node_id="old_vd_0",
                    author_handle=users[0].handle,
                    chapter_num=1,
                    note="Bold prediction",
                )
            ]
        ),
    )

    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=50000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    engine = SimulationEngine(db, router, rng=random.Random(77))
    tick = asyncio.run(engine.run_time_skip(proj.id, delta_days=7))

    late_ids = tick.metadata.cache_stats.get("latecomer_user_ids", [])
    assert len(late_ids) >= 1
    for lid in late_ids:
        lu = db.get_user(proj.id, lid)
        assert lu is not None
        assert lu.joined_sim_day > tick.start_sim_day
        assert lu.reading_state is not None
        lu.reading_state.validate_against_chapter(2)

    ts_nodes = db.list_content_nodes(proj.id, tick_id=tick.id)
    prior_root_ids = {r.id for r in prior_roots}
    revived_roots = {
        n.root_id for n in ts_nodes if n.root_id in prior_root_ids
    } | {
        n.payload.quoted_node_id
        for n in ts_nodes
        if n.payload.quoted_node_id in prior_root_ids
    }
    fresh_roots = [
        n for n in ts_nodes if n.parent_id is None and n.payload.quoted_node_id is None
    ]
    assert len(revived_roots) >= 2
    assert len(fresh_roots) >= 1
    assert len({n.sim_day for n in ts_nodes}) >= 3
    cs = tick.metadata.cache_stats
    assert cs.get("explicit_caches_created", 0) == cs.get("explicit_caches_evicted", 0)


def test_time_skip_wave_zero_backward_in_time_quotes_or_replies(tmp_path: Path) -> None:
    """Regression test: no reply or quote in time_skip_wave (including timeline bursts) may precede its target."""
    import json
    import re

    db = Database(tmp_path / "ts_causality.db")
    db.init_schema()
    proj = db.create_project("Causality Story", "original", "niche")
    spaces = db.list_spaces(proj.id)
    space_ids = [s.space_id for s in spaces]
    db.insert_chapter(proj.id, 1, "Ch 1", "word " * 120, published_sim_day=1)
    db.insert_chapter(proj.id, 2, "Ch 2", "word " * 120, published_sim_day=4)
    db.update_project_chapter_state(proj.id, sim_day=4, last_chapter_num=2, last_chapter_sim_day=4)

    users = [
        _make_sim_user(
            proj.id, f"u{i}", f"reader_{i}", reading_status="caught_up",
            last_chapter_read=2, active_spaces=space_ids,
        )
        for i in range(14)
    ]
    db.insert_users(users)

    class _LateQuoteAdapter(_FullEngineMockAdapter):
        async def generate(self, **kwargs: Any) -> Any:
            rm = kwargs.get("response_model")
            prompt = kwargs.get("prompt", "")
            if rm is not None and rm.__name__ == "_TimelineBurstOutput":
                # Force burst items to quote the LAST seed ref (often a late-day Round 1 post) + chain quotes
                slots = re.findall(r"slot=(p\d+)\s*\|\s*author_id=([^\s|]+)", prompt)
                seed_refs = re.findall(r"ref=(e\d+)\s*\|", prompt)
                last_seed = seed_refs[-1] if seed_refs else None
                items = []
                for idx, (sref, uid) in enumerate(slots):
                    if idx == 0 and last_seed:
                        items.append({
                            "item_ref": sref,
                            "author_id": uid,
                            "node_type": "quote",
                            "target_ref": last_seed,
                            "body": "Quoting the late-day seed post.",
                            "tags": ["hiatus"],
                        })
                    elif idx == 1 and slots:
                        items.append({
                            "item_ref": sref,
                            "author_id": uid,
                            "node_type": "quote",
                            "target_ref": slots[0][0],
                            "body": "Quoting the first quote in the burst.",
                            "tags": ["hiatus"],
                        })
                    else:
                        items.append({
                            "item_ref": sref,
                            "author_id": uid,
                            "node_type": "post",
                            "target_ref": None,
                            "body": f"Hiatus post {idx}.",
                            "tags": ["hiatus"],
                        })
                return ProviderResponse(text=json.dumps({"items": items}))
            return await super().generate(**kwargs)

    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=50000, retry_base_delay_seconds=0.0),
        gemini_adapter=_LateQuoteAdapter(),
    )
    engine = SimulationEngine(db, router, rng=random.Random(77))
    tick = asyncio.run(engine.run_time_skip(proj.id, delta_days=7))
    assert tick.status == "completed"

    all_nodes = db.list_content_nodes(proj.id)
    by_id = {n.id: n for n in all_nodes}
    ts_nodes = [n for n in all_nodes if n.tick_id == tick.id]
    assert ts_nodes

    # Strictly unique timestamps
    ts_list = [n.sim_timestamp for n in ts_nodes]
    assert len(ts_list) == len(set(ts_list))

    # Zero backward-in-time replies or quotes
    checked_links = 0
    for n in ts_nodes:
        for ref_id in (n.parent_id, n.payload.quoted_node_id):
            if ref_id and ref_id in by_id:
                target = by_id[ref_id]
                checked_links += 1
                assert (n.sim_day, n.sim_timestamp) > (target.sim_day, target.sim_timestamp), (
                    f"Time-travel link: {n.sim_timestamp} -> target {target.sim_timestamp}"
                )
    assert checked_links >= 2
