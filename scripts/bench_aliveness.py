#!/usr/bin/env python3
"""Genre-agnostic Aliveness, Interaction Density & Cost/Quality Benchmark Harness.

Usage:
  .venv/bin/python3 scripts/bench_aliveness.py --mock
  .venv/bin/python3 scripts/bench_aliveness.py --live-cheap --chapters 2
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.agents.llm_router import LLMRouter, LLMRouterConfig, ProviderResponse
from backend.core.db import Database
from backend.core.engine import SimulationEngine
from backend.core.models import ContentNode, ScalePreset

# Exact Dec 2026 pricing constants (USD per 1,000,000 tokens)
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cached": 0.03},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cached": 0.075},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50, "cached": 0.075},
}

BENCHMARK_CHAPTERS: list[tuple[str, str]] = [
    (
        "The Salt Ledger",
        (
            "Mara arrived at the harbor office an hour before low tide, carrying the sealed "
            "brass ledger her brother had left under the floorboards. The clerk, Tomas, barely "
            "glanced up until she laid the broken harbor seal beside his inkwell. 'That stamp "
            "was retired seven winters ago,' he said quietly, closing the shutter against the "
            "fog. On the third page, three cargo manifests had been crossed out in red chalk, "
            "each bearing the same missing ship name: The Glass Cormorant."
        ),
    ),
    (
        "Lanterns on Pier Four",
        (
            "By dusk, half the dockworkers knew someone had asked after The Glass Cormorant. "
            "Old Nadia cornered Mara behind the rope shed and pressed a rusted iron key into "
            "her palm. 'Your brother did not lose that ship to a storm,' Nadia whispered. 'He "
            "traded the manifest to buy someone out of the northern salt mines.' Before Mara "
            "could ask who, a lantern swung twice from the upper watchtower—the signal that "
            "the harbor magistrate had ordered Pier Four locked for the night."
        ),
    ),
    (
        "The Magistrate's Bargain",
        (
            "Magistrate Veren did not deny the crossed-out manifests. Sitting in his cold "
            "study above the breakwater, he poured two cups of bitter tea and slid a second "
            "ledger across the desk. The handwriting inside was unmistakably Mara's brother's, "
            "signed three weeks after everyone believed he had vanished. 'He asked me to keep "
            "the pier closed until the spring tide,' Veren said. 'Open that lock tonight and "
            "you undo the only deal keeping him alive.'"
        ),
    ),
    (
        "Low Water",
        (
            "At midnight Mara stood at the iron gate of Pier Four with Tomas beside her and "
            "Nadia's key cold between her fingers. Down in the dry pilings beneath the dock, "
            "a single hull lamp flickered on—green glass, not harbor amber. Tomas stepped back "
            "and reached for the alarm bell rope. 'If Veren was telling the truth, we walk "
            "away right now,' he said. Mara looked at the green light blinking twice in the "
            "dark, turned the key, and pushed the gate open."
        ),
    ),
]


class _BenchmarkMockAdapter:
    """Deterministic zero-cost adapter for structural & density verification."""

    def __init__(self) -> None:
        self._counter = 0

    async def generate(
        self,
        *,
        prompt: str,
        response_model: type[BaseModel] | None = None,
        cache_handle: Any = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        self._counter += 1
        name = response_model.__name__ if response_model is not None else ""

        if name == "_SignalExtractionOutput":
            payload = {
                "tone_maturity": 0.65,
                "volatility_potential": 0.55,
                "pacing_tempo": 0.60,
                "hook_categories": ["mystery", "character_tension", "stakes"],
                "demographic_attractors": {"mystery_readers": 0.7, "drama_fans": 0.6},
            }
        elif name == "_SpawnCohortResponse":
            req_n = 16
            for line in prompt.splitlines():
                if line.startswith("Generate exactly "):
                    toks = line.split()
                    if len(toks) >= 3 and toks[2].isdigit():
                        req_n = int(toks[2])
                    break
            users = []
            for i in range(req_n):
                idx = self._counter * 100 + i
                users.append(
                    {
                        "handle": f"reader_{idx}",
                        "display_name": f"Reader {idx}",
                        "identity_anchor": (
                            "Visual fanwork creator who loves character secrets and tense reveals."
                            if i % 5 == 0
                            else "Opinionated serial reader who tracks clues and argues over character motives."
                        ),
                        "style_fingerprint": (
                            "lowercase, crisp reactions"
                            if i % 2 == 0
                            else "direct conversational sentences"
                        ),
                        "temperament": {
                            "stubbornness": round(0.2 + (i % 5) * 0.18, 2),
                            "friction": round(0.2 + ((i + 2) % 5) * 0.18, 2),
                            "irony_shield": round(0.15 + ((i + 1) % 5) * 0.18, 2),
                            "effort": round(0.25 + ((i + 3) % 5) * 0.15, 2),
                        },
                        "current_lenses": ["mysteries", "character motives"],
                        "activity_drive": round(0.45 + (i % 5) * 0.11, 2),
                        "has_recurring_output_habit": i % 5 == 0,
                    }
                )
            payload = {"users": users}
        elif name == "_AftermathOutput":
            payload = {
                "demographic_balance": "Invested mystery and character-driven readers.",
                "dominant_vibe": "Tense speculation around the harbor ledger and Pier Four.",
                "new_memes": ["green lamp signal", "salt ledger truthers"],
                "retired_meme_ids": [],
                "fault_lines": ["Was Veren lying or protecting Mara's brother?"],
                "fanon_myths": ["Tomas secretly works for the magistrate"],
                "author_perception": "Strong suspense buildup with sharp cliffhangers.",
                "known_figure_notes": [],
                "platform_splits": {},
                "iconic_moments": [],
                "active_predictions": [],
                "user_updates": [],
                "relationship_updates": [],
                "space_culture_updates": [],
                "new_splinter_space": None,
                "new_era": None,
            }
        elif name == "_AuthenticityJudgeResult":
            payload = {
                "anti_ai_critic": 4,
                "peer_engagement": 4,
                "emergent_culture": 4,
                "voice_diversity": 4,
                "canon_grounding": 5,
                "summary": "Natural community reactions grounded in the ledger mystery.",
                "lowest_scoring_excerpts": [],
            }
        else:
            is_fanwork = "compose a single fanwork" in prompt
            payload = {
                "title": f"Pier Four reaction #{self._counter}",
                "body": f"Wait a second, that green lamp detail completely changes what Veren said (#{self._counter}).",
                "media_desc": (
                    f"Moody ink sketch of Mara unlocking Pier Four under a green hull lamp (#{self._counter})."
                    if is_fanwork
                    else None
                ),
                "tags": ["pier_four", "ledger"],
            }

        return ProviderResponse(
            text=json.dumps(payload),
            prompt_tokens=450,
            completion_tokens=90,
            cached_tokens=300 if cache_handle else 0,
        )

    async def count_tokens(self, *, text: str, **kwargs: Any) -> int:
        return max(1, len(text) // 4)

    async def create_cache(
        self,
        *,
        contents_text: str = "",
        xml_content: str = "",
        **kwargs: Any,
    ) -> tuple[str, int]:
        body = contents_text or xml_content
        return f"mock-cache-{self._counter}", max(1, len(body) // 4)

    async def delete_cache(self, cache_id: str, **kwargs: Any) -> None:
        return None


def compute_cost_usd(
    *,
    model_name: str,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
) -> float:
    rates = MODEL_PRICING_USD_PER_1M.get(
        model_name, MODEL_PRICING_USD_PER_1M["gemini-3.5-flash-lite"]
    )
    non_cached_in = max(0, input_tokens - cached_tokens)
    return (
        non_cached_in * rates["input"]
        + cached_tokens * rates["cached"]
        + output_tokens * rates["output"]
    ) / 1_000_000.0


def compute_max_depth(nodes: list[ContentNode]) -> int:
    by_id = {n.id: n for n in nodes}
    max_d = 0
    for n in nodes:
        depth = 1
        curr = n
        seen = {n.id}
        while curr.parent_id and curr.parent_id in by_id and curr.parent_id not in seen:
            seen.add(curr.parent_id)
            curr = by_id[curr.parent_id]
            depth += 1
        if depth > max_d:
            max_d = depth
    return max_d


def analyze_project(db: Database, project_id: str) -> dict[str, Any]:
    ticks = db.list_ticks(project_id)
    nodes = db.list_content_nodes(project_id)
    sim_users = db.list_sim_users(project_id, active_only=False)

    ch_ticks = [t for t in ticks if t.tick_type == "chapter_drop"]
    ch_tick_ids = {t.id for t in ch_ticks}
    ch_nodes = [n for n in nodes if n.tick_id in ch_tick_ids and not n.payload.is_megathread]

    w1_roots = [
        n
        for n in ch_nodes
        if n.stage in ("wave_1a", "wave_1b") and n.parent_id is None
    ]
    w2_interactions = [
        n
        for n in ch_nodes
        if n.stage in ("wave_2a", "wave_2b")
        and (n.parent_id is not None or n.payload.quoted_node_id is not None)
    ]
    quotes = [n for n in nodes if n.node_type == "quote"]
    fanworks = [n for n in nodes if n.node_type == "fanwork"]
    fanworks_with_media = [
        n for n in fanworks if n.payload.media_desc and n.payload.media_desc.strip()
    ]
    osmosis_users = [
        u
        for u in sim_users
        if u.reading_state is not None and u.reading_state.status == "osmosis_only"
    ]
    osmosis_pct = (len(osmosis_users) / len(sim_users) * 100.0) if sim_users else 0.0
    avg_nodes_per_ch = len(ch_nodes) / max(1, len(ch_ticks))
    avg_replies_per_w1_root = len(w2_interactions) / max(1, len(w1_roots))
    max_depth = compute_max_depth(nodes)

    return {
        "ticks": len(ticks),
        "total_nodes": len(nodes),
        "avg_nodes_per_ch": avg_nodes_per_ch,
        "w1_roots": len(w1_roots),
        "w2_interactions": len(w2_interactions),
        "avg_replies_per_w1_root": avg_replies_per_w1_root,
        "max_depth": max_depth,
        "quotes": len(quotes),
        "fanworks": len(fanworks),
        "fanworks_with_media": len(fanworks_with_media),
        "sim_users": len(sim_users),
        "osmosis_pct": osmosis_pct,
    }


async def run_mock_benchmark(num_chapters: int) -> int:
    print("=== Fandom Sim Aliveness Benchmark (--mock, $0.00) ===\n")
    presets: tuple[ScalePreset, ...] = ("obscure", "niche", "breakout")
    results: dict[str, dict[str, Any]] = {}

    with tempfile.TemporaryDirectory() as tmpdir:
        for idx, preset in enumerate(presets):
            db = Database(Path(tmpdir) / f"bench_{preset}.db")
            db.init_schema()
            router = LLMRouter(
                LLMRouterConfig(
                    max_cached_calls_per_tick=45,
                    min_explicit_cache_tokens=100,
                    retry_base_delay_seconds=0.0,
                ),
                gemini_adapter=_BenchmarkMockAdapter(),
            )
            engine = SimulationEngine(db, router, rng=random.Random(42 + idx))
            proj = db.create_project(f"Salt Ledger ({preset})", "original", preset)

            for ch_i in range(num_chapters):
                title, text = BENCHMARK_CHAPTERS[ch_i % len(BENCHMARK_CHAPTERS)]
                await engine.run_chapter_drop(
                    proj.id,
                    title=f"{title} ({ch_i + 1})",
                    raw_text=text,
                    days_since_last_chapter_override=3 if ch_i > 0 else None,
                )
            await engine.run_time_skip(proj.id, delta_days=7)
            results[preset] = analyze_project(db, proj.id)

    header = (
        f"{'Scale':<10} {'Nodes/Ch':>9} {'W1 Roots':>9} {'W2/W1':>7} "
        f"{'MaxDepth':>9} {'Quotes':>7} {'Fanworks':>10} {'Osmosis%':>9}"
    )
    print(header)
    print("-" * len(header))
    for preset in presets:
        r = results[preset]
        fw_str = f"{r['fanworks_with_media']}/{r['fanworks']}"
        print(
            f"{preset:<10} {r['avg_nodes_per_ch']:>9.1f} {r['w1_roots']:>9d} "
            f"{r['avg_replies_per_w1_root']:>7.2f} {r['max_depth']:>9d} "
            f"{r['quotes']:>7d} {fw_str:>10} {r['osmosis_pct']:>8.1f}%"
        )

    total_quotes = sum(r["quotes"] for r in results.values())
    total_fw = sum(r["fanworks"] for r in results.values())
    total_fw_media = sum(r["fanworks_with_media"] for r in results.values())

    checks: list[tuple[str, bool, str]] = [
        (
            "obscure tight-knit volume (7-16 nodes/ch)",
            7.0 <= results["obscure"]["avg_nodes_per_ch"] <= 16.0,
            f"{results['obscure']['avg_nodes_per_ch']:.1f}",
        ),
        (
            "obscure osmosis_only <= 5%",
            results["obscure"]["osmosis_pct"] <= 5.0,
            f"{results['obscure']['osmosis_pct']:.1f}%",
        ),
        (
            "niche active volume (22-42 nodes/ch)",
            22.0 <= results["niche"]["avg_nodes_per_ch"] <= 42.0,
            f"{results['niche']['avg_nodes_per_ch']:.1f}",
        ),
        (
            "niche avg replies+quotes per W1 root >= 2.0",
            results["niche"]["avg_replies_per_w1_root"] >= 2.0,
            f"{results['niche']['avg_replies_per_w1_root']:.2f}",
        ),
        (
            "niche max thread depth >= 4",
            results["niche"]["max_depth"] >= 4,
            str(results["niche"]["max_depth"]),
        ),
        (
            "niche osmosis_only <= 5%",
            results["niche"]["osmosis_pct"] <= 5.0,
            f"{results['niche']['osmosis_pct']:.1f}%",
        ),
        (
            "breakout osmosis_only > niche (>= 8%)",
            results["breakout"]["osmosis_pct"] >= 8.0
            and results["breakout"]["osmosis_pct"] > results["niche"]["osmosis_pct"],
            f"{results['breakout']['osmosis_pct']:.1f}% vs {results['niche']['osmosis_pct']:.1f}%",
        ),
        (
            "non-zero quotes & fanworks with 100% media_desc",
            total_quotes > 0 and total_fw > 0 and total_fw == total_fw_media,
            f"quotes={total_quotes}, fanworks={total_fw_media}/{total_fw}",
        ),
    ]

    print("\nScorecard:")
    all_pass = True
    for label, ok, detail in checks:
        status = "PASS" if ok else "FAIL"
        if not ok:
            all_pass = False
        print(f"  [{status}] {label} ({detail})")

    return 0 if all_pass else 1


class _LowExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    author_handle: str
    excerpt: str
    issue: str


class _AuthenticityJudgeResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    anti_ai_critic: int = Field(ge=1, le=5)
    peer_engagement: int = Field(ge=1, le=5)
    emergent_culture: int = Field(ge=1, le=5)
    voice_diversity: int = Field(ge=1, le=5)
    canon_grounding: int = Field(ge=1, le=5)
    summary: str
    lowest_scoring_excerpts: list[_LowExcerpt] = Field(default_factory=list, max_length=5)


async def run_live_cheap_benchmark(
    *,
    num_chapters: int,
    model_name: str,
    judge_model: str,
    usd_to_try: float,
    sim_adapter: Any = None,
    judge_adapter: Any = None,
) -> int:
    cfg = LLMRouterConfig.from_env()
    if sim_adapter is None and not cfg.gemini_api_key.strip():
        print("ERROR: GEMINI_API_KEY is not set in environment / .env.")
        return 1

    sim_cfg = cfg.model_copy(
        update={
            "cache_story_model": model_name,
            "discourse_model": model_name,
            "structured_json_model": model_name,
            "max_cached_calls_per_tick": 45,
        }
    )
    judge_cfg = cfg.model_copy(
        update={
            "structured_json_model": judge_model,
            "max_cached_calls_per_tick": 45,
        }
    )

    print(
        f"=== Fandom Sim Live Benchmark (--live-cheap | sim={model_name}, judge={judge_model}, "
        f"chapters={num_chapters}) ===\n"
    )

    with tempfile.TemporaryDirectory() as tmpdir:
        db = Database(Path(tmpdir) / "live_bench.db")
        db.init_schema()
        sim_router = LLMRouter(sim_cfg, gemini_adapter=sim_adapter)
        engine = SimulationEngine(db, sim_router, rng=random.Random(101))
        proj = db.create_project("The Salt Ledger", "original", "niche")

        total_usd = 0.0
        for ch_i in range(num_chapters):
            title, text = BENCHMARK_CHAPTERS[ch_i % len(BENCHMARK_CHAPTERS)]
            tick = await engine.run_chapter_drop(
                proj.id,
                title=title,
                raw_text=text,
                days_since_last_chapter_override=3 if ch_i > 0 else None,
            )
            tu = tick.metadata.token_usage
            in_tok = tu.get("prompt_tokens", 0)
            cached_tok = tu.get("cached_tokens", 0)
            out_tok = tu.get("completion_tokens", 0)
            tick_usd = compute_cost_usd(
                model_name=model_name,
                input_tokens=in_tok,
                cached_tokens=cached_tok,
                output_tokens=out_tok,
            )
            total_usd += tick_usd
            cache_hit_pct = (cached_tok / in_tok * 100.0) if in_tok > 0 else 0.0
            print(
                f"  Tick Ch {ch_i + 1}: in={in_tok:,} (cached={cached_tok:,}, {cache_hit_pct:.1f}%), "
                f"out={out_tok:,} | ${tick_usd:.5f} (~{tick_usd * usd_to_try:.2f} TL)"
            )

        ts_tick = await engine.run_time_skip(proj.id, delta_days=7)
        tu = ts_tick.metadata.token_usage
        ts_in = tu.get("prompt_tokens", 0)
        ts_cached = tu.get("cached_tokens", 0)
        ts_out = tu.get("completion_tokens", 0)
        ts_usd = compute_cost_usd(
            model_name=model_name,
            input_tokens=ts_in,
            cached_tokens=ts_cached,
            output_tokens=ts_out,
        )
        total_usd += ts_usd
        print(
            f"  Tick time_skip: in={ts_in:,}, "
            f"out={ts_out:,} | ${ts_usd:.5f} (~{ts_usd * usd_to_try:.2f} TL)"
        )

        metrics = analyze_project(db, proj.id)
        print(
            f"\nDensity: nodes/ch={metrics['avg_nodes_per_ch']:.1f}, "
            f"W2/W1={metrics['avg_replies_per_w1_root']:.2f}, "
            f"max_depth={metrics['max_depth']}, quotes={metrics['quotes']}, "
            f"fanworks={metrics['fanworks_with_media']}/{metrics['fanworks']}, "
            f"osmosis={metrics['osmosis_pct']:.1f}%"
        )

        # Build transcript sample for 1-call Authenticity LLM Judge
        nodes = db.list_content_nodes(proj.id)
        users_by_id = {u.id: u for u in db.list_users(proj.id)}
        nodes_by_id = {n.id: n for n in nodes}
        sample_lines: list[str] = []
        for n in nodes[:24]:
            if n.payload.is_megathread:
                continue
            handle = users_by_id.get(n.author_id).handle if n.author_id in users_by_id else "unknown"
            parent_ctx = ""
            if n.parent_id and n.parent_id in nodes_by_id:
                p_body = nodes_by_id[n.parent_id].payload.body[:100]
                parent_ctx = f' [replying to: "{p_body}"]'
            sample_lines.append(
                f"- ({n.platform_id}/{n.node_type}) @{handle}{parent_ctx}: {n.payload.body}"
            )

        judge_prompt = (
            "Evaluate this sample of simulated online reader posts reacting to a serialized story. "
            "Score each dimension strictly from 1 (poor) to 5 (authentic) without favoring any specific genre:\n"
            "1. anti_ai_critic: sounds like real invested community members matching the story's tone, NOT detached AI book reviewers or English-class essays.\n"
            "2. peer_engagement: replies genuinely engage with the parent post rather than ignoring it.\n"
            "3. emergent_culture: organic reuse of story-emergent phrases, shared jokes, or local community norms.\n"
            "4. voice_diversity: distinct lengths, rhythms, temperaments, and personal biases.\n"
            "5. canon_grounding: grounded in the story without hallucinations.\n"
            "Also list up to 3 lowest_scoring_excerpts with author_handle, excerpt, and issue.\n\n"
            "Sample posts:\n" + "\n".join(sample_lines)
        )
        judge_router = LLMRouter(judge_cfg, gemini_adapter=judge_adapter)
        judge_res = await judge_router.generate_structured(
            judge_prompt,
            response_model=_AuthenticityJudgeResult,
            role="structured_json",
            temperature=0.2,
        )
        if judge_res.ok and judge_res.parsed is not None:
            j = judge_res.parsed
            judge_usd = compute_cost_usd(
                model_name=judge_model,
                input_tokens=judge_res.prompt_tokens,
                cached_tokens=judge_res.cached_tokens,
                output_tokens=judge_res.completion_tokens,
            )
            total_usd += judge_usd
            avg_score = (
                j.anti_ai_critic
                + j.peer_engagement
                + j.emergent_culture
                + j.voice_diversity
                + j.canon_grounding
            ) / 5.0
            print(
                f"\nAuthenticity Judge ({judge_model}, ${judge_usd:.5f} / ~{judge_usd * usd_to_try:.2f} TL):"
            )
            print(
                f"  anti_ai_critic={j.anti_ai_critic}/5 | peer_engagement={j.peer_engagement}/5 | "
                f"emergent_culture={j.emergent_culture}/5 | voice_diversity={j.voice_diversity}/5 | "
                f"canon_grounding={j.canon_grounding}/5 | AVG={avg_score:.2f}/5"
            )
            print(f"  Summary: {j.summary}")
            if j.lowest_scoring_excerpts:
                print("  Lowest-scoring excerpts:")
                for ex in j.lowest_scoring_excerpts:
                    clean_handle = ex.author_handle.lstrip("@")
                    print(f"    - @{clean_handle}: \"{ex.excerpt}\" -> {ex.issue}")
            print(
                f"\nTotal Run Cost: ${total_usd:.5f} USD (~{total_usd * usd_to_try:.2f} TL @ {usd_to_try:.1f} TL/$)"
            )
            passed = avg_score >= 3.5 and min(
                j.anti_ai_critic,
                j.peer_engagement,
                j.emergent_culture,
                j.voice_diversity,
                j.canon_grounding,
            ) >= 3
            print(f"Overall Live Verdict: [{'PASS' if passed else 'FAIL'}]")
            return 0 if passed else 1

        print(f"ERROR: Judge call failed: {judge_res.error_detail}")
        return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Fandom Sim Aliveness & Cost Benchmark")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--mock", action="store_true", help="Run zero-cost deterministic mock benchmark")
    mode.add_argument("--live-cheap", action="store_true", help="Run low-cost live Gemini benchmark + judge")
    parser.add_argument("--chapters", type=int, default=None, help="Number of chapters to simulate")
    parser.add_argument("--model", type=str, default="gemini-3.5-flash-lite", help="Simulation model for --live-cheap")
    parser.add_argument("--judge-model", type=str, default="gemini-3.8-flash", help="Judge model for --live-cheap")
    parser.add_argument("--usd-to-try", type=float, default=38.0, help="Approx USD to TRY exchange rate")
    args = parser.parse_args()

    if args.live_cheap:
        chapters = args.chapters if args.chapters is not None else 2
        return asyncio.run(
            run_live_cheap_benchmark(
                num_chapters=chapters,
                model_name=args.model,
                judge_model=args.judge_model,
                usd_to_try=args.usd_to_try,
            )
        )

    chapters = args.chapters if args.chapters is not None else 4
    return asyncio.run(run_mock_benchmark(num_chapters=chapters))


if __name__ == "__main__":
    raise SystemExit(main())
