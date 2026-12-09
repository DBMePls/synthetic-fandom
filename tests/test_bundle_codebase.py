from __future__ import annotations

from pathlib import Path

from scripts.bundle_codebase import REPO_ROOT, bundle_codebase, main


def _create_synthetic_project(root: Path) -> None:
    (root / "README.md").write_text("# Demo Project\n", encoding="utf-8")
    (root / ".env").write_text("SECRET_KEY=super-secret-value\n", encoding="utf-8")
    (root / ".env.local").write_text("LOCAL_TOKEN=do-not-leak\n", encoding="utf-8")
    (root / ".env.vpn").write_text("VPN_SECRET=vpn-secret-value\n", encoding="utf-8")
    (root / "settings.json").write_text('{"gemini_api_key": "secret-settings-key"}\n', encoding="utf-8")
    (root / "vpn.ovpn").write_text("remote-cert-tls server ovpn-secret-data\n", encoding="utf-8")
    (root / "wg0.conf").write_text("PrivateKey = wg-private-key-secret\n", encoding="utf-8")
    (root / ".env.example").write_text("API_KEY=your-key-here\n", encoding="utf-8")
    (root / "package-lock.json").write_text('{"lockfileVersion": 3}\n', encoding="utf-8")

    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("def hello() -> str:\n    return 'hi'\n", encoding="utf-8")
    (root / "src" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    (root / "src" / "blob.dat").write_bytes(b"header\x00binary-payload")
    (root / "src" / "large.txt").write_text("x" * 3000, encoding="utf-8")

    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")


def test_synthetic_bundle_defaults_and_safety(tmp_path: Path) -> None:
    project_dir = tmp_path / "demo_repo"
    project_dir.mkdir()
    _create_synthetic_project(project_dir)

    out_path = project_dir / "codebase_bundle.txt"
    result = bundle_codebase(root=project_dir, output_path=out_path, use_git=False)

    included_paths = [f.rel_path for f in result.included]
    skipped_map = {s.rel_path: s.reason for s in result.skipped}

    # Priority ordering: README.md and .env.example appear before src/app.py
    assert included_paths.index("README.md") < included_paths.index("src/app.py")
    assert ".env.example" in included_paths
    assert "src/app.py" in included_paths
    assert "tests/test_app.py" in included_paths

    # Secrets are strictly excluded and not even listed in skipped files
    for secret_name in (".env", ".env.local", ".env.vpn", "settings.json", "vpn.ovpn", "wg0.conf"):
        assert secret_name not in included_paths
        assert secret_name not in skipped_map

    # Binary files and lockfiles are excluded and reported in skipped
    assert "src/logo.png" in skipped_map
    assert "src/blob.dat" in skipped_map
    assert "package-lock.json" in skipped_map

    text = out_path.read_text(encoding="utf-8")
    assert "super-secret-value" not in text
    assert "do-not-leak" not in text
    assert "vpn-secret-value" not in text
    assert "secret-settings-key" not in text
    assert "ovpn-secret-data" not in text
    assert "wg-private-key-secret" not in text
    assert "=== DIRECTORY TREE (INCLUDED FILES) ===" in text
    assert "BEGIN FILE: README.md" in text
    assert "END FILE: README.md" in text
    assert "BEGIN FILE: src/app.py" in text
    assert "END FILE: src/app.py" in text

    # Re-running with the output file already inside the project root must self-exclude it
    rerun = bundle_codebase(root=project_dir, output_path=out_path, use_git=False)
    assert "codebase_bundle.txt" not in [f.rel_path for f in rerun.included]


def test_synthetic_bundle_flags(tmp_path: Path) -> None:
    project_dir = tmp_path / "demo_repo"
    project_dir.mkdir()
    _create_synthetic_project(project_dir)

    out_path = tmp_path / "custom_bundle.txt"
    rc = main(
        [
            "--root",
            str(project_dir),
            "-o",
            str(out_path),
            "--no-git",
            "--no-tests",
            "--include-lockfiles",
            "--max-file-kb",
            "2",
            "--exclude",
            "src/app.py",
        ]
    )
    assert rc == 0
    text = out_path.read_text(encoding="utf-8")

    assert "BEGIN FILE: package-lock.json" in text
    assert "BEGIN FILE: tests/test_app.py" not in text
    assert "BEGIN FILE: src/app.py" not in text
    assert "BEGIN FILE: src/large.txt" not in text
    assert "tests/test_app.py  (excluded (--no-tests))" in text
    assert "src/app.py  (excluded (src/app.py))" in text
    assert "src/large.txt  (exceeds 2 KB limit" in text


def test_bundle_real_repository(tmp_path: Path) -> None:
    out_path = tmp_path / "real_bundle.txt"
    result = bundle_codebase(root=REPO_ROOT, output_path=out_path)

    included_paths = {f.rel_path for f in result.included}
    skipped_paths = {s.rel_path for s in result.skipped}

    assert "ARCHITECTURE.md" in included_paths
    assert "backend/main.py" in included_paths
    assert "frontend/src/App.tsx" in included_paths

    assert "frontend/package-lock.json" not in included_paths
    assert "frontend/package-lock.json" in skipped_paths
    assert "docs/screenshots/pwitter.png" not in included_paths
    assert "docs/screenshots/pwitter.png" in skipped_paths
    assert ".env" not in included_paths
    assert ".env" not in skipped_paths
    assert result.approx_tokens > 10_000
