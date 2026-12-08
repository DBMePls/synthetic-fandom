#!/usr/bin/env python3
"""Automated DB audit script for Fandom Sim live runs.

Usage:
    .venv/bin/python3 scripts/audit_run.py [--db data/fandom_sim.db] [--project-id <id>]
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

# Ensure repo root is importable when invoked as a script
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.core.db import Database
from backend.core.models import CANONICAL_STAGES
from backend.platforms.registry import get_registry


def audit_project(db_path: Path, project_id: str | None = None) -> int:
    if not db_path.exists():
        print(f"FAIL: Database file not found at {db_path}")
        return 1

    db = Database(db_path)
    projects = db.list_projects()
    if not projects:
        print("FAIL: No projects found in database.")
        return 1

    if project_id is not None:
        project = db.get_project(project_id)
        if project is None:
            print(f"FAIL: Project {project_id!r} not found.")
            return 1
    else:
        project = projects[0]

    print(f"=== Fandom Sim Audit: {project.title} ({project.id}) ===")
    print(
        f"Scale: {project.scale_preset} | Work: {project.work_type} | "
        f"Day: {project.sim_day} | Last Chapter: {project.last_chapter_num} | "
        f"Vis: {project.dynamics.visibility:.2%} | Est Readers: {project.dynamics.active_reader_est}"
    )
    print()

    checks: list[tuple[str, bool, str]] = []

    ticks = db.list_ticks(project.id)
    spaces = db.list_spaces(project.id, active_only=True)
    nodes = db.list_content_nodes(project.id)
    sim_users = db.list_sim_users(project.id, active_only=False)
    sim_by_id = {u.id: u for u in sim_users}
    zg_rec = db.get_zeitgeist(project.id)

    # 1. Ticks completed + canonical last_completed_stage + zero orphaned nodes
    bad_ticks: list[str] = []
    orphan_count = 0
    for t in ticks:
        stages = CANONICAL_STAGES[t.tick_type]
        if t.status != "completed" or t.last_completed_stage != stages[-1]:
            bad_ticks.append(f"{t.id[:8]}({t.status}/{t.last_completed_stage})")
        if t.last_completed_stage in stages:
            idx = stages.index(t.last_completed_stage)
            after_stages = set(stages[idx + 1 :])
            if after_stages:
                orphan_count += sum(
                    1 for n in nodes if n.tick_id == t.id and n.stage in after_stages
                )
    checks.append(
        (
            "Ticks completed & zero orphans",
            len(ticks) > 0 and not bad_ticks and orphan_count == 0,
            f"{len(ticks)} tick(s), bad={bad_ticks or 'none'}, orphans={orphan_count}",
        )
    )

    # 2. Node breakdown
    by_plat = Counter(n.platform_id for n in nodes)
    by_space = Counter(n.space_id for n in nodes)
    by_stage = Counter(n.stage for n in nodes)
    by_type = Counter(n.node_type for n in nodes)
    print("--- Node Breakdown ---")
    print(f"Total nodes: {len(nodes)}")
    print(f"  By platform : {dict(by_plat)}")
    print(f"  By space    : {dict(by_space)}")
    print(f"  By stage    : {dict(by_stage)}")
    print(f"  By node_type: {dict(by_type)}")
    print()

    # 3. Megathread net score >= 0
    megathreads = [n for n in nodes if n.payload.is_megathread]
    neg_megas = []
    for m in megathreads:
        net = m.metrics.likes - (m.metrics.dislikes or 0)
        if net < 0:
            neg_megas.append(f"{m.space_id}(net={net})")
    checks.append(
        (
            "Megathread net score >= 0",
            not neg_megas,
            f"{len(megathreads)} megathread(s), negative={neg_megas or 'none'}",
        )
    )

    # 4. Every active space has non-empty local_culture_note + platform_splits populated
    empty_spaces = [s.space_id for s in spaces if not s.local_culture_note.strip()]
    has_splits = bool(zg_rec and zg_rec.state.platform_splits)
    checks.append(
        (
            "Active spaces local_culture_note populated",
            len(spaces) > 0 and not empty_spaces,
            f"{len(spaces) - len(empty_spaces)}/{len(spaces)} populated, empty={empty_spaces or 'none'}",
        )
    )
    checks.append(
        (
            "Zeitgeist platform_splits populated",
            has_splits,
            f"keys={sorted(zg_rec.state.platform_splits.keys()) if zg_rec else []}",
        )
    )

    # 5. Zero @@ or leading-@ handles in zeitgeist_state
    bad_handles: list[str] = []
    if zg_rec is not None:
        for ref in [*zg_rec.state.iconic_moments, *zg_rec.state.active_predictions]:
            if ref.author_handle.startswith("@") or "@@" in ref.author_handle:
                bad_handles.append(ref.author_handle)
        for kf in zg_rec.state.known_figures:
            if kf.handle.startswith("@") or "@@" in kf.handle:
                bad_handles.append(kf.handle)
    checks.append(
        (
            "Zero leading-@ / @@ handles in zeitgeist_state",
            not bad_handles,
            f"bad_handles={bad_handles or 'none'}",
        )
    )

    # 6. Knowledge walls: zero non-caught_up in Chapter N megathread + valid reading_states
    mega_ids = {m.id for m in megathreads}
    mega_leaks: list[str] = []
    for n in nodes:
        if n.parent_id in mega_ids and n.author_id in sim_by_id:
            u = sim_by_id[n.author_id]
            if u.reading_state is None or u.reading_state.status != "caught_up":
                mega_leaks.append(f"@{u.handle}({u.reading_state.status if u.reading_state else 'none'})")

    invalid_rs: list[str] = []
    for u in sim_users:
        if u.reading_state is None:
            invalid_rs.append(f"@{u.handle}(None)")
            continue
        try:
            u.reading_state.validate_against_chapter(project.last_chapter_num)
        except ValueError as exc:
            invalid_rs.append(f"@{u.handle}({exc})")

    checks.append(
        (
            "Knowledge walls (megathread & reading_state bounds)",
            not mega_leaks and not invalid_rs,
            f"megathread_leaks={mega_leaks or 'none'}, invalid_reading_states={invalid_rs or 'none'}",
        )
    )

    # 7. Token & cache telemetry summary
    print("--- Token & Cache Telemetry ---")
    cache_check_ok = True
    cache_check_notes: list[str] = []
    total_provider_errors = 0
    for t in ticks:
        tu = t.metadata.token_usage
        cs = t.metadata.cache_stats
        p_tok = tu.get("prompt_tokens", 0)
        c_tok = tu.get("cached_tokens", 0)
        o_tok = tu.get("completion_tokens", 0)
        c_calls = tu.get("cached_calls_used", 0)
        p_errs = tu.get("provider_error_skips", 0)
        total_provider_errors += p_errs
        max_story = int(cs.get("max_story_tokens", 0) or 0)
        created = int(cs.get("explicit_caches_created", 0) or 0)
        evicted = int(cs.get("explicit_caches_evicted", 0) or 0)
        hit_rate = (c_tok / p_tok) if p_tok > 0 else 0.0
        print(
            f"  Tick {t.id[:8]} (Ch {t.chapter_num}): "
            f"tokens={p_tok} in / {c_tok} cached ({hit_rate:.1%}) / {o_tok} out | "
            f"cached_calls={c_calls} | caches={created} created/{evicted} evicted | "
            f"max_story_tokens={max_story} | provider_err_skips={p_errs}"
        )
        if max_story >= 4096 and created > 0 and c_tok == 0:
            cache_check_ok = False
            cache_check_notes.append(f"tick {t.id[:8]} created explicit cache but cached_tokens==0")
        if created != evicted:
            cache_check_ok = False
            cache_check_notes.append(f"tick {t.id[:8]} leaked cache ({created}!={evicted})")
    print()

    checks.append(
        (
            "Zero provider_error_skips & clean cache lifecycle",
            total_provider_errors == 0 and cache_check_ok,
            f"provider_error_skips={total_provider_errors}, cache_notes={cache_check_notes or 'ok'}",
        )
    )

    # 8. Phase 2 invariants: relationships Top-6, root-only locked, active mods on moderation spaces
    rels = db.list_project_relationships(project.id)
    rel_counts: Counter[str] = Counter(r.user_a_id for r in rels)
    over_cap = {uid: cnt for uid, cnt in rel_counts.items() if cnt > 6}
    self_rels = [r for r in rels if r.user_a_id == r.user_b_id]
    non_sim_a = [
        r.user_a_id
        for r in rels
        if r.user_a_id not in sim_by_id
    ]
    checks.append(
        (
            "Relationships Top-6 cap & directed sim invariants",
            not over_cap and not self_rels and not non_sim_a,
            f"total={len(rels)}, over_cap={over_cap or 'none'}, self_rels={len(self_rels)}",
        )
    )

    bad_locks = [
        n.id
        for n in nodes
        if n.status == "locked" and (n.id != n.root_id or n.parent_id is not None)
    ]
    checks.append(
        (
            "Root-only locked status invariant",
            not bad_locks,
            f"locked_roots={sum(1 for n in nodes if n.status == 'locked')}, non_root_locks={bad_locks or 'none'}",
        )
    )

    registry = get_registry()
    active_sims = [u for u in sim_users if not u.is_dormant]
    unmodded_spaces: list[str] = []
    for sp in spaces:
        cart = registry.get(sp.platform_id)
        if cart.supports_moderation:
            has_mod = any(sp.space_id in u.is_mod_spaces for u in active_sims)
            if not has_mod and active_sims:
                unmodded_spaces.append(sp.space_id)
    checks.append(
        (
            "Active moderation-capable spaces have active sim moderators",
            not unmodded_spaces,
            f"unmodded={unmodded_spaces or 'none'}",
        )
    )

    eras = db.list_eras(project.id)
    splinters = [s for s in spaces if not s.is_default]
    cross_refs = [
        n
        for n in nodes
        if n.payload.quoted_platform_id is not None
        and n.payload.quoted_platform_id != n.platform_id
    ]
    kf_count = len(zg_rec.state.known_figures) if zg_rec else 0
    print("--- Phase 2 Community Summary ---")
    print(
        f"  known_figures={kf_count} | relationships={len(rels)} | eras={len(eras)} | "
        f"splinter_spaces={len(splinters)} | locked_threads={sum(1 for n in nodes if n.status == 'locked')} | "
        f"cross_platform_refs={len(cross_refs)}"
    )
    print()

    print("--- Audit Results ---")
    all_passed = True
    for name, passed, detail in checks:
        status = "PASS" if passed else "FAIL"
        if not passed:
            all_passed = False
        print(f"  [{status}] {name}: {detail}")

    return 0 if all_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit a Fandom Sim SQLite database.")
    parser.add_argument(
        "--db",
        type=Path,
        default=REPO_ROOT / "data" / "fandom_sim.db",
        help="Path to SQLite database (default: data/fandom_sim.db)",
    )
    parser.add_argument(
        "--project-id",
        type=str,
        default=None,
        help="Optional project_id to audit (defaults to most recent project)",
    )
    args = parser.parse_args()
    return audit_project(args.db, args.project_id)


if __name__ == "__main__":
    raise SystemExit(main())
