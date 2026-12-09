#!/usr/bin/env python3
"""Automated Quality, Coherence & Interaction Density Audit for Fandom Sim.

Usage:
    .venv/bin/python3 scripts/audit_quality.py [--db data/fandom_sim.db] [--project-id <id>] [--llm-judge]
"""

from __future__ import annotations

import argparse
import asyncio
import random
import re
import sys
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.agents.broker import (
    build_agent_prompt,
    compute_momentary_register,
    resolve_story_access,
)
from backend.agents.llm_router import LLMRouter, LLMRouterConfig
from backend.core.db import Database
from backend.core.models import ContentNode, ZeitgeistState
from backend.platforms.registry import get_registry


class _PairJudgeScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair_index: int = Field(ge=1)
    direct_relevance: int = Field(ge=1, le=5)
    persona_naturalness: int = Field(ge=1, le=5)
    register_fit: int = Field(ge=1, le=5)
    note: str = ""


class _BatchJudgeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scores: list[_PairJudgeScore] = Field(default_factory=list)


def _node_depth(node: ContentNode, nodes_by_id: dict[str, ContentNode]) -> int:
    depth = 0
    cur = node
    seen: set[str] = set()
    while cur.parent_id and cur.parent_id in nodes_by_id and cur.parent_id not in seen:
        seen.add(cur.id)
        cur = nodes_by_id[cur.parent_id]
        depth += 1
    return depth


async def _run_llm_judge(
    pairs: list[tuple[ContentNode, ContentNode, str, str]],
) -> tuple[bool, str, list[str]]:
    if not pairs:
        return True, "No (parent -> reply) pairs available to judge.", []

    router = LLMRouter(LLMRouterConfig.from_env())
    lines: list[str] = []
    for idx, (src, dst, src_handle, dst_handle) in enumerate(pairs, 1):
        lines.append(
            f"Pair {idx} [{dst.platform_id} | {dst.stage}]:\n"
            f"  PARENT (@{src_handle}): {src.payload.body[:280]}\n"
            f"  REPLY  (@{dst_handle}): {dst.payload.body[:360]}"
        )
    prompt = (
        "Score each (PARENT -> REPLY) pair from 1 (poor) to 5 (excellent) on:\n"
        "- direct_relevance: does REPLY directly engage with PARENT?\n"
        "- persona_naturalness: does REPLY sound like a real online reader (penalize shoehorned niche day-job jargon)?\n"
        "- register_fit: does length & tone fit the platform?\n\n"
        + "\n\n".join(lines)
    )
    res = await router.generate_structured(
        prompt,
        response_model=_BatchJudgeOutput,
        role="structured_json",
        temperature=0.1,
    )
    if not res.ok or res.parsed is None or not res.parsed.scores:
        return False, f"LLM judge call failed ({res.error_detail})", []

    scores = res.parsed.scores
    avg_rel = sum(s.direct_relevance for s in scores) / len(scores)
    avg_nat = sum(s.persona_naturalness for s in scores) / len(scores)
    avg_reg = sum(s.register_fit for s in scores) / len(scores)
    overall = (avg_rel + avg_nat + avg_reg) / 3.0

    low_excerpts: list[str] = []
    for s in scores:
        if min(s.direct_relevance, s.persona_naturalness, s.register_fit) <= 2:
            if 1 <= s.pair_index <= len(pairs):
                _, dst, _, dst_h = pairs[s.pair_index - 1]
                low_excerpts.append(
                    f"Pair {s.pair_index} (@{dst_h}) rel={s.direct_relevance} nat={s.persona_naturalness} "
                    f"reg={s.register_fit} ({s.note}): {dst.payload.body[:140]!r}"
                )

    summary = (
        f"n={len(scores)} | relevance={avg_rel:.2f} | naturalness={avg_nat:.2f} "
        f"| register={avg_reg:.2f} | overall={overall:.2f}/5.00"
    )
    return overall >= 3.5, summary, low_excerpts


def audit_quality(
    db_path: Path, project_id: str | None = None, *, llm_judge: bool = False
) -> int:
    if not db_path.exists():
        print(f"FAIL: Database file not found at {db_path}")
        return 1

    db = Database(db_path)
    projects = db.list_projects()
    if not projects:
        print("FAIL: No projects found in database.")
        return 1

    project = db.get_project(project_id) if project_id else projects[0]
    if project is None:
        print(f"FAIL: Project {project_id!r} not found.")
        return 1

    registry = get_registry()
    cartridges = {c.platform_id: c for c in registry.list_all()}
    ticks = db.list_ticks(project.id)
    tick_by_id = {t.id: t for t in ticks}
    nodes = db.list_content_nodes(project.id)
    nodes_by_id = {n.id: n for n in nodes}
    users = db.list_users(project.id)
    users_by_id = {u.id: u for u in users}
    spaces_by_id = {s.space_id: s for s in db.list_spaces(project.id)}

    print(f"=== Fandom Sim Quality Audit: {project.title} ({project.id[:8]}) ===")
    print(f"Day {project.sim_day} | Ch {project.last_chapter_num} | Nodes: {len(nodes)} | Ticks: {len(ticks)}\n")

    checks: list[tuple[str, bool, str]] = []

    # 1. % of latest chapter_drop tick Wave 1 root posts/threads with >= 1 reply (target >= 50%)
    chapter_ticks = [t for t in ticks if t.tick_type == "chapter_drop"]
    latest_ch_tick = chapter_ticks[-1] if chapter_ticks else None
    if latest_ch_tick is not None:
        ch_nodes = [n for n in nodes if n.tick_id == latest_ch_tick.id]
        w1_roots = [
            n
            for n in ch_nodes
            if n.parent_id is None and n.stage in ("megathread", "wave_1a", "wave_1b")
        ]
        replied_roots = set()
        for n in nodes:
            if n.parent_id is not None:
                replied_roots.add(n.root_id)
        with_reply = [r for r in w1_roots if r.id in replied_roots]
        pct = (len(with_reply) / len(w1_roots)) if w1_roots else 0.0
        per_plat = []
        for pid in sorted({r.platform_id for r in w1_roots}):
            pr = [r for r in w1_roots if r.platform_id == pid]
            pw = [r for r in pr if r.id in replied_roots]
            per_plat.append(f"{pid}:{len(pw)}/{len(pr)}")
        checks.append(
            (
                "Latest chapter_drop Wave 1 root reply coverage (>= 50%)",
                len(w1_roots) > 0 and pct >= 0.50,
                f"{len(with_reply)}/{len(w1_roots)} ({pct:.0%}) [{', '.join(per_plat)}]",
            )
        )
    else:
        checks.append(
            ("Latest chapter_drop Wave 1 root reply coverage (>= 50%)", False, "no chapter_drop ticks")
        )

    # 2. Nested comment depth on nested_tree platforms (max_depth >= 3, comment-to-comment > 0)
    nested_plats = {c.platform_id for c in cartridges.values() if c.topology == "nested_tree"}
    nested_nodes = [n for n in nodes if n.platform_id in nested_plats]
    max_nested_depth = max((_node_depth(n, nodes_by_id) for n in nested_nodes), default=0)
    c2c_replies = sum(
        1
        for n in nested_nodes
        if n.parent_id is not None and n.parent_id != n.root_id
    )
    checks.append(
        (
            "Nested-tree comment depth (max_depth >= 3, c2c > 0)",
            max_nested_depth >= 3 and c2c_replies > 0,
            f"max_depth={max_nested_depth}, comment_to_comment_replies={c2c_replies}",
        )
    )

    # 3. Zero stale cross-chapter caught_up replies inside chapter_drop ticks
    tick_index_by_id = {t.id: idx for idx, t in enumerate(ticks)}
    stale_replies: list[str] = []
    post_catchup_legacy: list[str] = []
    for n in nodes:
        t = tick_by_id.get(n.tick_id)
        if not t or t.tick_type != "chapter_drop" or n.stage not in ("wave_2a", "wave_2b"):
            continue
        target_id = n.parent_id or n.payload.quoted_node_id
        if not target_id or target_id not in nodes_by_id:
            continue
        target_node_obj = nodes_by_id[target_id]
        target_tick = tick_by_id.get(target_node_obj.tick_id)
        if not target_tick or target_tick.id == t.id:
            continue
        if target_node_obj.node_type == "fanwork" or target_tick.tick_type == "time_skip":
            continue

        snap_caught_up = t.metadata.cache_stats.get("caught_up_user_ids")
        if isinstance(snap_caught_up, list):
            if n.author_id in snap_caught_up:
                stale_replies.append(f"{n.id[:8]}(ch{t.chapter_num}->ch{target_tick.chapter_num})")
        else:
            u = users_by_id.get(n.author_id)
            if not u or not u.reading_state or u.reading_state.status != "caught_up":
                continue
            t_idx = tick_index_by_id.get(t.id, -1)
            later_mutating = any(
                lt.tick_type in ("time_skip", "chapter_drop")
                for lt in ticks[t_idx + 1 :]
            )
            if later_mutating:
                post_catchup_legacy.append(
                    f"{n.id[:8]}(ch{t.chapter_num}->ch{target_tick.chapter_num})"
                )
            else:
                stale_replies.append(
                    f"{n.id[:8]}(ch{t.chapter_num}->ch{target_tick.chapter_num})"
                )
    stale_detail = f"stale={stale_replies or 'none'}"
    if post_catchup_legacy:
        stale_detail += f" (legacy_post_catchup={len(post_catchup_legacy)})"
    checks.append(
        (
            "Zero stale cross-chapter caught_up Wave 2 replies",
            len(stale_replies) == 0,
            stale_detail,
        )
    )

    # 4. Zero replies_count drift vs actual SQLite graph
    direct_counts: Counter[str] = Counter()
    subtree_counts: Counter[str] = Counter()
    for n in nodes:
        if n.parent_id is not None:
            direct_counts[n.parent_id] += 1
        if n.id != n.root_id:
            subtree_counts[n.root_id] += 1
    drift_nodes: list[str] = []
    for n in nodes:
        cart = cartridges.get(n.platform_id)
        if not cart:
            continue
        expected = (
            subtree_counts[n.id]
            if (cart.replies_count_mode == "subtree" and n.id == n.root_id)
            else direct_counts[n.id]
        )
        if n.metrics.replies_count != expected:
            drift_nodes.append(f"{n.id[:8]}({n.metrics.replies_count}!={expected})")
    checks.append(
        (
            "Zero replies_count drift vs SQLite graph",
            len(drift_nodes) == 0,
            f"drifted={len(drift_nodes)} ({drift_nodes[:5] or 'none'})",
        )
    )

    # 5. Average Wave 2 reply prompt char count <= 3,000 chars (before chapter XML)
    zg_rec = db.get_zeitgeist(project.id)
    zg = zg_rec.state if zg_rec else ZeitgeistState()
    eras = db.list_eras(project.id)
    handle_by_id = {u.id: u.handle for u in users}
    roles_by_id = {u.id: u.account_role for u in users}
    w2_reply_nodes = [
        n for n in nodes if n.stage in ("wave_2a", "wave_2b", "reactive_wave") and n.parent_id in nodes_by_id
    ][:10]
    prompt_lens: list[int] = []
    for rn in w2_reply_nodes:
        u = users_by_id.get(rn.author_id)
        if not u or u.temperament is None:
            continue
        cart = cartridges.get(rn.platform_id)
        sp = spaces_by_id.get(rn.space_id)
        if not cart or not sp:
            continue
        target = nodes_by_id[rn.parent_id]  # type: ignore[index]
        access = resolve_story_access(
            u,
            current_chapter_num=max(1, project.last_chapter_num),
            wave_stage=rn.stage,
            full_story_cache=None,
            checkpoint_cache=None,
            checkpoint_k=None,
            latest_chapter=None,
            project=project,
            force_detached=True,
            rng=random.Random(1),
        )
        reg = compute_momentary_register(u, cart, rng=random.Random(1))
        bp = build_agent_prompt(
            db=db,
            project=project,
            user=u,
            cartridge=cart,
            space=sp,
            node_type="reply",
            wave_stage=rn.stage,
            current_chapter_num=max(1, project.last_chapter_num),
            current_sim_day=project.sim_day,
            current_tick_id=rn.tick_id,
            zeitgeist=zg,
            story_access=access,
            register=reg,
            target_node=target,
            relationships=db.list_relationships_for_user(project.id, u.id),
            handle_by_id=handle_by_id,
            author_roles_by_id=roles_by_id,
            eras=eras,
        )
        prompt_lens.append(len(bp.prompt))
    avg_prompt = (sum(prompt_lens) / len(prompt_lens)) if prompt_lens else 0.0
    checks.append(
        (
            "Average Wave 2 reply prompt size <= 3,000 chars",
            avg_prompt <= 3000.0,
            f"avg={avg_prompt:.0f} chars across {len(prompt_lens)} sample(s)",
        )
    )

    # 6-9. Dead-Internet realism checks (short-form platforms detected via effort_delta < 0)
    sf_plats = {
        c.platform_id
        for c in cartridges.values()
        if float(c.temperament_modifiers.get("effort_delta", 0.0)) < 0.0
    }
    sim_nodes = [
        n
        for n in nodes
        if not n.payload.is_megathread
        and n.node_type != "mod_notice"
        and n.status != "removed"
        and users_by_id.get(n.author_id) is not None
        and users_by_id[n.author_id].account_role == "sim"
    ]
    sf_sim_nodes = [n for n in sim_nodes if n.platform_id in sf_plats]

    if sf_sim_nodes:
        short_cnt = sum(1 for n in sf_sim_nodes if len(n.payload.body.split()) < 12)
        short_pct = short_cnt / len(sf_sim_nodes)
        checks.append(
            (
                "Short-form posts under 12 words (>= 25%)",
                short_pct >= 0.25,
                f"{short_cnt}/{len(sf_sim_nodes)} ({short_pct:.1%})",
            )
        )
        semi_cnt = sum(1 for n in sf_sim_nodes if ";" in n.payload.body)
        semi_pct = semi_cnt / len(sf_sim_nodes)
        checks.append(
            (
                "Short-form semicolon rate (<= 3%)",
                semi_pct <= 0.03,
                f"{semi_cnt}/{len(sf_sim_nodes)} ({semi_pct:.1%})",
            )
        )
    else:
        checks.append(
            ("Short-form posts under 12 words (>= 25%)", True, "no short-form sim posts")
        )
        checks.append(
            ("Short-form semicolon rate (<= 3%)", True, "no short-form sim posts")
        )

    if sim_nodes:
        hon_cnt = sum(
            1
            for n in sim_nodes
            if re.match(r"^\s*honestly\b", n.payload.body, re.IGNORECASE)
        )
        hon_pct = hon_cnt / len(sim_nodes)
        checks.append(
            (
                "'Honestly' opener rate (<= 8%)",
                hon_pct <= 0.08,
                f"{hon_cnt}/{len(sim_nodes)} ({hon_pct:.1%})",
            )
        )
    else:
        checks.append(("'Honestly' opener rate (<= 8%)", True, "no sim posts"))

    active_sim_count = sum(
        1 for u in users if u.account_role == "sim" and not u.is_dormant
    )
    if latest_ch_tick is not None:
        plat_ids = sorted(cartridges.keys())
        per_ch_plat_counts: dict[str, list[int]] = {pid: [] for pid in plat_ids}
        for ct in chapter_ticks:
            ct_sim = [n for n in sim_nodes if n.tick_id == ct.id]
            for pid in plat_ids:
                per_ch_plat_counts[pid].append(
                    len({n.author_id for n in ct_sim if n.platform_id == pid})
                )
        latest_sim = [n for n in sim_nodes if n.tick_id == latest_ch_tick.id]
        latest_unique = len({n.author_id for n in latest_sim})
        latest_by_plat = ", ".join(
            f"{pid}:{len({n.author_id for n in latest_sim if n.platform_id == pid})}"
            for pid in plat_ids
        )
        avg_by_plat = ", ".join(
            f"{pid}:{(sum(vals) / len(vals)):.1f}"
            for pid, vals in per_ch_plat_counts.items()
            if vals
        )
        min_unique = min(12, max(3, round(active_sim_count * 0.40)))
        checks.append(
            (
                f"Unique active authors per chapter (>= {min_unique})",
                latest_unique >= min_unique,
                f"latest={latest_unique} [{latest_by_plat}] | avg_per_ch=[{avg_by_plat}]",
            )
        )
    else:
        checks.append(
            ("Unique active authors per chapter", False, "no chapter_drop ticks")
        )

    # Optional --llm-judge
    low_excerpts: list[str] = []
    if llm_judge:
        latest_ids = {t.id for t in ticks[-2:]}
        judge_pairs: list[tuple[ContentNode, ContentNode, str, str]] = []
        for n in reversed(nodes):
            if n.tick_id not in latest_ids:
                continue
            src = (
                nodes_by_id.get(n.parent_id)
                if n.parent_id
                else (nodes_by_id.get(n.payload.quoted_node_id) if n.payload.quoted_node_id else None)
            )
            if src is None:
                continue
            u_s = users_by_id.get(src.author_id)
            u_d = users_by_id.get(n.author_id)
            judge_pairs.append((src, n, u_s.handle if u_s else "?", u_d.handle if u_d else "?"))
            if len(judge_pairs) >= 12:
                break
        ok_j, j_summary, low_excerpts = asyncio.run(_run_llm_judge(judge_pairs))
        checks.append(("LLM Judge Coherence & Naturalness (>= 3.5/5)", ok_j, j_summary))

    print("--- Quality Scorecard ---")
    all_ok = True
    for name, passed, detail in checks:
        tag = "PASS" if passed else "FAIL"
        if not passed:
            all_ok = False
        print(f"  [{tag}] {name}: {detail}")

    if low_excerpts:
        print("\n--- Low-Scoring Excerpts (<= 2) ---")
        for ex in low_excerpts:
            print(f"  - {ex}")

    return 0 if all_ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Quality & Interaction Density Audit")
    parser.add_argument("--db", type=Path, default=REPO_ROOT / "data" / "fandom_sim.db")
    parser.add_argument("--project-id", type=str, default=None)
    parser.add_argument("--llm-judge", action="store_true", help="Run 1 batched LLM coherence judge call")
    args = parser.parse_args()
    return audit_quality(args.db, args.project_id, llm_judge=args.llm_judge)


if __name__ == "__main__":
    raise SystemExit(main())
