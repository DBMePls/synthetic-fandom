#!/usr/bin/env python3
"""Bundle the entire codebase into a single plain-text file for AI Studio.

Usage:
    python3 scripts/bundle_codebase.py
    python3 scripts/bundle_codebase.py -o codebase_bundle.txt
    python3 scripts/bundle_codebase.py --no-tests --exclude 'scripts/*'
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import fnmatch
import os
from pathlib import Path
import subprocess
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_FILENAME = "codebase_bundle.txt"

PRIORITY_FILES: tuple[str, ...] = (
    "README.md",
    "ARCHITECTURE.md",
    "AGENTS.md",
    "CHANGELOG.md",
    "requirements.txt",
    "pytest.ini",
    "frontend/package.json",
    ".env.example",
)

EXCLUDED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        "dist",
        "build",
        "data",
        "eval_runs",
        "bench_runs",
        "audit_runs",
        "logs",
        "secrets",
        "tmp",
        ".tmp",
        "scratch",
        ".vscode",
        ".idea",
        ".mypy_cache",
        ".ruff_cache",
    }
)

LOCKFILE_NAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "uv.lock",
        "Cargo.lock",
        "Gemfile.lock",
    }
)

BINARY_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".ico",
        ".bmp",
        ".tiff",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".7z",
        ".db",
        ".db-wal",
        ".db-shm",
        ".sqlite",
        ".sqlite3",
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".dylib",
        ".exe",
        ".bin",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".mp3",
        ".mp4",
        ".mov",
        ".avi",
        ".wav",
        ".flac",
        ".ogg",
        ".spec",
    }
)

SKIPPED_FILENAMES: frozenset[str] = frozenset(
    {
        ".gitkeep",
        ".DS_Store",
        "Thumbs.db",
    }
)

SAFE_ENV_FILENAMES: frozenset[str] = frozenset(
    {
        ".env.example",
        ".env.sample",
        ".env.template",
    }
)

SECRET_FILENAMES: frozenset[str] = frozenset(
    {
        "id_rsa",
        "id_ed25519",
        "settings.json",
        "credentials.json",
    }
)

SECRET_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".pem",
        ".key",
        ".p12",
        ".pfx",
        ".jks",
        ".ovpn",
        ".secret",
        ".secrets",
    }
)

DELIMITER = "=" * 80


@dataclass(frozen=True)
class IncludedFile:
    rel_path: str
    content: str
    size_bytes: int
    line_count: int


@dataclass(frozen=True)
class SkippedFile:
    rel_path: str
    reason: str


@dataclass(frozen=True)
class BundleResult:
    output_path: Path
    included: list[IncludedFile]
    skipped: list[SkippedFile]
    total_chars: int
    total_lines: int
    approx_tokens: int
    discovery_mode: str


def is_secret_file(rel_posix: str) -> bool:
    """Return True if a relative path looks like a secret/credential file."""
    name = Path(rel_posix).name.lower()
    if name in SAFE_ENV_FILENAMES:
        return False
    if name == ".env" or name.startswith(".env."):
        return True
    if name in SECRET_FILENAMES or name.startswith(("id_rsa", "id_ed25519")):
        return True
    if Path(name).suffix in SECRET_EXTENSIONS:
        return True
    if fnmatch.fnmatch(name, "wg*.conf"):
        return True
    if fnmatch.fnmatch(name, "*client_secret*.json") or fnmatch.fnmatch(name, "*service_account*.json"):
        return True
    return False


def is_binary_bytes(data: bytes) -> bool:
    """Heuristic check for binary content using null bytes in the leading 8 KB."""
    return b"\x00" in data[:8192]


def _walk_files(root: Path) -> list[Path]:
    discovered: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        base = Path(dirpath)
        for filename in sorted(filenames):
            candidate = base / filename
            if candidate.is_file():
                discovered.append(candidate)
    return discovered


def discover_files(root: Path, use_git: bool = True) -> tuple[list[Path], str]:
    """Discover candidate files via git ls-files (respecting .gitignore) or os.walk."""
    if use_git:
        try:
            proc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(root),
                    "ls-files",
                    "--cached",
                    "--others",
                    "--exclude-standard",
                    "-z",
                ],
                check=True,
                capture_output=True,
            )
            raw_entries = proc.stdout.decode("utf-8", errors="surrogateescape").split("\x00")
            discovered: list[Path] = []
            for entry in raw_entries:
                if not entry:
                    continue
                candidate = root / entry
                if candidate.is_file():
                    discovered.append(candidate)
            return discovered, "git"
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass

    return _walk_files(root), "walk"


def get_git_metadata(root: Path) -> dict[str, str]:
    """Collect best-effort git branch, HEAD commit, and working tree status."""
    metadata: dict[str, str] = {}

    def _run_git(*args: str) -> str | None:
        try:
            proc = subprocess.run(
                ["git", "-C", str(root), *args],
                check=True,
                capture_output=True,
                text=True,
            )
            return proc.stdout.strip()
        except (FileNotFoundError, subprocess.CalledProcessError):
            return None

    branch = _run_git("rev-parse", "--abbrev-ref", "HEAD")
    if branch:
        metadata["branch"] = branch

    commit = _run_git("log", "-1", "--format=%h %s")
    if commit:
        metadata["commit"] = commit

    status = _run_git("status", "--porcelain")
    if status is not None:
        dirty_lines = [line for line in status.splitlines() if line.strip()]
        metadata["working_tree"] = (
            "clean" if not dirty_lines else f"dirty ({len(dirty_lines)} changed path(s))"
        )

    return metadata


def _sort_key(rel_posix: str) -> tuple[int, str]:
    try:
        idx = PRIORITY_FILES.index(rel_posix)
        return (0, f"{idx:04d}")
    except ValueError:
        return (1, rel_posix)


def build_tree(rel_paths: list[str]) -> str:
    """Render an ASCII directory tree from sorted POSIX relative paths."""
    tree: dict[str, dict] = {}
    for rel_path in sorted(rel_paths):
        node = tree
        for part in rel_path.split("/"):
            node = node.setdefault(part, {})

    lines: list[str] = ["."]

    def _render(subtree: dict[str, dict], prefix: str) -> None:
        # Directories first, then files, each alphabetically
        items = sorted(subtree.items(), key=lambda kv: (len(kv[1]) == 0, kv[0]))
        for idx, (name, children) in enumerate(items):
            is_last = idx == len(items) - 1
            connector = "└── " if is_last else "├── "
            suffix = "/" if children else ""
            lines.append(f"{prefix}{connector}{name}{suffix}")
            if children:
                child_prefix = prefix + ("    " if is_last else "│   ")
                _render(children, child_prefix)

    _render(tree, "")
    return "\n".join(lines)


def collect_files(
    root: Path,
    output_path: Path,
    *,
    use_git: bool = True,
    include_tests: bool = True,
    include_lockfiles: bool = False,
    max_file_kb: int = 1024,
    extra_excludes: list[str] | None = None,
) -> tuple[list[IncludedFile], list[SkippedFile], str]:
    """Collect text files to include and record skipped non-secret files."""
    root_resolved = root.resolve()
    output_resolved = output_path.resolve()
    excludes = extra_excludes or []

    discovered, discovery_mode = discover_files(root_resolved, use_git=use_git)
    included: list[IncludedFile] = []
    skipped: list[SkippedFile] = []

    for path in discovered:
        try:
            path_resolved = path.resolve()
        except OSError:
            continue

        if path_resolved == output_resolved:
            continue

        try:
            rel_path_obj = path_resolved.relative_to(root_resolved)
        except ValueError:
            continue

        if any(part in EXCLUDED_DIRS for part in rel_path_obj.parts):
            continue

        rel_posix = rel_path_obj.as_posix()

        if is_secret_file(rel_posix):
            continue

        if not include_tests and (rel_posix == "tests" or rel_posix.startswith("tests/")):
            skipped.append(SkippedFile(rel_posix, "excluded (--no-tests)"))
            continue

        matched_exclude = next(
            (
                pat
                for pat in excludes
                if fnmatch.fnmatch(rel_posix, pat) or fnmatch.fnmatch(path.name, pat)
            ),
            None,
        )
        if matched_exclude is not None:
            skipped.append(SkippedFile(rel_posix, f"excluded ({matched_exclude})"))
            continue

        if path.name in SKIPPED_FILENAMES:
            skipped.append(SkippedFile(rel_posix, "placeholder/system file"))
            continue

        if not include_lockfiles and path.name in LOCKFILE_NAMES:
            skipped.append(SkippedFile(rel_posix, "lockfile"))
            continue

        if path.suffix.lower() in BINARY_EXTENSIONS:
            skipped.append(SkippedFile(rel_posix, "binary extension"))
            continue

        try:
            size_bytes = path.stat().st_size
        except OSError as exc:
            skipped.append(SkippedFile(rel_posix, f"unreadable ({exc})"))
            continue

        if max_file_kb > 0 and size_bytes > max_file_kb * 1024:
            skipped.append(
                SkippedFile(
                    rel_posix,
                    f"exceeds {max_file_kb} KB limit ({size_bytes} bytes)",
                )
            )
            continue

        try:
            raw = path.read_bytes()
        except OSError as exc:
            skipped.append(SkippedFile(rel_posix, f"unreadable ({exc})"))
            continue

        if is_binary_bytes(raw):
            skipped.append(SkippedFile(rel_posix, "binary content (null bytes)"))
            continue

        try:
            content = raw.decode("utf-8")
        except UnicodeDecodeError:
            skipped.append(SkippedFile(rel_posix, "non-UTF-8 binary content"))
            continue

        content = content.replace("\r\n", "\n")
        line_count = len(content.splitlines())
        included.append(
            IncludedFile(
                rel_path=rel_posix,
                content=content,
                size_bytes=size_bytes,
                line_count=line_count,
            )
        )

    included.sort(key=lambda item: _sort_key(item.rel_path))
    skipped.sort(key=lambda item: item.rel_path)
    return included, skipped, discovery_mode


def render_bundle(
    root: Path,
    included: list[IncludedFile],
    skipped: list[SkippedFile],
    discovery_mode: str,
) -> str:
    """Render the complete single-file text bundle."""
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    git_meta = get_git_metadata(root)

    total_lines = sum(f.line_count for f in included)
    total_source_chars = sum(len(f.content) for f in included)
    approx_tokens = total_source_chars // 4

    parts: list[str] = [
        DELIMITER,
        f"CODEBASE BUNDLE: {root.resolve().name}",
        DELIMITER,
        f"Generated:      {generated_at}",
        f"Discovery mode: {discovery_mode}",
    ]
    if "branch" in git_meta:
        parts.append(f"Git branch:     {git_meta['branch']}")
    if "commit" in git_meta:
        parts.append(f"Git commit:     {git_meta['commit']}")
    if "working_tree" in git_meta:
        parts.append(f"Working tree:   {git_meta['working_tree']}")

    parts.extend(
        [
            f"Included files: {len(included)}",
            f"Skipped files:  {len(skipped)}",
            f"Total lines:    {total_lines:,}",
            f"Source chars:   {total_source_chars:,}",
            f"Approx tokens:  ~{approx_tokens:,} (chars / 4)",
            "",
            "=== DIRECTORY TREE (INCLUDED FILES) ===",
            build_tree([f.rel_path for f in included]),
            "",
        ]
    )

    if skipped:
        parts.append("=== SKIPPED FILES ===")
        for item in skipped:
            parts.append(f"- {item.rel_path}  ({item.reason})")
        parts.append("")

    parts.append("=== FILE CONTENTS ===")
    parts.append("")

    for item in included:
        parts.append(DELIMITER)
        parts.append(
            f"BEGIN FILE: {item.rel_path} ({item.line_count} lines, {item.size_bytes} bytes)"
        )
        parts.append(DELIMITER)
        if item.content:
            if item.content.endswith("\n"):
                parts.append(item.content[:-1])
            else:
                parts.append(item.content)
        parts.append(DELIMITER)
        parts.append(f"END FILE: {item.rel_path}")
        parts.append(DELIMITER)
        parts.append("")

    return "\n".join(parts)


def bundle_codebase(
    root: Path = REPO_ROOT,
    output_path: Path | None = None,
    *,
    use_git: bool = True,
    include_tests: bool = True,
    include_lockfiles: bool = False,
    max_file_kb: int = 1024,
    extra_excludes: list[str] | None = None,
) -> BundleResult:
    """Gather the codebase and write the single-file bundle to output_path."""
    root_resolved = root.resolve()
    resolved_output = (
        output_path.resolve()
        if output_path is not None
        else (root_resolved / DEFAULT_OUTPUT_FILENAME)
    )

    included, skipped, discovery_mode = collect_files(
        root_resolved,
        resolved_output,
        use_git=use_git,
        include_tests=include_tests,
        include_lockfiles=include_lockfiles,
        max_file_kb=max_file_kb,
        extra_excludes=extra_excludes,
    )

    bundle_text = render_bundle(root_resolved, included, skipped, discovery_mode)
    resolved_output.parent.mkdir(parents=True, exist_ok=True)
    resolved_output.write_text(bundle_text, encoding="utf-8")

    total_chars = len(bundle_text)
    total_lines = sum(f.line_count for f in included)
    return BundleResult(
        output_path=resolved_output,
        included=included,
        skipped=skipped,
        total_chars=total_chars,
        total_lines=total_lines,
        approx_tokens=total_chars // 4,
        discovery_mode=discovery_mode,
    )


def _format_size(num_bytes: int) -> str:
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    return f"{num_bytes / 1024:.1f} KB"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Gather the codebase into a single plain-text file for AI Studio.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help=(
            f"Output file path (default: <root>/{DEFAULT_OUTPUT_FILENAME}). "
            "Relative paths resolve against the current working directory."
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=REPO_ROOT,
        help=f"Repository root directory (default: {REPO_ROOT}).",
    )
    parser.add_argument(
        "--no-tests",
        action="store_true",
        help="Exclude the tests/ directory to reduce token count.",
    )
    parser.add_argument(
        "--include-lockfiles",
        action="store_true",
        help="Include dependency lockfiles such as package-lock.json.",
    )
    parser.add_argument(
        "--max-file-kb",
        type=int,
        default=1024,
        help="Skip individual files larger than this size in KB (0 = unlimited; default: 1024).",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="GLOB",
        help="Additional glob pattern to exclude (repeatable, e.g. --exclude 'scripts/*').",
    )
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="Walk the filesystem instead of using `git ls-files`.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    root = args.root.resolve()
    output_path = (
        args.output.resolve()
        if args.output is not None
        else (root / DEFAULT_OUTPUT_FILENAME)
    )

    result = bundle_codebase(
        root=root,
        output_path=output_path,
        use_git=not args.no_git,
        include_tests=not args.no_tests,
        include_lockfiles=args.include_lockfiles,
        max_file_kb=args.max_file_kb,
        extra_excludes=args.exclude,
    )

    output_size = result.output_path.stat().st_size
    print(f"Wrote codebase bundle to: {result.output_path}")
    print(
        f"Files: {len(result.included)} included, {len(result.skipped)} skipped "
        f"(discovery: {result.discovery_mode})"
    )
    print(
        f"Size:  {_format_size(output_size)} | {result.total_lines:,} source lines | "
        f"~{result.approx_tokens:,} tokens"
    )

    if result.included:
        top_files = sorted(result.included, key=lambda f: f.size_bytes, reverse=True)[:5]
        print("Largest included files:")
        for item in top_files:
            print(
                f"  - {item.rel_path} ({_format_size(item.size_bytes)}, "
                f"~{len(item.content) // 4:,} tokens)"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
