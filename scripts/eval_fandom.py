#!/usr/bin/env python3
"""Fast, Transparent Evaluation, Feed Dump & Blind A/B Preparation Harness for Fandom Sim.

Usage:
  .venv/bin/python3 scripts/eval_fandom.py --run-name 00_baseline
  .venv/bin/python3 scripts/eval_fandom.py --run-name 00_baseline --presets niche --chapters 2 --concurrency 8
  .venv/bin/python3 scripts/eval_fandom.py --run-name test_mock --mock
  .venv/bin/python3 scripts/eval_fandom.py --prepare-ab 00_baseline 01_batched_ecology
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import re
import shutil
import statistics
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.agents.llm_router import (
    GeminiProviderAdapter,
    LLMRouter,
    LLMRouterConfig,
    ProviderResponse,
)
from backend.core.db import Database
from backend.core.engine import SimulationEngine
from backend.core.importer import split_manuscript_into_chapters
from backend.core.models import ContentNode, ScalePreset, SimulationTick, User

EVAL_RUNS_DIR = ROOT_DIR / "eval_runs"
AB_BLIND_DIR = EVAL_RUNS_DIR / "_ab_blind"
FIXTURES_DIR = ROOT_DIR / "data" / "eval_fixtures"
SETTINGS_PATH = ROOT_DIR / "data" / "settings.json"

# Exact Dec 2026 pricing constants (USD per 1,000,000 tokens)
MODEL_PRICING_USD_PER_1M: dict[str, dict[str, float]] = {
    "gemini-3.5-flash-lite": {"input": 0.30, "output": 2.50, "cached": 0.03},
    "gemini-3.8-flash": {"input": 0.75, "output": 3.75, "cached": 0.075},
    "gemini-4-hydrogen": {"input": 1.50, "output": 7.50, "cached": 0.075},
}

PRESET_SEEDS: dict[str, int] = {
    "niche": 101,
    "breakout": 202,
    "obscure": 303,
    "mid": 404,
}

_WORD_RE = re.compile(r"[a-z0-9']+")
_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from",
        "has", "have", "he", "her", "his", "i", "in", "is", "it", "its", "just",
        "me", "my", "not", "of", "on", "or", "our", "she", "so", "that", "the",
        "their", "them", "they", "this", "to", "was", "we", "were", "with",
        "you", "your",
    }
)


# ---------------------------------------------------------------------------
# Fallback Realistic Multi-Scene Fixture (>= 1,500 words across 3 chapters)
# ---------------------------------------------------------------------------

def _build_fallback_chapters() -> list[dict[str, Any]]:
    ch1_scenes = [
        (
            "The tide at Port Veren went out three hours early on the night the bell tower cracked. "
            "Nobody on the lower wharves noticed the water line first; they noticed the smell of wet "
            "iron rising through the pilings, sharp enough to make the night watchmen tie rags over "
            "their mouths. Mara stood beside the customs crane with her brother's brass ledger tucked "
            "under her coat and counted the lanterns moving along the breakwater. Seven lights meant "
            "the harbor magistrate had called out the customs cutters. Eight meant someone had already "
            "broken the chain across Pier Four.\n\n"
            "She counted nine.\n\n"
            "Inside the harbor office, the clerk Tomas did not look up when the door swung shut. He "
            "kept scraping dried red wax off a shipping manifest with the dull edge of a penknife, his "
            "fingers stained dark at the knuckles. 'We are closed until first bell,' he said without "
            "lifting his eyes. 'And if you are here about the salt tax, tell your factor to take it "
            "up with the guild.'\n\n"
            "Mara set the brass ledger on his desk. The broken harbor seal sat beside it, split cleanly "
            "through the crown. Tomas froze with the knife half-raised. For five full seconds the only "
            "sound in the room was the rain ticking against the leaded glass and the distant groan of "
            "the drydock chains.\n\n"
            "'That stamp was retired seven winters ago,' Tomas said quietly. He stood, walked to the "
            "window, and latched the wooden shutter from the inside. 'Where did you pull that from, "
            "girl?'\n\n"
            "'Under the floorboards of the rope loft,' Mara said. 'Right where Julian left it the "
            "night his cutter supposedly went down on the outer shoals.' She opened the ledger to the "
            "third page and spun it around. Three cargo manifests had been crossed out in red chalk, "
            "each bearing the same missing vessel name: The Glass Cormorant. Beside the third entry, "
            "someone had written a date two weeks after Julian's funeral, followed by a list of "
            "names that belonged to prisoners sent north to the brine pits.\n\n"
            "Tomas rubbed his jaw, leaving a smudge of soot across his chin. 'Your brother was a "
            "stubborn fool,' he muttered. 'He thought he could buy people out of the pits by trading "
            "bonded cargo off the books. Do you have any idea what Magistrate Veren does to clerks "
            "who lose a manifest?'\n\n"
            "'I know what he did to my brother,' Mara said. 'Now tell me why there are nine lanterns "
            "on Pier Four tonight.'"
        ),
        (
            "Outside, the rain had thickened into a cold squall that drove the dockworkers under the "
            "tarped eaves of the fish market. Old Nadia caught Mara by the sleeve behind the rope shed "
            "before she had walked twenty paces from the customs door. Nadia's hands were scarred white "
            "from forty years of hauling hemp line, and her grip felt like iron wire.\n\n"
            "'You showed Tomas the book,' Nadia hissed. It was not a question.\n\n"
            "'He recognized the stamp.'\n\n"
            "'Of course he recognized it. He carved the replacement.' Nadia glanced down the alley "
            "toward the watchtower, where a single amber lantern hung motionless in the mist. She "
            "pressed a rusted iron key into Mara's palm and closed Mara's fingers over it. 'Listen to "
            "me carefully. Your brother did not lose The Glass Cormorant to a storm, and he did not "
            "trade the cargo for coin. He traded the ship's papers to get a witness off the northern "
            "barge before the spring assizes. If you walk onto Pier Four carrying that ledger, the "
            "magistrate will not arrest you. He will simply lock the gate and wait for the tide.'\n\n"
            "Before Mara could ask who the witness was, the amber lantern in the upper watchtower "
            "swung twice—slowly, deliberately—and then went dark. Somewhere down by the dry pilings, "
            "iron teeth clanked as the harbor chain began to rise."
        ),
    ]
    ch2_scenes = [
        (
            "Magistrate Veren received visitors in a cold stone study above the breakwater where the "
            "windows never rattled, no matter how hard the gale blew off the bay. He did not look like "
            "a man who ordered piers locked at midnight. He wore a plain wool coat, poured two cups of "
            "bitter green tea without asking whether Mara wanted any, and did not once glance at the "
            "guards standing outside the oak door.\n\n"
            "'You have your brother's habit of walking into rooms without an exit,' Veren said, "
            "sliding a cup across the blotter. 'Sit down, Mara. You are dripping salt water onto "
            "my rugs.'\n\n"
            "Mara stayed standing. 'The Glass Cormorant never sank.'\n\n"
            "'No,' Veren agreed easily. 'She was renamed, repainted in grey lead, and moored under "
            "a false charter at the eastern slip. Which you would already know if Tomas had been "
            "brave enough to tell you the whole story.' He reached into his desk drawer and laid a "
            "second ledger beside the teapot—identical in brass binding, heavier with damp. 'Open "
            "the back page.'\n\n"
            "Mara hesitated, then flipped the cover. The handwriting inside was unmistakably Julian's, "
            "slanted hard to the left the way he wrote when his fingers were cold. The ink was dated "
            "three weeks after everyone in Port Veren had watched an empty pine box lowered into the "
            "cliffside cemetery. At the bottom sat a single line: Keep Pier Four shut until the spring "
            "tide, or the barge brings the wrong man back.\n\n"
            "'He wrote this to you?' Mara asked, her voice barely steady.\n\n"
            "'He wrote it to the only office in this town with enough soldiers to hold the iron gate,' "
            "Veren said. He took a slow sip of tea. 'Your brother discovered that the witness he "
            "smuggled out of the brine pits was not a wrongly accused bookkeeper. The man was an "
            "arsonist who burned two granaries in the capital and still carries the guild's cipher "
            "keys in his head. Julian hid him in the hull beneath Pier Four to keep the harbor guild "
            "from silencing him—and then realized the man had no intention of testifying. Open that "
            "lock tonight, Mara, and you undo the only bargain keeping your brother alive.'"
        ),
        (
            "When Mara stepped back into the street, Tomas was waiting under the awning of the "
            "chandler's shop, his coat collar pulled up to his ears. He looked smaller in the rain.\n\n"
            "'He showed you the second book,' Tomas said.\n\n"
            "'Why didn't you tell me Julian was still alive?'\n\n"
            "'Because if you knew, you would do exactly what you are about to do.' Tomas stepped "
            "into the lamplight, and for the first time Mara saw the fresh bruise darkening along "
            "his cheekbone. 'Veren's men came through the customs office twenty minutes after you "
            "left. They didn't ask about the manifest. They asked whether Nadia still had the spare "
            "key to the lower gate.'\n\n"
            "Mara's hand tightened inside her pocket around the rusted iron teeth. 'Veren said the "
            "man under the pier is an arsonist.'\n\n"
            "'Veren says whatever keeps the guild ships moving,' Tomas snapped. 'I forged the "
            "replacement seal three years ago because Veren threatened to send my sister to the "
            "pits. You want to know who is really down there? Look at the color of the hull lamp "
            "at low water. Harbor amber means Veren's men got there first. Green glass means Julian "
            "is still holding the deck.'"
        ),
    ]
    ch3_scenes = [
        (
            "Midnight came with a dead calm that felt worse than the storm. The wind dropped all at "
            "once, leaving the bay flat as pewter and every footstep on the wet planks loud enough "
            "to carry across the water. Mara reached the iron gate of Pier Four with Tomas three "
            "paces behind her and Nadia's key cold between her fingers. No guards stood at the "
            "turnstile. That alone made Tomas stop dead.\n\n"
            "'This is wrong,' he whispered. 'There are always two cutters on the inner boom.'\n\n"
            "'They pulled back to the breakwater,' Mara said, pointing toward the distant ring of "
            "lanterns closing like a fist around the harbor mouth. 'Veren isn't guarding the gate. "
            "He's waiting to see who unlocks it.'\n\n"
            "She leaned over the stone parapet and stared down into the dry pilings beneath the "
            "dock. The water had receded farther than anyone in living memory had seen, exposing "
            "black timber ribs crusted with mussels and the tilted keel of a grey-painted cutter "
            "wedged between two stone piers. For a long minute nothing moved below.\n\n"
            "Then a single hull lamp flickered on—green glass, not harbor amber. It blinked twice, "
            "went dark for three heartbeats, and blinked once more.\n\n"
            "Tomas stepped back and caught the frayed rope of the harbor alarm bell. His knuckles "
            "were white. 'If Veren was telling the truth about the ledger, we walk away right now,' "
            "he said, his voice cracking. 'One pull on this rope brings the watch, and nobody dies "
            "in the mud.'\n\n"
            "'If you pull that rope, Julian never walks off that boat,' Mara said. She slid Nadia's "
            "key into the rusted lock. It fought her for half a turn, screeching loud enough to "
            "startle a gull off the crane arm, then gave with a heavy iron clack.\n\n"
            "Before she could push the gate wide, a boot heel struck the cobblestones behind them. "
            "Old Nadia stepped out of the fog—not empty-handed, and not alone. Two men in the "
            "guild's oiled leather coats flanked her, their lanterns hooded, their eyes fixed not "
            "on Mara, but on the brass ledger sticking out of Tomas's coat pocket.\n\n"
            "'I told you not to bring the clerk,' Nadia said softly. 'Now step away from the gate, "
            "Mara. The bargain was never with Veren.'"
        ),
    ]
    return [
        {"title": "Chapter 1: The Salt Ledger", "raw_text": "\n\n".join(ch1_scenes), "word_count": len("\n\n".join(ch1_scenes).split()), "author_note": ""},
        {"title": "Chapter 2: The Magistrate's Bargain", "raw_text": "\n\n".join(ch2_scenes), "word_count": len("\n\n".join(ch2_scenes).split()), "author_note": ""},
        {"title": "Chapter 3: Low Water", "raw_text": "\n\n".join(ch3_scenes), "word_count": len("\n\n".join(ch3_scenes).split()), "author_note": ""},
    ]


def load_eval_chapters(fixtures_dir: Path = FIXTURES_DIR, min_chapters: int = 3) -> tuple[str, list[dict[str, Any]]]:
    """Load real chapters from data/eval_fixtures/ or fall back to realistic multi-scene chapters."""
    if fixtures_dir.is_dir():
        candidates = sorted(
            [p for p in fixtures_dir.iterdir() if p.is_file() and p.suffix.lower() in (".txt", ".md")]
        )
        for path in candidates:
            raw = path.read_text(encoding="utf-8").strip()
            if not raw:
                continue
            chapters = split_manuscript_into_chapters(raw)
            if len(chapters) >= min_chapters:
                return path.stem.replace("_", " ").title(), chapters[:min_chapters]
    return "The Salt Ledger", _build_fallback_chapters()


# ---------------------------------------------------------------------------
# Pricing, Token Accounting & Hard Per-Call Timeout Wrapper
# ---------------------------------------------------------------------------

def compute_cost_usd(
    *,
    model_name: str,
    input_tokens: int,
    cached_tokens: int,
    output_tokens: int,
) -> float:
    cleaned = model_name.strip().lower()
    if cleaned.startswith("gemini/"):
        cleaned = cleaned[len("gemini/"):]
    rates = MODEL_PRICING_USD_PER_1M.get(
        cleaned, MODEL_PRICING_USD_PER_1M["gemini-3.8-flash"]
    )
    non_cached_in = max(0, input_tokens - cached_tokens)
    return (
        non_cached_in * rates["input"]
        + cached_tokens * rates["cached"]
        + output_tokens * rates["output"]
    ) / 1_000_000.0


@dataclass
class UsageLedger:
    by_model: dict[str, dict[str, int]] = field(default_factory=dict)
    timeouts: int = 0
    errors: int = 0

    def record(self, model: str, prompt_tokens: int, cached_tokens: int, completion_tokens: int) -> None:
        bucket = self.by_model.setdefault(
            model,
            {"calls": 0, "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0},
        )
        bucket["calls"] += 1
        bucket["prompt_tokens"] += prompt_tokens
        bucket["cached_tokens"] += cached_tokens
        bucket["completion_tokens"] += completion_tokens

    def summary(self) -> dict[str, Any]:
        total_in = sum(b["prompt_tokens"] for b in self.by_model.values())
        total_cached = sum(b["cached_tokens"] for b in self.by_model.values())
        total_out = sum(b["completion_tokens"] for b in self.by_model.values())
        total_calls = sum(b["calls"] for b in self.by_model.values())
        total_usd = sum(
            compute_cost_usd(
                model_name=m,
                input_tokens=b["prompt_tokens"],
                cached_tokens=b["cached_tokens"],
                output_tokens=b["completion_tokens"],
            )
            for m, b in self.by_model.items()
        )
        cache_hit_pct = (total_cached / total_in * 100.0) if total_in > 0 else 0.0
        return {
            "total_calls": total_calls,
            "prompt_tokens": total_in,
            "cached_tokens": total_cached,
            "completion_tokens": total_out,
            "cache_hit_pct": round(cache_hit_pct, 2),
            "total_usd": round(total_usd, 6),
            "timeouts": self.timeouts,
            "errors": self.errors,
            "by_model": self.by_model,
        }


class _AccountingAdapterWrapper:
    """Wraps an LLMProviderAdapter with hard per-call timeouts and exact per-model accounting."""

    def __init__(self, inner: Any, ledger: UsageLedger, *, call_timeout: float = 90.0) -> None:
        self._inner = inner
        self._ledger = ledger
        self._call_timeout = call_timeout
        self.supports_thinking_budget = isinstance(inner, GeminiProviderAdapter) or getattr(
            inner, "supports_thinking_budget", False
        )

    async def generate(self, **kwargs: Any) -> ProviderResponse:
        model = str(kwargs.get("model", "unknown"))
        rm = kwargs.get("response_model")
        rm_name = rm.__name__ if rm is not None else "text"
        prompt_chars = len(str(kwargs.get("prompt", "")))
        tb = kwargs.get("thinking_budget", "unset")
        t0 = time.monotonic()
        try:
            resp: ProviderResponse = await asyncio.wait_for(
                self._inner.generate(**kwargs),
                timeout=self._call_timeout,
            )
        except asyncio.TimeoutError:
            elapsed = time.monotonic() - t0
            self._ledger.timeouts += 1
            print(
                f"  [TIMEOUT] model={model} schema={rm_name} prompt_chars={prompt_chars} "
                f"thinking_budget={tb} elapsed={elapsed:.1f}s (limit={self._call_timeout:.0f}s)",
                flush=True,
            )
            raise
        except Exception as exc:
            elapsed = time.monotonic() - t0
            self._ledger.errors += 1
            print(
                f"  [WARN] model={model} schema={rm_name} prompt_chars={prompt_chars} "
                f"elapsed={elapsed:.1f}s error={exc}",
                flush=True,
            )
            raise
        elapsed = time.monotonic() - t0
        if elapsed >= 20.0:
            print(
                f"  [SLOW] model={model} schema={rm_name} prompt_chars={prompt_chars} "
                f"thinking_budget={tb} elapsed={elapsed:.1f}s",
                flush=True,
            )
        self._ledger.record(
            model,
            int(resp.prompt_tokens or 0),
            int(resp.cached_tokens or 0),
            int(resp.completion_tokens or 0),
        )
        return resp

    async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
        try:
            return await asyncio.wait_for(self._inner.create_cache(**kwargs), timeout=30.0)
        except Exception as exc:
            print(f"  [WARN] create_cache() error: {exc}", flush=True)
            raise

    async def delete_cache(self, cache_id: str) -> None:
        try:
            return await asyncio.wait_for(self._inner.delete_cache(cache_id), timeout=15.0)
        except Exception as exc:
            print(f"  [WARN] delete_cache() error: {exc}", flush=True)
            raise

    async def count_tokens(self, **kwargs: Any) -> int:
        try:
            return await asyncio.wait_for(self._inner.count_tokens(**kwargs), timeout=15.0)
        except Exception:
            text = str(kwargs.get("text", ""))
            return max(1, (len(text) + 3) // 4)


# ---------------------------------------------------------------------------
# Offline Mock Adapter (for --mock & pytest)
# ---------------------------------------------------------------------------

class _EvalMockAdapter:
    def __init__(self) -> None:
        self._counter = 0

    async def count_tokens(self, *, model: str, text: str) -> int:
        return max(1, len(text) // 4)

    async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
        self._counter += 1
        return f"mock-cache-{self._counter}", 5000

    async def delete_cache(self, cache_id: str) -> None:
        return None

    async def generate(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: str | None = None,
        temperature: float = 0.7,
        cache_handle: Any = None,
        response_model: type[BaseModel] | None = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        self._counter += 1
        name = response_model.__name__ if response_model is not None else ""

        if name == "_RawStorySignals":
            payload: Any = {
                "tone_maturity": 0.68,
                "volatility_potential": 0.62,
                "pacing_tempo": 0.70,
                "hook_categories": ["mystery", "stakes", "faction_tension"],
                "demographic_attractors": {"mystery_fans": 0.8, "character_drama": 0.7},
            }
        elif name == "_SpawnCohortResponse":
            req_n = 6
            for line in prompt.splitlines():
                m = re.search(r"Generate exactly (\d+)", line)
                if m:
                    req_n = int(m.group(1))
                    break
            users = []
            for i in range(req_n):
                idx = self._counter * 100 + i
                users.append(
                    {
                        "handle": f"moth_{idx}",
                        "display_name": f"moth {idx % 9}",
                        "identity_anchor": f"Night owl reader #{idx} who fixates on messy loyalties and quick dialogue.",
                        "style_fingerprint": "all lowercase, clipped bursts" if i % 2 == 0 else "casual direct sentences",
                        "temperament": {
                            "stubbornness": round(0.15 + (i % 5) * 0.19, 2),
                            "friction": round(0.15 + ((i + 2) % 5) * 0.19, 2),
                            "irony_shield": round(0.10 + ((i + 1) % 5) * 0.20, 2),
                            "effort": round(0.15 + ((i + 3) % 5) * 0.18, 2),
                        },
                        "current_lenses": ["character loyalties", "pacing"],
                        "activity_drive": round(0.25 + (i % 5) * 0.16, 2),
                        "has_recurring_output_habit": i % 5 == 0,
                    }
                )
            payload = {"users": users}
        elif name == "_CrowdBatchOutput":
            aids = re.findall(r"author_id=([a-zA-Z0-9_-]+)", prompt)
            payload = {
                "replies": [
                    {
                        "author_id": aid,
                        "body": f"nah wait that part actually caught me off guard #{self._counter}_{i}",
                        "media_desc": None,
                        "tags": ["reaction"],
                    }
                    for i, aid in enumerate(aids)
                ]
            }
        elif name == "_TimelineBurstOutput":
            aids = re.findall(r"author_id=([a-zA-Z0-9_-]+)", prompt)
            items = []
            for i, aid in enumerate(aids):
                items.append(
                    {
                        "item_ref": f"p{i + 1}",
                        "author_id": aid,
                        "node_type": "quote" if (i > 0 and i % 3 == 0) else "post",
                        "target_ref": f"p{i}" if (i > 0 and i % 3 == 0) else None,
                        "title": None,
                        "body": f"losing my mind over scene {i + 1} in this chapter #{self._counter}",
                        "media_desc": None,
                        "tags": ["chapter", "hype"],
                    }
                )
            payload = {"items": items}
        elif name == "_NestedSubtreeOutput":
            aids = re.findall(r"author_id=([a-zA-Z0-9_-]+)", prompt)
            turns = []
            for i, aid in enumerate(aids):
                turns.append(
                    {
                        "turn_ref": f"t{i + 1}",
                        "parent_ref": "anchor" if i == 0 else f"t{i}",
                        "author_id": aid,
                        "body": f"counterpoint on turn {i + 1}, that detail changes everything #{self._counter}",
                        "media_desc": None,
                        "tags": ["debate"],
                    }
                )
            payload = {"turns": turns}
        elif name == "_MacroAftermathOutput":
            payload = {
                "demographic_balance": "Mix of casual hype posters and detail-obsessed theorists.",
                "dominant_vibe": "High energy speculation and playful skepticism.",
                "retire_meme_ids": [],
                "new_memes": [{"phrase": f"scene {self._counter} truthers", "origin_chapter": 1}],
                "fault_lines": ["Whether the main character's gamble was reckless or brilliant"],
                "fanon_myths": ["Everyone assumes the quiet side character is secretly running things"],
                "author_perception": "Strong hooks and sharp cliffhangers.",
                "known_figure_notes": [],
                "platform_splits": [
                    {"platform_id": "pwitter", "summary": "Fast one-liners and quote dunks."},
                    {"platform_id": "veddit", "summary": "Longer theory breakdowns and nested debates."},
                ],
                "iconic_moments": [],
                "active_predictions": [],
                "resolve_prediction_node_ids": [],
                "space_culture_updates": [],
                "close_era": None,
                "splinter_space": None,
            }
        elif name == "_MicroAftermathOutput":
            payload = {"user_updates": [], "relationship_updates": []}
        else:
            is_fanwork = "compose a single fanwork" in prompt
            payload = {
                "title": f"Wait did anyone else catch beat #{self._counter}?",
                "body": f"ok hold on, that turn in the chapter completely flipped my read (#{self._counter}).",
                "media_desc": f"Rough ink sketch of the reveal (#{self._counter})." if is_fanwork else None,
                "tags": ["chapter", "theory"],
            }

        return ProviderResponse(
            text=json.dumps(payload),
            prompt_tokens=600,
            cached_tokens=450 if cache_handle else 0,
            completion_tokens=110,
        )


# ---------------------------------------------------------------------------
# Markdown Feed Renderers
# ---------------------------------------------------------------------------

def _node_depth(node: ContentNode, by_id: dict[str, ContentNode]) -> int:
    depth = 0
    curr = node
    seen: set[str] = {curr.id}
    while curr.parent_id and curr.parent_id in by_id and curr.parent_id not in seen:
        seen.add(curr.id)
        curr = by_id[curr.parent_id]
        depth += 1
    return depth


def _render_pwitter_timeline_md(
    nodes: Sequence[ContentNode],
    users_by_id: dict[str, User],
    ticks_by_id: dict[str, SimulationTick],
    nodes_by_id: dict[str, ContentNode],
    preset: str,
) -> str:
    pw_nodes = [n for n in nodes if n.platform_id == "pwitter"]
    pw_nodes.sort(key=lambda n: (n.sim_day, n.sim_timestamp, n.id))

    lines: list[str] = [f"# Pwitter Timeline ({preset})", ""]
    if not pw_nodes:
        lines.append("*(No Pwitter posts generated.)*")
        return "\n".join(lines) + "\n"

    current_tick_label = ""
    for n in pw_nodes:
        t = ticks_by_id.get(n.tick_id)
        if t is not None:
            if t.tick_type == "chapter_drop":
                label = f"## Chapter {t.chapter_num} (Day {t.start_sim_day} -> {t.sim_day})"
            elif t.tick_type == "time_skip":
                delta = t.sim_day - t.start_sim_day
                label = f"## Time Skip +{delta}d (Day {t.start_sim_day} -> {t.sim_day})"
            else:
                label = f"## {t.tick_type} (Day {t.sim_day})"
            if label != current_tick_label:
                current_tick_label = label
                lines.extend(["", label, ""])

        u = users_by_id.get(n.author_id)
        handle = f"@{u.handle}" if u else "@unknown"
        dname = u.display_name if u else "Unknown"
        m = n.metrics
        metrics_str = (
            f"Likes: {m.likes} | RTs: {m.reposts or 0} | Quotes: {m.quotes_count or 0} | Replies: {m.replies_count}"
        )
        lines.append(
            f"### {handle} ({dname}) — `{n.sim_timestamp}` | `{n.node_type}` | `{n.stage}`"
        )
        if n.parent_id and n.parent_id in nodes_by_id:
            p = nodes_by_id[n.parent_id]
            pu = users_by_id.get(p.author_id)
            ph = f"@{pu.handle}" if pu else "@unknown"
            snippet = " ".join(p.payload.body.split())[:120]
            lines.append(f"> Replying to {ph}: \"{snippet}\"")
        if n.payload.quoted_node_id and n.payload.quoted_node_id in nodes_by_id:
            q = nodes_by_id[n.payload.quoted_node_id]
            qu = users_by_id.get(q.author_id)
            qh = f"@{qu.handle}" if qu else "@unknown"
            qplat = f" [{n.payload.quoted_platform_id}]" if n.payload.quoted_platform_id else ""
            snippet = " ".join(q.payload.body.split())[:140]
            lines.append(f"> Quoting {qh}{qplat}: \"{snippet}\"")
        lines.append("")
        lines.append(n.payload.body.strip())
        if n.payload.media_desc:
            lines.append(f"*[Media: {n.payload.media_desc.strip()}]*")
        lines.append(f"<sub>{metrics_str}</sub>")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _render_veddit_frontpage_md(
    nodes: Sequence[ContentNode],
    users_by_id: dict[str, User],
    ticks_by_id: dict[str, SimulationTick],
    preset: str,
) -> str:
    vd_nodes = [n for n in nodes if n.platform_id == "veddit"]
    lines: list[str] = [f"# Veddit Frontpage ({preset})", ""]
    if not vd_nodes:
        lines.append("*(No Veddit threads generated.)*")
        return "\n".join(lines) + "\n"

    children_by_parent: dict[str, list[ContentNode]] = defaultdict(list)
    roots: list[ContentNode] = []
    for n in vd_nodes:
        if n.parent_id is None:
            roots.append(n)
        else:
            children_by_parent[n.parent_id].append(n)

    for kids in children_by_parent.values():
        kids.sort(key=lambda c: (c.sim_day, c.sim_timestamp, c.id))
    roots.sort(key=lambda r: (r.sim_day, r.sim_timestamp, r.id))

    def _render_subtree(parent_id: str, depth: int) -> None:
        for child in children_by_parent.get(parent_id, ()):
            cu = users_by_id.get(child.author_id)
            ch = f"@{cu.handle}" if cu else "@unknown"
            score = child.metrics.likes - (child.metrics.dislikes or 0)
            indent = "  " * depth
            raw_body = child.payload.body.strip()
            media = f" *[Media: {child.payload.media_desc.strip()}]*" if child.payload.media_desc else ""
            status_tag = f" [{child.status.upper()}]" if child.status != "active" else ""
            if "\n" in raw_body:
                lines.append(
                    f"{indent}- **{ch}** (`{child.sim_timestamp}` | score `{score:+d}` | `{child.stage}`){status_tag}:"
                )
                for b_ln in raw_body.splitlines():
                    stripped_ln = b_ln.rstrip()
                    if stripped_ln:
                        lines.append(f"{indent}  {stripped_ln}")
                    else:
                        lines.append("")
                if media:
                    lines.append(f"{indent}  {media.strip()}")
            else:
                lines.append(
                    f"{indent}- **{ch}** (`{child.sim_timestamp}` | score `{score:+d}` | `{child.stage}`){status_tag}: {raw_body}{media}"
                )
            _render_subtree(child.id, depth + 1)

    current_tick_label = ""
    for root in roots:
        t = ticks_by_id.get(root.tick_id)
        if t is not None:
            if t.tick_type == "chapter_drop":
                label = f"## Chapter {t.chapter_num} (Day {t.start_sim_day} -> {t.sim_day})"
            elif t.tick_type == "time_skip":
                delta = t.sim_day - t.start_sim_day
                label = f"## Time Skip +{delta}d (Day {t.start_sim_day} -> {t.sim_day})"
            else:
                label = f"## {t.tick_type} (Day {t.sim_day})"
            if label != current_tick_label:
                current_tick_label = label
                lines.extend(["", label, ""])

        ru = users_by_id.get(root.author_id)
        rh = f"@{ru.handle}" if ru else "@unknown"
        score = root.metrics.likes - (root.metrics.dislikes or 0)
        kind = "MEGATHREAD" if root.payload.is_megathread else root.node_type.upper()
        title = root.payload.title or "(untitled)"
        lines.append(f"### [{kind}] {title}")
        lines.append(
            f"*Posted by {rh} in `{root.space_id}` on `{root.sim_timestamp}` | Score: `{score:+d}` | Comments: `{root.metrics.replies_count}` | Status: `{root.status}`*"
        )
        lines.append("")
        lines.append(root.payload.body.strip())
        if root.payload.media_desc:
            lines.append(f"*[Media: {root.payload.media_desc.strip()}]*")
        lines.append("")
        if children_by_parent.get(root.id):
            _render_subtree(root.id, 0)
            lines.append("")
        else:
            lines.append("*(No comments yet.)*")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _render_timeskip_activity_md(
    nodes: Sequence[ContentNode],
    users_by_id: dict[str, User],
    ticks: Sequence[SimulationTick],
    nodes_by_id: dict[str, ContentNode],
    preset: str,
) -> str:
    ts_ticks = [t for t in ticks if t.tick_type == "time_skip"]
    lines: list[str] = [f"# Time-Skip Activity ({preset})", ""]
    if not ts_ticks:
        lines.append("*(No time_skip ticks recorded.)*")
        return "\n".join(lines) + "\n"

    for t in ts_ticks:
        delta = t.sim_day - t.start_sim_day
        t_nodes = [n for n in nodes if n.tick_id == t.id]
        t_nodes.sort(key=lambda n: (n.sim_day, n.sim_timestamp, n.id))
        latecomer_ids = set(t.metadata.cache_stats.get("latecomer_user_ids", []))
        lines.append(f"## Time Skip +{delta}d (Day {t.start_sim_day} -> Day {t.sim_day} | {len(t_nodes)} nodes)")
        lines.append("")

        revived_by_old_root: dict[str, list[ContentNode]] = defaultdict(list)
        fresh_nodes: list[ContentNode] = []
        for n in t_nodes:
            root = nodes_by_id.get(n.root_id)
            quoted = nodes_by_id.get(n.payload.quoted_node_id) if n.payload.quoted_node_id else None
            if root is not None and root.tick_id != t.id:
                revived_by_old_root[root.id].append(n)
            elif quoted is not None and quoted.tick_id != t.id and n.parent_id is None:
                revived_by_old_root[quoted.root_id].append(n)
            else:
                fresh_nodes.append(n)

        lines.append(f"### A. Revived Old Threads ({len(revived_by_old_root)} distinct old roots)")
        lines.append("")
        if not revived_by_old_root:
            lines.append("*(No old threads revived.)*")
            lines.append("")
        else:
            for old_rid, r_nodes in revived_by_old_root.items():
                old_root = nodes_by_id.get(old_rid)
                old_title = (
                    old_root.payload.title
                    or " ".join(old_root.payload.body.split())[:90]
                    if old_root
                    else old_rid
                )
                old_plat = old_root.platform_id if old_root else "?"
                old_day = old_root.sim_day if old_root else 0
                lines.append(f"#### Old Root [{old_plat} | Day {old_day}]: {old_title}")
                for rn in r_nodes:
                    u = users_by_id.get(rn.author_id)
                    h = f"@{u.handle}" if u else "@unknown"
                    tag = " [LATECOMER/BINGER]" if (u and (u.id in latecomer_ids or u.joined_sim_day > t.start_sim_day)) else ""
                    lines.append(
                        f"- **{h}**{tag} (`{rn.sim_timestamp}` | `{rn.node_type}`): {' '.join(rn.payload.body.split())}"
                    )
                lines.append("")

        fresh_roots = [n for n in fresh_nodes if n.parent_id is None]
        fresh_children: dict[str, list[ContentNode]] = defaultdict(list)
        for n in fresh_nodes:
            if n.parent_id is not None:
                fresh_children[n.root_id].append(n)

        lines.append(f"### B. Newly Created Hiatus Threads & Posts ({len(fresh_roots)} new roots)")
        lines.append("")
        if not fresh_roots:
            lines.append("*(No new hiatus root posts created.)*")
            lines.append("")
        else:
            for fr in fresh_roots:
                u = users_by_id.get(fr.author_id)
                h = f"@{u.handle}" if u else "@unknown"
                tag = " [LATECOMER/BINGER]" if (u and (u.id in latecomer_ids or u.joined_sim_day > t.start_sim_day)) else " [EXISTING]"
                title_part = f" — **{fr.payload.title}**" if fr.payload.title else ""
                lines.append(
                    f"- [{fr.platform_id}/{fr.node_type}] **{h}**{tag} (`{fr.sim_timestamp}`){title_part}: {' '.join(fr.payload.body.split())}"
                )
                for fc in fresh_children.get(fr.id, ()):
                    cu = users_by_id.get(fc.author_id)
                    ch = f"@{cu.handle}" if cu else "@unknown"
                    ctag = " [LATECOMER/BINGER]" if (cu and (cu.id in latecomer_ids or cu.joined_sim_day > t.start_sim_day)) else ""
                    lines.append(
                        f"  - **{ch}**{ctag} (`{fc.sim_timestamp}` | reply): {' '.join(fc.payload.body.split())}"
                    )
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _render_cast_sample_md(users: Sequence[User], preset: str, limit: int = 25) -> str:
    sim_users = [u for u in users if u.account_role == "sim"]
    sample = sim_users[:limit]
    lines: list[str] = [
        f"# Spawned Cast Sample ({preset} — showing {len(sample)} of {len(sim_users)} sim users)",
        "",
        "| Handle | Display Name | Joined | Reading State | Platforms | S/F/I/E | Drive | Style Fingerprint | Identity Anchor | Lenses |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for u in sample:
        t = u.temperament
        sfie = (
            f"{t.stubbornness:.2f}/{t.friction:.2f}/{t.irony_shield:.2f}/{t.effort:.2f}"
            if t
            else "-"
        )
        rs = (
            f"{u.reading_state.status}(ch{u.reading_state.last_chapter_read},att={u.reading_state.attention:.2f})"
            if u.reading_state
            else "-"
        )
        plats = ",".join(u.active_platforms)
        style = u.style_fingerprint.replace("|", "/")
        ident = u.identity_anchor.replace("|", "/")
        lenses = ", ".join(u.current_lenses).replace("|", "/")
        lines.append(
            f"| @{u.handle} | {u.display_name.replace('|', '/')} | Ch{u.joined_chapter}/D{u.joined_sim_day} | "
            f"{rs} | {plats} | {sfie} | {u.activity_drive:.2f} | {style} | {ident} | {lenses} |"
        )
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Hard Structural, Diversity & Integrity Metrics
# ---------------------------------------------------------------------------

def _percentile(sorted_vals: list[int], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    k = (len(sorted_vals) - 1) * pct
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return float(sorted_vals[int(k)])
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _compute_text_diversity_metrics(bodies: Sequence[str]) -> dict[str, float]:
    if not bodies:
        return {
            "word_count_p10": 0.0,
            "word_count_p50": 0.0,
            "word_count_p90": 0.0,
            "word_count_stddev": 0.0,
            "pairwise_bigram_repetition_rate": 0.0,
            "opener_repetition_rate": 0.0,
        }

    word_counts = sorted(len(b.split()) for b in bodies)
    p10 = _percentile(word_counts, 0.10)
    p50 = _percentile(word_counts, 0.50)
    p90 = _percentile(word_counts, 0.90)
    stddev = statistics.stdev(word_counts) if len(word_counts) >= 2 else 0.0

    openers: list[str] = []
    bigram_doc_freq: Counter[tuple[str, str]] = Counter()
    total_unique_bigrams_per_doc = 0

    for b in bodies:
        words = _WORD_RE.findall(b.lower())
        if len(words) >= 2:
            openers.append(f"{words[0]} {words[1]}")
        content_words = [w for w in words if w not in _STOPWORDS and len(w) >= 2]
        doc_bigrams = {
            (content_words[i], content_words[i + 1])
            for i in range(len(content_words) - 1)
        }
        total_unique_bigrams_per_doc += len(doc_bigrams)
        for bg in doc_bigrams:
            bigram_doc_freq[bg] += 1

    opener_counts = Counter(openers)
    repeated_opener_posts = sum(1 for op in openers if opener_counts[op] >= 2)
    opener_rep_rate = repeated_opener_posts / len(bodies)

    repeated_bigram_occurrences = sum(
        cnt for cnt in bigram_doc_freq.values() if cnt >= 2
    )
    bigram_rep_rate = (
        repeated_bigram_occurrences / total_unique_bigrams_per_doc
        if total_unique_bigrams_per_doc > 0
        else 0.0
    )

    return {
        "word_count_p10": round(p10, 1),
        "word_count_p50": round(p50, 1),
        "word_count_p90": round(p90, 1),
        "word_count_stddev": round(stddev, 2),
        "pairwise_bigram_repetition_rate": round(bigram_rep_rate, 4),
        "opener_repetition_rate": round(opener_rep_rate, 4),
    }


def compute_preset_metrics(
    db: Database,
    project_id: str,
    ledger: UsageLedger,
) -> dict[str, Any]:
    ticks = db.list_ticks(project_id)
    nodes = db.list_content_nodes(project_id)
    users = db.list_users(project_id)
    users_by_id = {u.id: u for u in users}
    sim_users = [u for u in users if u.account_role == "sim"]
    nodes_by_id = {n.id: n for n in nodes}

    ch_ticks = [t for t in ticks if t.tick_type == "chapter_drop"]
    ch_tick_ids = {t.id for t in ch_ticks}
    num_ch = max(1, len(ch_ticks))

    sim_ch_nodes = [
        n
        for n in nodes
        if n.tick_id in ch_tick_ids
        and not n.payload.is_megathread
        and n.node_type != "mod_notice"
    ]

    pw_ch = [n for n in sim_ch_nodes if n.platform_id == "pwitter"]
    pw_roots = [n for n in pw_ch if n.parent_id is None and n.node_type != "quote"]
    pw_quotes = [n for n in pw_ch if n.node_type == "quote"]
    pw_replies = [n for n in pw_ch if n.node_type == "reply"]

    vd_ch_all = [n for n in nodes if n.tick_id in ch_tick_ids and n.platform_id == "veddit"]
    vd_megas = [n for n in vd_ch_all if n.payload.is_megathread]
    vd_mega_ids = {n.id for n in vd_megas}
    vd_standalone_roots = [
        n
        for n in vd_ch_all
        if n.parent_id is None and not n.payload.is_megathread and n.node_type != "mod_notice"
    ]
    vd_mega_comments = [
        n for n in vd_ch_all if n.root_id in vd_mega_ids and n.id != n.root_id
    ]
    non_mega_comment_counts: list[int] = []
    for sr in vd_standalone_roots:
        cnt = sum(1 for n in vd_ch_all if n.root_id == sr.id and n.id != sr.id)
        non_mega_comment_counts.append(cnt)

    vd_depths = [_node_depth(n, nodes_by_id) for n in vd_ch_all if n.parent_id is not None]
    vd_mega_depths = [
        _node_depth(n, nodes_by_id)
        for n in vd_ch_all
        if n.root_id in vd_mega_ids and n.parent_id is not None
    ]

    unique_authors_combined: list[int] = []
    unique_authors_pw: list[int] = []
    unique_authors_vd: list[int] = []
    for ct in ch_ticks:
        ct_nodes = [n for n in sim_ch_nodes if n.tick_id == ct.id]
        unique_authors_combined.append(len({n.author_id for n in ct_nodes}))
        unique_authors_pw.append(len({n.author_id for n in ct_nodes if n.platform_id == "pwitter"}))
        unique_authors_vd.append(len({n.author_id for n in ct_nodes if n.platform_id == "veddit"}))

    all_sim_bodies = [
        n.payload.body
        for n in nodes
        if not n.payload.is_megathread and n.node_type != "mod_notice" and n.status != "removed"
    ]
    pw_bodies = [n.payload.body for n in pw_ch]
    vd_bodies = [n.payload.body for n in sim_ch_nodes if n.platform_id == "veddit"]

    ts_ticks = [t for t in ticks if t.tick_type == "time_skip"]
    ts_breakdown: list[dict[str, Any]] = []
    total_old_revived: set[str] = set()
    total_new_hiatus_roots = 0
    total_latecomer_threads = 0
    total_latecomer_nodes = 0
    for t in ts_ticks:
        delta = t.sim_day - t.start_sim_day
        t_nodes = [n for n in nodes if n.tick_id == t.id]
        latecomer_ids = set(t.metadata.cache_stats.get("latecomer_user_ids", []))
        old_revived: set[str] = set()
        new_roots = 0
        late_threads = 0
        late_nodes = 0
        for n in t_nodes:
            u = users_by_id.get(n.author_id)
            is_late = bool(
                u
                and (
                    u.id in latecomer_ids
                    or u.joined_sim_day > t.start_sim_day
                    or (u.reading_state is not None and u.reading_state.status == "behind")
                )
            )
            if is_late:
                late_nodes += 1
            root = nodes_by_id.get(n.root_id)
            quoted = nodes_by_id.get(n.payload.quoted_node_id) if n.payload.quoted_node_id else None
            if root is not None and root.tick_id != t.id:
                old_revived.add(root.id)
            elif quoted is not None and quoted.tick_id != t.id and n.parent_id is None:
                old_revived.add(quoted.root_id)
            elif n.parent_id is None:
                new_roots += 1
                if is_late:
                    late_threads += 1
        distinct_days = len({n.sim_day for n in t_nodes})
        total_old_revived |= old_revived
        total_new_hiatus_roots += new_roots
        total_latecomer_threads += late_threads
        total_latecomer_nodes += late_nodes
        ts_breakdown.append(
            {
                "delta_days": delta,
                "nodes": len(t_nodes),
                "distinct_old_roots_revived": len(old_revived),
                "new_hiatus_roots_created": new_roots,
                "latecomer_binger_threads": late_threads,
                "latecomer_binger_nodes": late_nodes,
                "distinct_sim_days_active": distinct_days,
            }
        )

    caches_created = sum(int(t.metadata.cache_stats.get("explicit_caches_created", 0)) for t in ticks)
    caches_evicted = sum(int(t.metadata.cache_stats.get("explicit_caches_evicted", 0)) for t in ticks)
    kw_violations = 0
    for ct in ch_ticks:
        snap_cu = set(ct.metadata.cache_stats.get("caught_up_user_ids", []))
        if not snap_cu:
            continue
        ct_megas = {n.id for n in nodes if n.tick_id == ct.id and n.payload.is_megathread}
        for n in nodes:
            if (
                n.tick_id == ct.id
                and n.parent_id in ct_megas
                and n.node_type != "mod_notice"
            ):
                if n.author_id not in snap_cu:
                    kw_violations += 1

    usage = ledger.summary()
    total_posts = len(
        [n for n in nodes if not n.payload.is_megathread and n.node_type != "mod_notice"]
    )
    posts_per_cent = (
        round(total_posts / (usage["total_usd"] * 100.0), 2)
        if usage["total_usd"] > 0
        else 0.0
    )

    return {
        "chapters_run": len(ch_ticks),
        "total_sim_posts": total_posts,
        "cast_total_sim": len(sim_users),
        "cast_active_sim": sum(1 for u in sim_users if not u.is_dormant),
        "pwitter": {
            "root_and_quote_per_ch": round((len(pw_roots) + len(pw_quotes)) / num_ch, 2),
            "roots_per_ch": round(len(pw_roots) / num_ch, 2),
            "quotes_per_ch": round(len(pw_quotes) / num_ch, 2),
            "replies_per_ch": round(len(pw_replies) / num_ch, 2),
            "total_per_ch": round(len(pw_ch) / num_ch, 2),
            "unique_authors_per_ch": round(sum(unique_authors_pw) / num_ch, 2),
            "prose": _compute_text_diversity_metrics(pw_bodies),
        },
        "veddit": {
            "standalone_threads_per_ch": round(len(vd_standalone_roots) / num_ch, 2),
            "megathread_comments_per_ch": round(len(vd_mega_comments) / num_ch, 2),
            "non_mega_avg_comments": round(
                sum(non_mega_comment_counts) / max(1, len(non_mega_comment_counts)), 2
            ),
            "max_depth": max(vd_depths, default=0),
            "megathread_max_depth": max(vd_mega_depths, default=0),
            "median_depth": round(statistics.median(vd_depths), 2) if vd_depths else 0.0,
            "unique_authors_per_ch": round(sum(unique_authors_vd) / num_ch, 2),
            "prose": _compute_text_diversity_metrics(vd_bodies),
        },
        "unique_authors_combined_per_ch": round(sum(unique_authors_combined) / num_ch, 2),
        "overall_prose": _compute_text_diversity_metrics(all_sim_bodies),
        "timeskip": {
            "skips": ts_breakdown,
            "total_distinct_old_roots_revived": len(total_old_revived),
            "total_new_hiatus_roots_created": total_new_hiatus_roots,
            "total_latecomer_binger_threads": total_latecomer_threads,
            "total_latecomer_binger_nodes": total_latecomer_nodes,
        },
        "integrity": {
            "explicit_caches_created": caches_created,
            "explicit_caches_evicted": caches_evicted,
            "cache_leak": caches_created != caches_evicted,
            "knowledge_wall_violations": kw_violations,
        },
        "cost": {
            **usage,
            "posts_generated": total_posts,
            "posts_per_cent": posts_per_cent,
        },
    }


# ---------------------------------------------------------------------------
# Blind A/B Preparation (--prepare-ab <run_a> <run_b>, $0 API cost)
# ---------------------------------------------------------------------------

def _resolve_preset_dir(run_arg: str, preset: str) -> tuple[str, Path]:
    p = Path(run_arg)
    if p.is_dir():
        if (p / preset).is_dir():
            return p.name, p / preset
        return p.name, p
    cand = EVAL_RUNS_DIR / run_arg
    if (cand / preset).is_dir():
        return cand.name, cand / preset
    if cand.is_dir():
        return cand.name, cand
    raise FileNotFoundError(f"Eval run directory not found for {run_arg!r} (preset={preset!r})")


def _strip_identifying_headers(text: str, run_name: str, label: str, section_title: str) -> str:
    lines = text.splitlines()
    # Replace the leading H1 header with a generic blind header
    if lines and lines[0].startswith("# "):
        lines[0] = f"# {label} — {section_title}"
    cleaned = "\n".join(lines)
    # Strip any accidental occurrence of the run name
    if run_name:
        cleaned = re.sub(re.escape(run_name), "[REDACTED_RUN]", cleaned, flags=re.IGNORECASE)
    return cleaned


def prepare_ab_blind(
    run_a_arg: str,
    run_b_arg: str,
    *,
    preset: str = "niche",
    ab_dir: Path = AB_BLIND_DIR,
) -> tuple[Path, Path, Path]:
    """Randomly assign run_a and run_b to feed_X.md and feed_Y.md with run names stripped."""
    name_a, dir_a = _resolve_preset_dir(run_a_arg, preset)
    name_b, dir_b = _resolve_preset_dir(run_b_arg, preset)

    rng = random.SystemRandom()
    if rng.random() < 0.5:
        x_name, x_dir = name_a, dir_a
        y_name, y_dir = name_b, dir_b
    else:
        x_name, x_dir = name_b, dir_b
        y_name, y_dir = name_a, dir_a

    ab_dir.mkdir(parents=True, exist_ok=True)
    sections = [
        ("pwitter_timeline.md", "Pwitter Timeline"),
        ("veddit_frontpage.md", "Veddit Frontpage"),
        ("timeskip_activity.md", "Time-Skip Activity"),
        ("cast_sample.md", "Spawned Cast Sample"),
    ]

    def _build_blind_feed(label: str, run_name: str, src_dir: Path) -> str:
        parts: list[str] = [f"# {label}", ""]
        for fname, title in sections:
            fpath = src_dir / fname
            if fpath.is_file():
                raw = fpath.read_text(encoding="utf-8")
                parts.append(_strip_identifying_headers(raw, run_name, label, title))
                parts.append("\n---\n")
        return "\n".join(parts).rstrip() + "\n"

    feed_x_path = ab_dir / "feed_X.md"
    feed_y_path = ab_dir / "feed_Y.md"
    key_path = ab_dir / "ab_key.json"

    feed_x_path.write_text(_build_blind_feed("Feed X", x_name, x_dir), encoding="utf-8")
    feed_y_path.write_text(_build_blind_feed("Feed Y", y_name, y_dir), encoding="utf-8")
    key_path.write_text(
        json.dumps({"X": x_name, "Y": y_name, "preset": preset}, indent=2) + "\n",
        encoding="utf-8",
    )
    return feed_x_path, feed_y_path, key_path


# ---------------------------------------------------------------------------
# Main Eval Runner (Immediate Per-Tick Progress + Immediate Per-Preset Writes)
# ---------------------------------------------------------------------------

def _print_tick_progress(
    preset: str,
    label: str,
    tick: SimulationTick,
    nodes_created: int,
    elapsed_s: float,
) -> None:
    tu = tick.metadata.token_usage
    in_tok = tu.get("prompt_tokens", 0)
    cached_tok = tu.get("cached_tokens", 0)
    hit_pct = (cached_tok / in_tok * 100.0) if in_tok > 0 else 0.0
    calls = tu.get("total_calls", 0)
    skips = (
        tu.get("refusal_skips", 0)
        + tu.get("parse_error_skips", 0)
        + tu.get("provider_error_skips", 0)
    )
    print(
        f"  [{preset}] {label:<14} | {elapsed_s:5.1f}s | calls={calls:3d} | "
        f"nodes={nodes_created:3d} | skips={skips} | cache={hit_pct:4.1f}%",
        flush=True,
    )


async def run_preset_simulation(
    *,
    preset: ScalePreset,
    story_title: str,
    chapters: Sequence[dict[str, Any]],
    num_chapters: int,
    router_cfg: LLMRouterConfig,
    out_dir: Path,
    call_timeout: float = 45.0,
    mock_adapter: Any = None,
) -> dict[str, Any]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = UsageLedger()

    with tempfile.TemporaryDirectory() as tmpdir:
        db = Database(Path(tmpdir) / f"eval_{preset}.db")
        db.init_schema()
        router = LLMRouter(router_cfg, gemini_adapter=mock_adapter)
        router._gemini = _AccountingAdapterWrapper(router._gemini, ledger, call_timeout=call_timeout)
        router._openai = _AccountingAdapterWrapper(router._openai, ledger, call_timeout=call_timeout)
        engine = SimulationEngine(
            db, router, rng=random.Random(PRESET_SEEDS.get(preset, 101))
        )
        proj = db.create_project(story_title, "original", preset)

        # Ch 1
        t0 = time.monotonic()
        t1 = await engine.run_chapter_drop(
            proj.id,
            title=chapters[0]["title"],
            raw_text=chapters[0]["raw_text"],
            author_note=chapters[0].get("author_note", ""),
        )
        _print_tick_progress(
            preset, "Ch 1", t1, len(db.list_content_nodes(proj.id, tick_id=t1.id)), time.monotonic() - t0
        )

        # Ch 2 (+3d)
        if num_chapters >= 2:
            t0 = time.monotonic()
            t2 = await engine.run_chapter_drop(
                proj.id,
                title=chapters[1]["title"],
                raw_text=chapters[1]["raw_text"],
                author_note=chapters[1].get("author_note", ""),
                days_since_last_chapter_override=3,
            )
            _print_tick_progress(
                preset, "Ch 2 (+3d)", t2, len(db.list_content_nodes(proj.id, tick_id=t2.id)), time.monotonic() - t0
            )

        # +7d time skip
        t0 = time.monotonic()
        ts7 = await engine.run_time_skip(proj.id, delta_days=7)
        _print_tick_progress(
            preset, "Skip +7d", ts7, len(db.list_content_nodes(proj.id, tick_id=ts7.id)), time.monotonic() - t0
        )

        # Ch 3 + +30d time skip when num_chapters >= 3 and preset != obscure
        if num_chapters >= 3 and preset != "obscure":
            t0 = time.monotonic()
            t3 = await engine.run_chapter_drop(
                proj.id,
                title=chapters[2]["title"],
                raw_text=chapters[2]["raw_text"],
                author_note=chapters[2].get("author_note", ""),
            )
            _print_tick_progress(
                preset, "Ch 3", t3, len(db.list_content_nodes(proj.id, tick_id=t3.id)), time.monotonic() - t0
            )

            t0 = time.monotonic()
            ts30 = await engine.run_time_skip(proj.id, delta_days=30)
            _print_tick_progress(
                preset, "Skip +30d", ts30, len(db.list_content_nodes(proj.id, tick_id=ts30.id)), time.monotonic() - t0
            )

        nodes = db.list_content_nodes(proj.id)
        users = db.list_users(proj.id)
        ticks = db.list_ticks(proj.id)
        users_by_id = {u.id: u for u in users}
        ticks_by_id = {t.id: t for t in ticks}
        nodes_by_id = {n.id: n for n in nodes}

        # Write markdown dumps immediately on preset completion
        (out_dir / "pwitter_timeline.md").write_text(
            _render_pwitter_timeline_md(nodes, users_by_id, ticks_by_id, nodes_by_id, preset),
            encoding="utf-8",
        )
        (out_dir / "veddit_frontpage.md").write_text(
            _render_veddit_frontpage_md(nodes, users_by_id, ticks_by_id, preset),
            encoding="utf-8",
        )
        (out_dir / "timeskip_activity.md").write_text(
            _render_timeskip_activity_md(nodes, users_by_id, ticks, nodes_by_id, preset),
            encoding="utf-8",
        )
        (out_dir / "cast_sample.md").write_text(
            _render_cast_sample_md(users, preset, limit=25),
            encoding="utf-8",
        )

        metrics = compute_preset_metrics(db, proj.id, ledger)
        (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
        return metrics


async def run_eval_suite(args: argparse.Namespace) -> int:
    if args.prepare_ab:
        run_a, run_b = args.prepare_ab
        feed_x, feed_y, key_path = prepare_ab_blind(run_a, run_b, preset=args.preset)
        print(
            f"Prepared blind A/B feeds:\n  - {feed_x}\n  - {feed_y}\n  - Key sealed at: {key_path}",
            flush=True,
        )
        return 0

    if not args.run_name:
        print("ERROR: --run-name is required unless using --prepare-ab.", flush=True)
        return 1

    base_cfg = LLMRouterConfig.from_env_and_file(SETTINGS_PATH)
    if not args.mock and not base_cfg.gemini_api_key.strip():
        print("ERROR: GEMINI_API_KEY is not set in .env / data/settings.json.", flush=True)
        return 1

    updates: dict[str, Any] = {
        "max_concurrency": max(1, int(args.concurrency)),
        "max_retries": max(0, int(args.max_retries)),
    }
    if args.sim_model:
        updates["cache_story_model"] = args.sim_model
        updates["discourse_model"] = args.discourse_model or args.sim_model
        updates["structured_json_model"] = args.sim_model
    elif args.discourse_model:
        updates["discourse_model"] = args.discourse_model
    if args.thinking_budget is not None:
        raw_tb = args.thinking_budget.strip().lower()
        updates["gemini_discourse_thinking_budget"] = None if raw_tb in ("none", "auto") else int(raw_tb)
    if args.structured_thinking is not None:
        raw_stb = args.structured_thinking.strip().lower()
        updates["gemini_structured_thinking_budget"] = None if raw_stb in ("none", "auto") else int(raw_stb)
    if args.batch_thinking_budget is not None and hasattr(base_cfg, "gemini_batch_thinking_budget"):
        raw_btb = args.batch_thinking_budget.strip().lower()
        updates["gemini_batch_thinking_budget"] = None if raw_btb in ("none", "auto") else int(raw_btb)
    if args.mock:
        updates["retry_base_delay_seconds"] = 0.0
        updates["min_explicit_cache_tokens"] = 100

    sim_cfg = base_cfg.model_copy(update=updates)
    num_chapters = max(1, min(3, int(args.chapters)))
    story_title, chapters = load_eval_chapters(min_chapters=num_chapters)

    run_dir = EVAL_RUNS_DIR / args.run_name
    if run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)

    presets: list[ScalePreset] = [
        p.strip().lower()  # type: ignore[misc]
        for p in args.presets.split(",")
        if p.strip()
    ]

    print(
        f"=== Fandom Sim Eval: {args.run_name} ===\n"
        f"  Story: {story_title!r} ({num_chapters} chapters) | Presets: {presets}\n"
        f"  Models: cache_story={sim_cfg.cache_story_model} | "
        f"discourse={sim_cfg.discourse_model or sim_cfg.cache_story_model} | "
        f"structured_json={sim_cfg.structured_json_model}\n"
        f"  Config: discourse_thinking={sim_cfg.gemini_discourse_thinking_budget} | "
        f"structured_thinking={sim_cfg.gemini_structured_thinking_budget} | "
        f"batch_thinking={sim_cfg.gemini_batch_thinking_budget} | "
        f"max_cached_calls={sim_cfg.max_cached_calls_per_tick} | "
        f"min_cache_tokens={sim_cfg.min_explicit_cache_tokens} | "
        f"concurrency={sim_cfg.max_concurrency} | call_timeout={args.call_timeout:.0f}s",
        flush=True,
    )

    all_metrics: dict[str, Any] = {
        "run_name": args.run_name,
        "story_title": story_title,
        "chapters": num_chapters,
        "models": {
            "cache_story_model": sim_cfg.cache_story_model,
            "discourse_model": sim_cfg.discourse_model or sim_cfg.cache_story_model,
            "structured_json_model": sim_cfg.structured_json_model,
            "discourse_thinking_budget": sim_cfg.gemini_discourse_thinking_budget,
            "batch_thinking_budget": getattr(sim_cfg, "gemini_batch_thinking_budget", None),
        },
        "presets": {},
    }

    suite_t0 = time.monotonic()
    for preset in presets:
        target_dir = run_dir / preset
        mock_ad = _EvalMockAdapter() if args.mock else None
        print(f"\nRunning preset '{preset}'...", flush=True)
        pm = await run_preset_simulation(
            preset=preset,
            story_title=story_title,
            chapters=chapters,
            num_chapters=num_chapters,
            router_cfg=sim_cfg,
            out_dir=target_dir,
            call_timeout=args.call_timeout,
            mock_adapter=mock_ad,
        )
        all_metrics["presets"][preset] = pm
        # Immediately persist combined metrics.json after each preset finishes
        (run_dir / "metrics.json").write_text(json.dumps(all_metrics, indent=2) + "\n", encoding="utf-8")

        pw = pm["pwitter"]
        vd = pm["veddit"]
        ts = pm["timeskip"]
        cost = pm["cost"]
        print(
            f"  => [{preset}] Pwitter: {pw['root_and_quote_per_ch']}/ch roots+quotes "
            f"(roots={pw['roots_per_ch']}, quotes={pw['quotes_per_ch']}, total={pw['total_per_ch']}, authors={pw['unique_authors_per_ch']})",
            flush=True,
        )
        print(
            f"  => [{preset}] Veddit: {vd['standalone_threads_per_ch']}/ch threads, "
            f"mega={vd['megathread_comments_per_ch']}/ch (mega_depth={vd['megathread_max_depth']}, "
            f"max_depth={vd['max_depth']}, non_mega_avg={vd['non_mega_avg_comments']})",
            flush=True,
        )
        print(
            f"  => [{preset}] TimeSkip: old_revived={ts['total_distinct_old_roots_revived']}, "
            f"new_roots={ts['total_new_hiatus_roots_created']}, latecomers={ts['total_latecomer_binger_nodes']} | "
            f"Cost: ${cost['total_usd']:.4f} (cache={cost['cache_hit_pct']:.1f}%, {cost['posts_per_cent']} posts/$0.01) | "
            f"Timeouts={cost['timeouts']}, Errors={cost['errors']}, CacheLeak={pm['integrity']['cache_leak']}",
            flush=True,
        )

    print(f"\nDone in {time.monotonic() - suite_t0:.1f}s! Dumps saved to {run_dir}", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Fandom Sim Fast Eval & Blind A/B Preparation Harness")
    parser.add_argument("--run-name", type=str, default=None, help="Output folder name under eval_runs/")
    parser.add_argument("--prepare-ab", nargs=2, metavar=("RUN_A", "RUN_B"), default=None, help="Prepare blind feed_X.md / feed_Y.md + ab_key.json")
    parser.add_argument("--preset", type=str, default="niche", help="Preset subdir to use for --prepare-ab (default: niche)")
    parser.add_argument("--presets", type=str, default="niche", help="Comma-separated presets to run (default: niche)")
    parser.add_argument("--chapters", type=int, default=2, help="Chapters to simulate: 2 (fast) or 3 (full) (default: 2)")
    parser.add_argument("--concurrency", type=int, default=8, help="LLM_MAX_CONCURRENCY (default: 8)")
    parser.add_argument("--call-timeout", type=float, default=90.0, help="Hard per-call timeout in seconds (default: 90)")
    parser.add_argument("--max-retries", type=int, default=1, help="Max retries per call (default: 1)")
    parser.add_argument("--sim-model", type=str, default=None, help="Override simulation model")
    parser.add_argument("--discourse-model", type=str, default=None, help="Override discourse model")
    parser.add_argument("--thinking-budget", type=str, default=None, help="Override discourse thinking_budget (int or 'none')")
    parser.add_argument("--structured-thinking", type=str, default="512", help="Override structured_json thinking_budget (int or 'none', default: 512)")
    parser.add_argument("--batch-thinking-budget", type=str, default=None, help="Override batched burst thinking_budget (int or 'none')")
    parser.add_argument("--mock", action="store_true", help="Run offline with deterministic mock adapter")
    args = parser.parse_args()
    return asyncio.run(run_eval_suite(args))


if __name__ == "__main__":
    raise SystemExit(main())
