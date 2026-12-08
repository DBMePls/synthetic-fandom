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
