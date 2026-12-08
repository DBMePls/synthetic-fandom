from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from backend.agents.aftermath import run_aftermath
from backend.agents.broker import (
    build_agent_prompt,
    build_eras_context,
    build_relationships_context,
    compute_momentary_register,
    resolve_story_access,
    select_feed_candidates,
)
from backend.agents.llm_router import LLMRouter, LLMRouterConfig, ProviderResponse
from backend.core.db import Database
from backend.core.dynamics import (
    assign_space_moderators,
    compute_pass2_metrics,
    compute_thread_friction,
    evaluate_moderation_candidates,
    select_known_figures,
)
from backend.core.engine import SimulationEngine
from backend.core.models import (
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    FandomEra,
    KnownFigure,
    ReadingState,
    Space,
    User,
    UserRelationship,
    UserTemperament,
    ZeitgeistState,
)
from backend.main import create_app
from backend.platforms.registry import get_registry
from tests.test_engine import _FullEngineMockAdapter


class _StubProvider:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def generate(self, **kwargs: Any) -> ProviderResponse:
        return self._handler(kwargs)

    async def create_cache(self, **kwargs: Any) -> str:
        return "cache-p2-stub"

    async def delete_cache(self, cache_id: str) -> None:
        return None


def _make_sim_user(
    project_id: str,
    uid: str,
    handle: str,
    *,
    reputation: float = 1.0,
    friction: float = 0.5,
    activity_drive: float = 0.6,
    joined_chapter: int = 1,
    reading_status: str = "caught_up",
    last_chapter_read: int = 1,
    active_platforms: list[str] | None = None,
    active_spaces: list[str] | None = None,
    is_mod_spaces: list[str] | None = None,
    is_dormant: bool = False,
) -> User:
    return User(
        id=uid,
        project_id=project_id,
        handle=handle,
        display_name=handle.title(),
        account_role="sim",
        joined_chapter=joined_chapter,
        joined_sim_day=1,
        is_dormant=is_dormant,
        is_mod_spaces=is_mod_spaces or [],
        reputation_score=reputation,
        activity_drive=activity_drive,
        identity_anchor=f"Reader {handle}",
        style_fingerprint="direct casual prose",
        temperament=UserTemperament(
            irony_shield=0.4,
            friction=friction,
            stubbornness=0.5,
            effort=0.5,
        ),
        reading_state=ReadingState(
            status=reading_status,  # type: ignore[arg-type]
            last_chapter_read=last_chapter_read,
            attention=0.7,
        ),
        current_lenses=["pacing"],
        personal_history=[],
        active_platforms=active_platforms or ["pwitter", "veddit"],
        active_spaces=active_spaces or ["pwitter_main", "veddit_demo"],
    )


def test_known_figures_selection_and_space_moderators(tmp_path: Path) -> None:
    db = Database(tmp_path / "p2.db")
    db.init_schema()
    proj = db.create_project("Demo Story", "original", "mid")
    spaces = db.list_spaces(proj.id)
    veddit_space = next(s for s in spaces if s.platform_id == "veddit")
    registry = get_registry()
    cartridges = {c.platform_id: c for c in registry.list_all()}

    u1 = _make_sim_user(
        proj.id, "u1", "alpha", reputation=5.0, friction=0.3, active_spaces=[veddit_space.space_id]
    )
    u2 = _make_sim_user(
        proj.id, "u2", "beta", reputation=3.2, friction=0.4, active_spaces=[veddit_space.space_id]
    )
    u3 = _make_sim_user(
        proj.id, "u3", "gamma", reputation=8.0, is_dormant=True, active_spaces=[veddit_space.space_id]
    )
    u4 = _make_sim_user(
        proj.id, "u4", "delta", reputation=0.5, active_spaces=[veddit_space.space_id]
    )

    kfs = select_known_figures([u1, u2, u3, u4], top_k=5, min_reputation=1.5)
    assert [k.user_id for k in kfs] == ["u1", "u2"]

    mod_changes = assign_space_moderators([u1, u2, u3, u4], spaces, cartridges, mods_per_space=2)
    assert veddit_space.space_id in mod_changes["u1"]
    assert veddit_space.space_id in mod_changes["u2"]
    assert "u3" not in mod_changes  # dormant excluded


def test_eras_behind_wall_and_lived_vs_secondhand_framing(tmp_path: Path) -> None:
    db = Database(tmp_path / "eras.db")
    db.init_schema()
    proj = db.create_project("Era Story", "original", "mid")
    era1 = FandomEra(
        id="e1",
        project_id=proj.id,
        era_index=1,
        title="Early Calm",
        chapter_range="Ch 1-2",
        sim_day_range="Day 1-3",
        summary="Quiet opening chapters.",
    )
    era2 = FandomEra(
        id="e2",
        project_id=proj.id,
        era_index=2,
        title="The Split",
        chapter_range="Ch 3-5",
        sim_day_range="Day 4-8",
        summary="Major debate over chapter 5.",
    )

    # Behind user at Ch 2 must NOT see Era 2 (Ch 3-5)
    behind_u = _make_sim_user(
        proj.id,
        "ub",
        "latecomer",
        joined_chapter=3,
        reading_status="behind",
        last_chapter_read=2,
    )
    ctx_behind = build_eras_context(behind_u, [era1, era2], current_chapter_num=5)
    assert "Early Calm" in ctx_behind
    assert "secondhand history" in ctx_behind
    assert "The Split" not in ctx_behind

    # Caught-up veteran who joined at Ch 1 sees both as lived through
    vet_u = _make_sim_user(
        proj.id,
        "uv",
        "veteran",
        joined_chapter=1,
        reading_status="caught_up",
        last_chapter_read=5,
    )
    ctx_vet = build_eras_context(vet_u, [era1, era2], current_chapter_num=5)
    assert "Early Calm" in ctx_vet
    assert "The Split" in ctx_vet
    assert ctx_vet.count("lived through") == 2


def test_relationships_friction_and_moderation_trigger(tmp_path: Path) -> None:
    db = Database(tmp_path / "mod.db")
    db.init_schema()
    proj = db.create_project("Mod Story", "original", "mid")
    spaces = db.list_spaces(proj.id)
    veddit_space = next(s for s in spaces if s.platform_id == "veddit")
    pwitter_space = next(s for s in spaces if s.platform_id == "pwitter")
    registry = get_registry()
    cartridges = {c.platform_id: c for c in registry.list_all()}

    u1 = _make_sim_user(
        proj.id, "u1", "mod_alpha", friction=0.92, active_spaces=[veddit_space.space_id, pwitter_space.space_id], is_mod_spaces=[veddit_space.space_id]
    )
    u2 = _make_sim_user(
        proj.id, "u2", "debater_beta", friction=0.90, active_spaces=[veddit_space.space_id, pwitter_space.space_id]
    )
    db.insert_users([u1, u2])
    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=1)

    n1 = ContentNode(
        id="root1",
        project_id=proj.id,
        platform_id="veddit",
        space_id=veddit_space.space_id,
        parent_id=None,
        root_id="root1",
        node_type="thread",
        author_id="u1",
        tick_id=tick.id,
        stage="wave_1b",
        sim_day=1,
        sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="Hot Take", body="Disagreement here", tags=["debate"]),
        metrics=ContentNodeMetrics(likes=2),
        status="active",
    )
    replies = [
        n1.model_copy(
            update={
                "id": f"r{i}",
                "parent_id": "root1" if i == 1 else f"r{i - 1}",
                "node_type": "reply",
                "author_id": "u2" if i % 2 == 1 else "u1",
                "payload": ContentNodePayload(body=f"Escalation turn {i}", tags=["debate"]),
            }
        )
        for i in range(1, 6)
    ]
    thread_nodes = [n1, *replies]
    db.insert_content_nodes(thread_nodes)

    rivalry = [
        UserRelationship(
            project_id=proj.id,
            user_a_id="u1",
            user_b_id="u2",
            interaction_count=4,
            affinity=-0.95,
            memory_note="Repeatedly clash in threads",
            last_sim_day=1,
        )
    ]
    frictions = {"u1": 0.92, "u2": 0.90}
    f_without = compute_thread_friction(thread_nodes, frictions)
    f_with = compute_thread_friction(thread_nodes, frictions, relationships=rivalry)
    assert f_with > f_without
    assert f_with >= float(cartridges["veddit"].mod_trigger_threshold["min_friction"])

    cands = evaluate_moderation_candidates(
        thread_nodes,
        cartridges=cartridges,
        author_frictions=frictions,
        relationships=rivalry,
    )
    assert len(cands) == 1
    assert cands[0].root_id == "root1"
    assert cands[0].remove_node_id is not None

    # Safeguard #2: commit mod_notice + root locked atomically in mod_action
    mod_notice = ContentNode(
        id="mod_n1",
        project_id=proj.id,
        platform_id="veddit",
        space_id=veddit_space.space_id,
        parent_id="root1",
        root_id="root1",
        node_type="mod_notice",
        author_id="u1",
        tick_id=tick.id,
        stage="mod_action",
        sim_day=1,
        sim_timestamp="Day 0001 12:00",
        payload=ContentNodePayload(
            body="This thread has been locked by space moderators due to escalating conflict.",
            tags=["moderation"],
        ),
        metrics=ContentNodeMetrics(),
        status="active",
    )
    db.commit_stage_nodes(
        tick.id,
        "mod_action",
        [mod_notice],
        status_updates={"root1": "locked"},
    )
    locked_root = db.get_content_node(proj.id, "root1")
    assert locked_root is not None and locked_root.status == "locked"

    # Cross-platform Wave 3 quote of locked root is allowed
    cross_quote = ContentNode(
        id="cq1",
        project_id=proj.id,
        platform_id="pwitter",
        space_id=pwitter_space.space_id,
        parent_id=None,
        root_id="cq1",
        node_type="quote",
        author_id="u2",
        tick_id=tick.id,
        stage="wave_3",
        sim_day=2,
        sim_timestamp="Day 0002 14:00",
        payload=ContentNodePayload(
            body="Wild that this thread got locked over there.",
            tags=["drama"],
            quoted_node_id="root1",
            quoted_platform_id="veddit",
        ),
        metrics=ContentNodeMetrics(),
        status="active",
    )
    db.commit_stage_nodes(tick.id, "wave_3", [cross_quote])
    saved_cq = db.get_content_node(proj.id, "cq1")
    assert saved_cq is not None and saved_cq.payload.quoted_platform_id == "veddit"

    rel_ctx = build_relationships_context(rivalry, {"u2": "rival_handle"})
    assert "@rival_handle" in rel_ctx


def test_aftermath_splinter_era_relationships_and_safeguard_union(tmp_path: Path) -> None:
    db = Database(tmp_path / "aftermath_p2.db")
    db.init_schema()
    proj = db.create_project("Splinter Story", "original", "mid")
    spaces = db.list_spaces(proj.id)
    veddit_default = next(s for s in spaces if s.platform_id == "veddit")
    pwitter_default = next(s for s in spaces if s.platform_id == "pwitter")
    registry = get_registry()
    cartridges = {c.platform_id: c for c in registry.list_all()}

    # Pre-create an existing splinter space so Call B can voluntarily join it
    existing_splinter = db.create_space(
        Space(
            project_id=proj.id,
            space_id="veddit:v/splinter_story_theory",
            platform_id="veddit",
            display_name="v/splinter_story_theory",
            is_default=False,
            is_active=True,
            local_culture_note="Theory splinter",
            created_sim_day=1,
        )
    )

    u1 = _make_sim_user(
        proj.id,
        "u1",
        "alice",
        reputation=4.0,
        friction=0.9,
        active_spaces=[pwitter_default.space_id, veddit_default.space_id],
    )
    u2 = _make_sim_user(
        proj.id,
        "u2",
        "bob",
        reputation=3.0,
        friction=0.85,
        active_spaces=[pwitter_default.space_id, veddit_default.space_id],
    )
    db.insert_users([u1, u2])
    author = db.get_human_author(proj.id)

    tick = db.create_tick(proj.id, "chapter_drop", start_sim_day=1, sim_day=2, chapter_num=3)
    node = ContentNode(
        id="n1",
        project_id=proj.id,
        platform_id="veddit",
        space_id=veddit_default.space_id,
        parent_id=None,
        root_id="n1",
        node_type="thread",
        author_id="u1",
        tick_id=tick.id,
        stage="wave_1b",
        sim_day=1,
        sim_timestamp="Day 0001 10:00",
        payload=ContentNodePayload(title="Debate", body="Big split happening", tags=["split"]),
        metrics=ContentNodeMetrics(likes=10, replies_count=4),
        status="active",
    )
    db.insert_content_nodes([node])

    def _handler(kwargs: dict[str, Any]) -> ProviderResponse:
        prompt = kwargs.get("prompt", "")
        if "Update the global community cultural state" in prompt:
            return ProviderResponse(
                text=json.dumps(
                    {
                        "demographic_balance": "Active debate",
                        "dominant_vibe": "Tense",
                        "retire_meme_ids": [],
                        "new_memes": [],
                        "fault_lines": ["Pacing split"],
                        "fanon_myths": [],
                        "author_perception": "Polarizing",
                        "known_figure_notes": [{"user_id": "u1", "note": "Vocal debater"}],
                        "platform_splits": [
                            {"platform_id": "pwitter", "summary": "Fast takes"},
                            {"platform_id": "veddit", "summary": "Long threads"},
                        ],
                        "iconic_moments": [],
                        "active_predictions": [],
                        "space_culture_updates": [
                            {"space_id": veddit_default.space_id, "local_culture_note": "Heated"},
                            {"space_id": pwitter_default.space_id, "local_culture_note": "Fast"},
                        ],
                        "close_era": {
                            "title": "Opening Arc",
                            "summary": "The first three chapters built tension until the split.",
                        },
                        "splinter_space": {
                            "platform_id": "veddit",
                            "suffix": "salt",
                            "founding_context": "Spin-off for critical discussion.",
                        },
                    }
                )
            )
        return ProviderResponse(
            text=json.dumps(
                {
                    "user_updates": [
                        {
                            "user_id": "u1",
                            "new_history_bullet": "Led the chapter 3 debate",
                            "updated_lenses": ["pacing"],
                            "join_space_ids": [existing_splinter.space_id],
                        }
                    ],
                    "relationship_updates": [
                        {
                            "user_a_id": "u1",
                            "user_b_id": "u2",
                            "affinity_delta": -0.6,
                            "memory_note": "Disagreed sharply in thread",
                        },
                        {
                            "user_a_id": "u1",
                            "user_b_id": author.id,
                            "affinity_delta": 0.4,
                            "memory_note": "Appreciated author note",
                        },
                        {
                            # Invalid self-relationship must be ignored
                            "user_a_id": "u1",
                            "user_b_id": "u1",
                            "affinity_delta": 0.5,
                            "memory_note": "Self",
                        },
                    ],
                }
            )
        )

    router = LLMRouter(LLMRouterConfig(), gemini_adapter=_StubProvider(_handler))
    res = asyncio.run(
        run_aftermath(
            db,
            router,
            project=proj,
            tick=tick,
            current_chapter_num=3,
            cartridges=cartridges,
            known_figure_candidates=[KnownFigure(user_id="u1", handle="alice", note="")],
        )
    )

    assert len(res.zeitgeist.known_figures) == 1
    assert res.zeitgeist.known_figures[0].note == "Vocal debater"
    assert res.new_era is not None
    assert res.new_era.chapter_range == "Ch 1-3"
    assert len(res.new_splinter_spaces) == 1
    assert res.new_splinter_spaces[0].space_id.endswith("_salt")
    # Safeguard #1 check: u1 is in both founder_space_assignments and voluntary_space_joins
    assert "u1" in res.founder_space_assignments
    assert existing_splinter.space_id in res.voluntary_space_joins["u1"]
    # Relationships: u1->u2 and u1->author accepted; self-relationship rejected
    rel_pairs = {(r.user_a_id, r.user_b_id) for r in res.relationship_updates}
    assert rel_pairs == {("u1", "u2"), ("u1", author.id)}


def test_cross_platform_wave3_and_api_endpoints(tmp_path: Path) -> None:
    db_path = tmp_path / "api_p2.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_path, router=router)
    client = TestClient(app)

    create_resp = client.post(
        "/api/projects",
        json={"title": "Phase 2 Test", "work_type": "original", "scale_preset": "niche"},
    )
    assert create_resp.status_code == 201
    project_id = create_resp.json()["id"]

    drop_resp = client.post(
        f"/api/projects/{project_id}/chapters",
        json={"title": "Chapter One", "raw_text": "The door opened slowly."},
    )
    assert drop_resp.status_code == 201

    detail_resp = client.get(f"/api/projects/{project_id}")
    assert detail_resp.status_code == 200
    assert "eras" in detail_resp.json()

    eras_resp = client.get(f"/api/projects/{project_id}/eras")
    assert eras_resp.status_code == 200
    assert isinstance(eras_resp.json(), list)

    rels_resp = client.get(f"/api/projects/{project_id}/relationships")
    assert rels_resp.status_code == 200
    assert isinstance(rels_resp.json(), list)

    # Verify active moderation-capable space got assigned an active sim mod
    users_resp = client.get(f"/api/projects/{project_id}/users?role=sim&active_only=true")
    assert users_resp.status_code == 200
    sim_users = users_resp.json()
    assert any(u["is_mod_spaces"] for u in sim_users)
