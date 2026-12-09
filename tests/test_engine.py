from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import pytest
from pydantic import BaseModel

from backend.agents.llm_router import (
    LLMRouter,
    LLMRouterConfig,
    ProviderResponse,
    StoryCacheHandle,
)
from backend.core.db import Database
from backend.core.engine import SimulationEngine, TickExecutionError


class _FullEngineMockAdapter:
    def __init__(self, *, fail_on_call_index: int | None = None) -> None:
        self.fail_on_call_index = fail_on_call_index
        self.call_count = 0
        self.created_caches: list[str] = []
        self.deleted_caches: list[str] = []

    async def count_tokens(self, *, model: str, text: str) -> int:
        return 5000  # above min_explicit_cache_tokens so explicit cache lifecycle is exercised

    async def create_cache(
        self, *, model: str, verbatim_xml: str, system_instruction: str, ttl_minutes: int
    ) -> tuple[str, int]:
        cid = f"cachedContents/eng_{len(self.created_caches) + 1}"
        self.created_caches.append(cid)
        return cid, 5000

    async def delete_cache(self, cache_id: str) -> None:
        self.deleted_caches.append(cache_id)

    async def generate(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: str | None,
        temperature: float,
        cache_handle: StoryCacheHandle | None,
        response_model: type[BaseModel] | None,
    ) -> ProviderResponse:
        self.call_count += 1
        if self.fail_on_call_index is not None and self.call_count == self.fail_on_call_index:
            raise RuntimeError("Simulated mid-tick crash")

        name = response_model.__name__ if response_model is not None else ""
        if name == "_RawStorySignals":
            return ProviderResponse(
                text=json.dumps(
                    {
                        "tone_maturity": 0.6,
                        "volatility_potential": 0.5,
                        "pacing_tempo": 0.6,
                        "hook_categories": ["mystery", "dialogue"],
                        "demographic_attractors": {"character_study": 0.8},
                    }
                ),
                prompt_tokens=40,
                completion_tokens=20,
            )
        if name == "_SpawnCohortResponse":
            # Generate 24 specs so any spawn_count <= 24 is satisfied
            users = [
                {
                    "handle": f"reader_{self.call_count}_{i}",
                    "display_name": f"Reader {i}",
                    "identity_anchor": "Regular reader who focuses on character motivations.",
                    "style_fingerprint": "Lowercase casual phrasing, short sentences.",
                    "temperament": {
                        "stubbornness": 0.5,
                        "friction": 0.5,
                        "irony_shield": 0.4,
                        "effort": 0.5,
                    },
                    "current_lenses": ["mystery"],
                    "activity_drive": 0.7,
                    "has_recurring_output_habit": i % 5 == 0,
                }
                for i in range(24)
            ]
            return ProviderResponse(text=json.dumps({"users": users}), prompt_tokens=60, completion_tokens=120)
        if name == "_GeneratedNodeOutput":
            return ProviderResponse(
                text=json.dumps(
                    {
                        "title": f"Thread title {self.call_count}",
                        "body": f"Reaction body number {self.call_count}.",
                        "media_desc": "Sketch of the scene" if "fanwork" in prompt else None,
                        "tags": ["mystery", "pacing"],
                    }
                ),
                prompt_tokens=80,
                cached_tokens=50 if cache_handle else 0,
                completion_tokens=25,
            )
        if name == "_CrowdBatchOutput":
            import re as _re

            aids = _re.findall(r"author_id=([a-zA-Z0-9_-]+)", prompt)
            replies = [
                {
                    "author_id": aid,
                    "body": f"Quick crowd reply {self.call_count}_{idx}.",
                    "media_desc": None,
                    "tags": ["discussion"],
                }
                for idx, aid in enumerate(aids)
            ]
            return ProviderResponse(
                text=json.dumps({"replies": replies}),
                prompt_tokens=90,
                cached_tokens=50 if cache_handle else 0,
                completion_tokens=45,
            )
        if name == "_MacroAftermathOutput":
            return ProviderResponse(
                text=json.dumps(
                    {
                        "demographic_balance": "engaged readers",
                        "dominant_vibe": "curious",
                        "retire_meme_ids": [],
                        "new_memes": [{"phrase": "Reaction body", "origin_chapter": 1}],
                        "fault_lines": ["pacing debate"],
                        "fanon_myths": [],
                        "author_perception": "consistent",
                        "platform_splits": [{"platform_id": "pwitter", "summary": "fast takes"}],
                        "iconic_moments": [],
                        "active_predictions": [],
                        "space_culture_updates": [
                            {"space_id": "pwitter:global", "local_culture_note": "Brisk timeline."}
                        ],
                    }
                ),
                prompt_tokens=50,
                completion_tokens=40,
            )
        if name == "_MicroAftermathOutput":
            return ProviderResponse(
                text=json.dumps({"user_updates": []}),
                prompt_tokens=40,
                completion_tokens=10,
            )
        return ProviderResponse(text="ok")


def test_two_chapter_drop_daily_override_and_same_day_timestamps(tmp_db: Database) -> None:
    async def _run() -> None:
        p = tmp_db.create_project("Clockwork Harbor", "original", "niche")
        adapter = _FullEngineMockAdapter()
        router = LLMRouter(
            LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
            gemini_adapter=adapter,
        )
        engine = SimulationEngine(tmp_db, router, rng=random.Random(101))

        # Chapter 1 (normal +1 day)
        t1 = await engine.run_chapter_drop(
            p.id, title="Arrival", raw_text="Chapter one verbatim prose."
        )
        assert t1.status == "completed"
        assert t1.last_completed_stage == "aftermath"
        assert t1.clock_advanced is True
        assert t1.start_sim_day == 0
        assert t1.sim_day == 1
        assert tmp_db.get_project(p.id).sim_day == 1
        # Explicit cache created and evicted cleanly BEFORE aftermath persisted TickMetadata
        assert len(adapter.created_caches) >= 1
        assert set(adapter.created_caches) == set(adapter.deleted_caches)
        assert t1.metadata.cache_stats["explicit_caches_created"] >= 1
        assert (
            t1.metadata.cache_stats["explicit_caches_created"]
            == t1.metadata.cache_stats["explicit_caches_evicted"]
        )

        # Chapter 2 with exact daily override=1 -> start_sim_day=1 (no clamping!), sim_day=2
        t2 = await engine.run_chapter_drop(
            p.id,
            title="Departure",
            raw_text="Chapter two verbatim prose.",
            days_since_last_chapter_override=1,
            advance_clock=True,
        )
        assert t2.status == "completed"
        assert t2.start_sim_day == 1
        assert t2.sim_day == 2
        assert t2.metadata.days_since_last_chapter == 1
        assert tmp_db.get_project(p.id).sim_day == 2

        # Chapter 3 & Chapter 4 same-day multi-drop (advance_clock=False) -> non-interleaving timestamps
        t3 = await engine.run_chapter_drop(
            p.id, title="Bonus A", raw_text="Same day drop A.", advance_clock=False
        )
        t4 = await engine.run_chapter_drop(
            p.id, title="Bonus B", raw_text="Same day drop B.", advance_clock=False
        )
        assert t3.sim_day == 2
        assert t4.sim_day == 2
        assert tmp_db.get_project(p.id).sim_day == 2

        t3_nodes = tmp_db.list_content_nodes(p.id, tick_id=t3.id)
        t4_nodes = tmp_db.list_content_nodes(p.id, tick_id=t4.id)
        assert t3_nodes and t4_nodes
        assert all(n.sim_day == 2 for n in t3_nodes)
        assert all(n.sim_day == 2 for n in t4_nodes)
        assert max(n.sim_timestamp for n in t3_nodes) < min(n.sim_timestamp for n in t4_nodes)

    asyncio.run(_run())


def test_mid_tick_crash_and_clean_resume_no_duplicates(tmp_db: Database) -> None:
    async def _run() -> None:
        p = tmp_db.create_project("Crash Test", "original", "niche")
        adapter = _FullEngineMockAdapter()
        router = LLMRouter(
            LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
            gemini_adapter=adapter,
        )
        engine = SimulationEngine(tmp_db, router, rng=random.Random(202))

        # Monkeypatch generate_wave_nodes to fail once during wave_2a
        import backend.core.engine as engine_mod

        orig_gen = engine_mod.generate_wave_nodes
        failed_once = False

        async def _flaky_gen(*args: Any, **kwargs: Any) -> Any:
            nonlocal failed_once
            if kwargs.get("stage") == "wave_2a" and not failed_once:
                failed_once = True
                raise RuntimeError("Simulated wave_2a crash")
            return await orig_gen(*args, **kwargs)

        engine_mod.generate_wave_nodes = _flaky_gen  # type: ignore[assignment]
        try:
            with pytest.raises(TickExecutionError) as exc_info:
                await engine.run_chapter_drop(
                    p.id, title="Ch 1", raw_text="Verbatim prose for crash recovery."
                )
        finally:
            engine_mod.generate_wave_nodes = orig_gen

        failed_tick_id = exc_info.value.tick_id
        assert exc_info.value.stage == "wave_2a"
        failed_tick = tmp_db.get_tick(failed_tick_id)
        assert failed_tick.status == "failed"
        assert failed_tick.last_completed_stage == "wave_1b"
        # Cache was still evicted in finally!
        assert set(adapter.created_caches) == set(adapter.deleted_caches)

        w1_count_before = len(tmp_db.list_content_nodes(p.id, tick_id=failed_tick_id))
        assert w1_count_before >= 1

        # Resume tick -> completes cleanly without duplicating wave_1a/wave_1b nodes or double-advancing clock
        resumed = await engine.resume_tick(failed_tick_id)
        assert resumed.status == "completed"
        assert resumed.last_completed_stage == "aftermath"
        assert resumed.clock_advanced is True
        assert tmp_db.get_project(p.id).sim_day == 1

        w1_after = [
            n
            for n in tmp_db.list_content_nodes(p.id, tick_id=failed_tick_id)
            if n.stage in ("megathread", "wave_1a", "wave_1b")
        ]
        assert len(w1_after) == w1_count_before

        # Calling resume_tick again on a completed tick is a clean idempotent no-op
        resumed_again = await engine.resume_tick(failed_tick_id)
        assert resumed_again.status == "completed"
        assert tmp_db.get_project(p.id).sim_day == 1

    asyncio.run(_run())
