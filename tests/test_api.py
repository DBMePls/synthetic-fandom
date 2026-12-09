from __future__ import annotations

from pathlib import Path

import pytest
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


def test_settings_persistence_across_restarts_and_masking(tmp_path: Path) -> None:
    db_path = tmp_path / "persist.db"
    settings_file = tmp_path / "settings.json"

    app1 = create_app(db_path=db_path)
    c1 = TestClient(app1)
    put_resp = c1.put(
        "/api/settings",
        json={
            "cache_story_model": "gemini-3.5-flash-lite",
            "discourse_model": "gemini-3.5-flash-lite",
            "max_cached_calls_per_tick": 33,
            "crowd_density": "bustling",
            "gemini_api_key": "super-secret-gemini-key",
            "openai_base_url": "https://example.invalid/v1",
        },
    )
    assert put_resp.status_code == 200
    masked = put_resp.json()
    assert masked["cache_story_model"] == "gemini-3.5-flash-lite"
    assert masked["max_cached_calls_per_tick"] == 33
    assert masked["crowd_density"] == "bustling"
    assert masked["has_gemini_key"] is True
    assert "gemini_api_key" not in masked
    assert "super-secret-gemini-key" not in put_resp.text
    assert settings_file.is_file()

    # Simulate fresh process restart: new create_app loads settings.json automatically
    app2 = create_app(db_path=db_path)
    c2 = TestClient(app2)
    get_resp = c2.get("/api/settings")
    assert get_resp.status_code == 200
    reloaded = get_resp.json()
    assert reloaded["cache_story_model"] == "gemini-3.5-flash-lite"
    assert reloaded["max_cached_calls_per_tick"] == 33
    assert reloaded["crowd_density"] == "bustling"
    assert reloaded["openai_base_url"] == "https://example.invalid/v1"
    assert reloaded["has_gemini_key"] is True
    assert "super-secret-gemini-key" not in get_resp.text


def test_spa_static_serving_and_api_404_isolation(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text("<!doctype html><div id='root'>SPA</div>", encoding="utf-8")
    (assets_dir / "app.js").write_text("console.log('ok');", encoding="utf-8")

    app = create_app(db_path=tmp_path / "spa.db", frontend_dist_dir=dist_dir)
    client = TestClient(app)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "SPA" in root_resp.text

    deep_resp = client.get("/projects/abc/thread/123")
    assert deep_resp.status_code == 200
    assert "SPA" in deep_resp.text

    asset_resp = client.get("/assets/app.js")
    assert asset_resp.status_code == 200
    assert "console.log('ok')" in asset_resp.text

    # Static root icons from frontend/public/ -> frontend/dist/ are served directly
    ico_bytes = b"\x00\x00\x01\x00dummy-ico"
    png_bytes = b"\x89PNG\r\n\x1a\ndummy-png"
    (dist_dir / "favicon.ico").write_bytes(ico_bytes)
    (dist_dir / "favicon-32x32.png").write_bytes(png_bytes)

    ico_resp = client.get("/favicon.ico")
    assert ico_resp.status_code == 200
    assert ico_resp.content == ico_bytes

    png_resp = client.get("/favicon-32x32.png")
    assert png_resp.status_code == 200
    assert png_resp.content == png_bytes

    api_404 = client.get("/api/nonexistent-endpoint")
    assert api_404.status_code == 404
    assert "SPA" not in api_404.text


def test_launcher_port_and_frozen_registry_fallback(monkeypatch: Any) -> None:
    import pkgutil
    import sys

    from backend.launcher import find_open_port
    from backend.platforms.registry import discover_default_cartridges

    port = find_open_port(start_port=18100, max_tries=20)
    assert 18100 <= port < 18120

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(pkgutil, "iter_modules", lambda _path: [])
    reg = discover_default_cartridges()
    assert set(reg.list_ids()) >= {"pwitter", "veddit"}


def test_active_simulation_status_conflict_guard_and_refresh_survival(tmp_path: Path) -> None:
    import asyncio

    import httpx

    gate_entered = asyncio.Event()
    gate_release = asyncio.Event()

    class _GatedAdapter(_FullEngineMockAdapter):
        def __init__(self) -> None:
            super().__init__()
            self._gated_once = False

        async def generate(self, **kwargs: Any) -> Any:
            rm = kwargs.get("response_model")
            if not self._gated_once and rm is not None and rm.__name__ == "_SpawnCohortResponse":
                self._gated_once = True
                gate_entered.set()
                await gate_release.wait()
            return await super().generate(**kwargs)

    db_path = tmp_path / "refresh_survival.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_GatedAdapter(),
    )
    app = create_app(db_path=db_path, router=router)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            proj = (
                await client.post(
                    "/api/projects",
                    json={"title": "Refresh Story", "work_type": "original", "scale_preset": "niche"},
                )
            ).json()
            pid = proj["id"]

            # Start chapter drop and pause mid-tick at spawn
            ch_task = asyncio.create_task(
                client.post(
                    f"/api/projects/{pid}/chapters",
                    json={"title": "Ch 1", "raw_text": "Prose for refresh test."},
                )
            )
            await asyncio.wait_for(gate_entered.wait(), timeout=5.0)

            # Status and project detail both report live active_simulation
            st = (await client.get(f"/api/projects/{pid}/status")).json()
            assert st["active_simulation"] is not None
            assert st["active_simulation"]["is_live"] is True
            assert st["active_simulation"]["tick_type"] == "chapter_drop"
            assert st["active_simulation"]["total_stages"] == 11

            det = (await client.get(f"/api/projects/{pid}")).json()
            assert det["active_simulation"] is not None
            assert det["active_simulation"]["is_live"] is True

            # Overlapping simulation request returns 409 Conflict
            conflict = await client.post(
                f"/api/projects/{pid}/time-skip", json={"delta_days": 7}
            )
            assert conflict.status_code == 409

            # Simulate browser refresh cancelling the original HTTP request
            ch_task.cancel()
            try:
                await ch_task
            except asyncio.CancelledError:
                pass

            # Release gate -> shielded background task finishes cleanly anyway
            gate_release.set()
            for _ in range(50):
                st_after = (await client.get(f"/api/projects/{pid}/status")).json()
                if st_after["active_simulation"] is None:
                    break
                await asyncio.sleep(0.05)

            assert st_after["active_simulation"] is None
            assert st_after["latest_tick"] is not None
            assert st_after["latest_tick"]["status"] == "completed"

            # Orphaned running tick in DB (no live task) reports is_live=False for Resume UI
            db = Database(db_path)
            db.create_tick(
                pid, "time_skip", start_sim_day=1, sim_day=8, chapter_num=None
            )
            st_orphan = (await client.get(f"/api/projects/{pid}/status")).json()
            assert st_orphan["active_simulation"] is not None
            assert st_orphan["active_simulation"]["is_live"] is False
            assert st_orphan["active_simulation"]["tick_type"] == "time_skip"

    asyncio.run(_run())


def test_security_fail_safe_non_loopback_bind(tmp_path: Path) -> None:
    from backend.core.security import (
        AccessSecurityConfig,
        parse_allowed_networks,
        validate_bind_security,
    )

    # Non-loopback host with neither IP allowlist nor password refuses to start
    unsafe = AccessSecurityConfig(host="0.0.0.0", port=8000)
    with pytest.raises(RuntimeError, match="Refusing to bind"):
        validate_bind_security(unsafe)
    with pytest.raises(RuntimeError, match="Refusing to bind"):
        create_app(db_path=tmp_path / "unsafe.db", security_config=unsafe)

    # Loopback is allowed without extra config
    validate_bind_security(AccessSecurityConfig(host="127.0.0.1"))
    validate_bind_security(AccessSecurityConfig(host="localhost"))

    # Non-loopback with CIDR allowlist OR password is allowed
    validate_bind_security(
        AccessSecurityConfig(
            host="0.0.0.0",
            allowed_networks=parse_allowed_networks("127.0.0.1/32,192.168.1.0/24"),
        )
    )
    validate_bind_security(AccessSecurityConfig(host="0.0.0.0", access_password="secret"))


def test_security_cidr_ip_allowlist_and_password_auth_middleware(tmp_path: Path) -> None:
    from backend.core.security import AccessSecurityConfig, parse_allowed_networks

    # 1. CIDR IP allowlist blocks non-matching client IPs with 403
    sec_ip = AccessSecurityConfig(
        host="0.0.0.0",
        allowed_networks=parse_allowed_networks("192.168.10.0/24"),
    )
    app_ip = create_app(
        db_path=tmp_path / "ip_only.db",
        router=LLMRouter(LLMRouterConfig(), gemini_adapter=_FullEngineMockAdapter()),
        security_config=sec_ip,
    )
    with TestClient(app_ip, client=("10.0.0.5", 50000)) as blocked_client:
        assert blocked_client.get("/health").status_code == 403
        assert blocked_client.get("/api/projects").status_code == 403

    with TestClient(app_ip, client=("192.168.10.42", 50000)) as allowed_client:
        assert allowed_client.get("/health").status_code == 200
        assert allowed_client.get("/api/projects").status_code == 200

    # 2. Password auth middleware + HttpOnly cookie + Bearer token + Anthropic key masking
    sec_pw = AccessSecurityConfig(
        host="0.0.0.0",
        allowed_networks=parse_allowed_networks("127.0.0.1/32"),
        access_password="super-secret-pass",
    )
    app_pw = create_app(
        db_path=tmp_path / "pw_auth.db",
        router=LLMRouter(LLMRouterConfig(), gemini_adapter=_FullEngineMockAdapter()),
        security_config=sec_pw,
    )
    with TestClient(app_pw, client=("127.0.0.1", 50000)) as client:
        # /health and /api/auth/status remain accessible
        assert client.get("/health").status_code == 200
        st = client.get("/api/auth/status").json()
        assert st == {"auth_required": True, "authenticated": False}

        # Unauthenticated /api/* returns 401
        assert client.get("/api/projects").status_code == 401

        # Wrong password -> 401
        assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401

        # Bearer token works directly
        bearer_res = client.get(
            "/api/projects", headers={"Authorization": "Bearer super-secret-pass"}
        )
        assert bearer_res.status_code == 200

        # Correct login sets HttpOnly cookie -> subsequent /api/* calls succeed
        login_res = client.post("/api/auth/login", json={"password": "super-secret-pass"})
        assert login_res.status_code == 200
        assert login_res.json() == {"auth_required": True, "authenticated": True}
        assert "httponly" in login_res.headers.get("set-cookie", "").lower()

        assert client.get("/api/projects").status_code == 200
        assert client.get("/api/auth/status").json()["authenticated"] is True

        # Settings masks anthropic_api_key cleanly
        upd = client.put(
            "/api/settings",
            json={"anthropic_api_key": "sk-ant-secret-123", "gemini_thinking_level": "low"},
        )
        assert upd.status_code == 200
        body = upd.json()
        assert body["has_anthropic_key"] is True
        assert body["gemini_thinking_level"] == "low"
        assert "sk-ant-secret-123" not in str(body)

        # Logout clears cookie -> /api/projects returns 401 again
        out = client.post("/api/auth/logout")
        assert out.status_code == 200
        assert client.get("/api/projects").status_code == 401
