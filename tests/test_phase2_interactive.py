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
