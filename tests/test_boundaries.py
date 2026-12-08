from __future__ import annotations

from pathlib import Path

from backend.main import app, health

REPO_ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_PLATFORM_NAMES = ("pwitter", "veddit")


def test_no_platform_conditionals_in_core_or_agents() -> None:
    for subdir in ("backend/core", "backend/agents"):
        target_dir = REPO_ROOT / subdir
        assert target_dir.is_dir(), f"Missing directory: {target_dir}"
        for py_file in sorted(target_dir.rglob("*.py")):
            source = py_file.read_text(encoding="utf-8").lower()
            for forbidden in FORBIDDEN_PLATFORM_NAMES:
                assert forbidden not in source, (
                    f"Forbidden platform reference {forbidden!r} found in {py_file}"
                )


def test_fastapi_health_endpoint() -> None:
    assert health() == {"status": "ok"}
    route_paths = {getattr(r, "path", None) for r in app.routes}
    assert "/health" in route_paths
