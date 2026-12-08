from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.agents.broker import REMOVED_PLACEHOLDER
from backend.agents.llm_router import LLMRouter, LLMRouterConfig
from backend.core.db import Database
from backend.main import create_app
from tests.conftest import make_content_node, make_sim_user
from tests.test_engine import _FullEngineMockAdapter


def test_phase1_fastapi_endpoints_and_removed_masking(tmp_path: Path) -> None:
    db_file = tmp_path / "api_test.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_file, router=router)
    client = TestClient(app)

    # Health & declarative platforms
    assert client.get("/health").json() == {"status": "ok"}
    platforms = client.get("/api/platforms").json()
    assert {p["platform_id"] for p in platforms} == {"pwitter", "veddit"}

    # Create project
    resp = client.post(
        "/api/projects",
        json={"title": "API Story", "work_type": "original", "scale_preset": "niche"},
    )
    assert resp.status_code == 201
    project_id = resp.json()["id"]

    # List & get project
    assert len(client.get("/api/projects").json()) == 1
    detail = client.get(f"/api/projects/{project_id}").json()
    assert detail["project"]["title"] == "API Story"
    assert len(detail["spaces"]) == 2

    # Upload Chapter 1 (runs full chapter_drop)
    drop_resp = client.post(
        f"/api/projects/{project_id}/chapters",
        json={"title": "Prologue", "raw_text": "Verbatim chapter one text."},
    )
    assert drop_resp.status_code == 201
    drop_data = drop_resp.json()
    assert drop_data["tick"]["status"] == "completed"
    assert drop_data["chapter"]["chapter_num"] == 1

    # Ticks, users, zeitgeist endpoints
    ticks = client.get(f"/api/projects/{project_id}/ticks").json()
    assert len(ticks) == 1
    users = client.get(f"/api/projects/{project_id}/users?role=sim&active_only=true").json()
    assert len(users) >= 1
    zg = client.get(f"/api/projects/{project_id}/zeitgeist").json()
    assert zg["project_id"] == project_id

    # Verify /feed masks removed node bodies AND removed embedded quoted previews
    db = Database(db_file)
    u1 = db.insert_user(make_sim_user(project_id, "mask_tester"))
    t = db.get_tick(ticks[0]["id"])
    proj = db.get_project(project_id)
    orig = make_content_node(
        proj, t, u1.id, node_id="orig_n", body="Sensitive removed body", status="active"
    )
    quoter = make_content_node(
        proj, t, u1.id, node_id="quote_n", node_type="quote", quoted_node_id="orig_n", body="Quoting it"
    )
    db.insert_content_nodes([orig, quoter])
    db.update_node_status(project_id, "orig_n", "removed")

    feed = client.get(f"/api/projects/{project_id}/feed?platform_id=pwitter").json()
    by_id = {item["id"]: item for item in feed}
    assert by_id["orig_n"]["payload"]["body"] == REMOVED_PLACEHOLDER
    assert by_id["quote_n"]["quoted_node"]["body"] == REMOVED_PLACEHOLDER
    assert by_id["quote_n"]["author_handle"] == "mask_tester"


def test_engage_endpoint_persistence_and_capability_validation(tmp_path: Path) -> None:
    db_file = tmp_path / "engage_test.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_file, router=router)
    client = TestClient(app)

    proj_resp = client.post(
        "/api/projects",
        json={"title": "Engage Story", "work_type": "original", "scale_preset": "niche"},
    )
    assert proj_resp.status_code == 201
    project_id = proj_resp.json()["id"]

    detail = client.get(f"/api/projects/{project_id}").json()
    author_id = detail["human_accounts"][0]["id"]
    burner_resp = client.post(
        f"/api/projects/{project_id}/burners",
        json={"handle": "secret_alt", "display_name": "Secret Alt"},
    )
    assert burner_resp.status_code == 201
    burner_id = burner_resp.json()["id"]

    db = Database(db_file)
    proj = db.get_project(project_id)
    sim_user = db.insert_user(make_sim_user(project_id, "sim_voter"))
    tick = db.create_tick(project_id, "chapter_drop", 0, 1, chapter_num=1)
    veddit_space = next(s for s in db.list_spaces(project_id) if s.platform_id == "veddit")

    pw_node = make_content_node(
        proj, tick, sim_user.id, node_id="pw_1", platform_id="pwitter", space_id="pwitter:global"
    )
    vd_node = make_content_node(
        proj,
        tick,
        sim_user.id,
        node_id="vd_1",
        platform_id="veddit",
        space_id=veddit_space.space_id,
        node_type="thread",
        title="Discussion Thread",
    )
    db.insert_content_nodes([pw_node, vd_node])

    # Pwitter: like/unlike and repost/unrepost persist & clamp >= 0
    initial_likes = pw_node.metrics.likes
    r1 = client.post(
        f"/api/projects/{project_id}/nodes/pw_1/engage",
        json={"actor_id": author_id, "action": "like"},
    )
    assert r1.status_code == 200
    assert r1.json()["likes"] == initial_likes + 1

    r2 = client.post(
        f"/api/projects/{project_id}/nodes/pw_1/engage",
        json={"actor_id": burner_id, "action": "repost"},
    )
    assert r2.status_code == 200
    assert r2.json()["reposts"] == 1

    # Verify SQLite persistence
    reloaded_pw = db.get_content_node(project_id, "pw_1")
    assert reloaded_pw is not None
    assert reloaded_pw.metrics.likes == initial_likes + 1
    assert reloaded_pw.metrics.reposts == 1

    # Unlike down to 0 and verify clamping at 0
    for _ in range(initial_likes + 2):
        last_unlike = client.post(
            f"/api/projects/{project_id}/nodes/pw_1/engage",
            json={"actor_id": author_id, "action": "unlike"},
        )
        assert last_unlike.status_code == 200
    assert last_unlike.json()["likes"] == 0

    # Pwitter rejects dislike/undislike (supports_dislikes == False)
    bad_dislike = client.post(
        f"/api/projects/{project_id}/nodes/pw_1/engage",
        json={"actor_id": author_id, "action": "dislike"},
    )
    assert bad_dislike.status_code == 400

    # Veddit: like/dislike persist, repost rejected (supports_reposts == False)
    vd_dis = client.post(
        f"/api/projects/{project_id}/nodes/vd_1/engage",
        json={"actor_id": author_id, "action": "dislike"},
    )
    assert vd_dis.status_code == 200
    assert vd_dis.json()["dislikes"] == 1

    vd_undis = client.post(
        f"/api/projects/{project_id}/nodes/vd_1/engage",
        json={"actor_id": author_id, "action": "undislike"},
    )
    assert vd_undis.status_code == 200
    assert vd_undis.json()["dislikes"] == 0

    bad_repost = client.post(
        f"/api/projects/{project_id}/nodes/vd_1/engage",
        json={"actor_id": author_id, "action": "repost"},
    )
    assert bad_repost.status_code == 400

    # Sim user cannot engage; unknown node/actor returns 404
    assert (
        client.post(
            f"/api/projects/{project_id}/nodes/pw_1/engage",
            json={"actor_id": sim_user.id, "action": "like"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/projects/{project_id}/nodes/missing_node/engage",
            json={"actor_id": author_id, "action": "like"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/projects/{project_id}/nodes/pw_1/engage",
            json={"actor_id": "missing_actor", "action": "like"},
        ).status_code
        == 404
    )


def test_user_profile_endpoint(tmp_path: Path) -> None:
    db_file = tmp_path / "profile_test.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_file, router=router)
    client = TestClient(app)

    project_id = client.post(
        "/api/projects",
        json={"title": "Profile Story", "work_type": "original", "scale_preset": "niche"},
    ).json()["id"]

    db = Database(db_file)
    proj = db.get_project(project_id)
    tick = db.create_tick(project_id, "chapter_drop", 0, 1, chapter_num=1)
    veddit_space = next(s for s in db.list_spaces(project_id) if s.platform_id == "veddit")

    dormant_user = db.insert_user(
        make_sim_user(project_id, "veteran_fan").model_copy(update={"is_dormant": True})
    )
    root = make_content_node(
        proj,
        tick,
        dormant_user.id,
        node_id="vd_root",
        platform_id="veddit",
        space_id=veddit_space.space_id,
        node_type="thread",
        title="Old Thread",
        body="Thread body",
    )
    reply = make_content_node(
        proj,
        tick,
        dormant_user.id,
        node_id="vd_reply",
        platform_id="veddit",
        space_id=veddit_space.space_id,
        node_type="reply",
        parent_id="vd_root",
        root_id="vd_root",
        body="Reply body",
    )
    db.insert_content_nodes([root, reply])
    db.update_node_metrics(
        project_id,
        "vd_root",
        root.metrics.model_copy(update={"likes": 12, "dislikes": 2}),
    )
    db.update_node_metrics(
        project_id,
        "vd_reply",
        reply.metrics.model_copy(update={"likes": 5, "dislikes": 1}),
    )

    resp = client.get(
        f"/api/projects/{project_id}/users/{dormant_user.id}/profile?platform_id=veddit"
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["user"]["handle"] == "veteran_fan"
    assert data["user"]["is_dormant"] is True
    assert len(data["nodes"]) == 2
    assert data["stats"]["total_posts"] == 1
    assert data["stats"]["total_replies"] == 1
    assert data["stats"]["post_karma"] == 10
    assert data["stats"]["comment_karma"] == 4
