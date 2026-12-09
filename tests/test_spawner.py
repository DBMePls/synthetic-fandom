from __future__ import annotations

import asyncio
import json
import random
from typing import Any

from pydantic import BaseModel

from backend.agents.llm_router import LLMRouter, LLMRouterConfig, ProviderResponse, StoryCacheHandle
from backend.agents.spawner import spawn_user_cohort
from backend.core.db import Database
from backend.core.models import StorySignals
from tests.conftest import make_sim_user


class _SpawnerStubAdapter:
    def __init__(self, payload: dict[str, Any] | None = None, *, refused: bool = False) -> None:
        self.payload = payload
        self.refused = refused
        self.prompts: list[str] = []

    async def count_tokens(self, *, model: str, text: str) -> int:
        return 100

    async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
        return "c1", 100

    async def delete_cache(self, cache_id: str) -> None:
        return None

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
        self.prompts.append(prompt)
        if self.refused:
            return ProviderResponse(text=None, refused=True, refusal_reason="SAFETY")
        return ProviderResponse(text=json.dumps(self.payload))


def test_spawn_user_cohort_dedup_platform_siloing_and_guardrails(tmp_db: Database) -> None:
    async def _run() -> None:
        p = tmp_db.create_project(
            "Signal Story",
            "fanfiction",
            "mid",
            fandom_context="Canon backdrop for fanfiction.",
        )
        existing = [
            tmp_db.insert_user(
                make_sim_user(
                    p.id,
                    "taken_handle",
                    display_name="Taken",
                ).model_copy(update={"style_fingerprint": "all lowercase, sparse punctuation"})
            )
        ]
        spaces = tmp_db.list_spaces(p.id)
        default_spaces_by_platform: dict[str, list[str]] = {}
        for s in spaces:
            default_spaces_by_platform.setdefault(s.platform_id, []).append(s.space_id)

        specs = [
            {
                "handle": "@Taken_Handle" if i < 2 else f"fresh_user_{i}",
                "display_name": f"User {i}",
                "identity_anchor": "Mid-20s commuter who excuses messy pacing if character voice holds.",
                "style_fingerprint": "Standard casing, short declarative sentences, single-line breaks.",
                "temperament": {
                    "stubbornness": 0.4,
                    "friction": 0.5,
                    "irony_shield": 0.6,
                    "effort": 0.5,
                },
                "current_lenses": ["pacing", "dialogue"],
                "activity_drive": 0.6,
                "has_recurring_output_habit": i == 0,
            }
            for i in range(8)
        ]
        adapter = _SpawnerStubAdapter({"users": specs})
        router = LLMRouter(LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=adapter)
        signals = StorySignals(
            tone_maturity=0.7,
            volatility_potential=0.5,
            pacing_tempo=0.6,
            hook_categories=["mystery"],
            demographic_attractors={"slow_burn": 0.8},
        )

        spawned = await spawn_user_cohort(
            router,
            project=p,
            signals=signals,
            count=8,
            current_chapter_num=3,
            current_sim_day=5,
            checkpoint_k=2,
            existing_users=existing,
            default_spaces_by_platform=default_spaces_by_platform,
            rng=random.Random(42),
        )
        assert len(spawned) == 8
        # Prompt includes fanfiction context, existing handle & style diversity guardrails, ~15% wildcard split
        assert "<CANON_FANDOM_CONTEXT>" in adapter.prompts[0]
        assert "taken_handle" in adapter.prompts[0]
        assert "all lowercase, sparse punctuation" in adapter.prompts[0]
        assert "1 readers should be orthogonal wildcard" in adapter.prompts[0]

        # Handles deduplicated against existing & batch
        handles = [u.handle for u in spawned]
        assert len(set(handles)) == 8
        assert "taken_handle" not in handles
        assert "taken_handle_2" in handles
        assert "taken_handle_3" in handles

        # Platform siloing & valid reading states
        single_count = sum(1 for u in spawned if len(u.active_platforms) == 1)
        bridge_count = sum(1 for u in spawned if len(u.active_platforms) >= 2)
        assert single_count >= 4
        assert bridge_count >= 1
        for u in spawned:
            assert u.account_role == "sim"
            assert u.active_spaces
            u.reading_state.validate_against_chapter(3)

        # Graceful empty return on LLM refusal
        ref_router = LLMRouter(
            LLMRouterConfig(retry_base_delay_seconds=0.0),
            gemini_adapter=_SpawnerStubAdapter(refused=True),
        )
        empty = await spawn_user_cohort(
            ref_router,
            project=p,
            signals=signals,
            count=4,
            current_chapter_num=1,
            current_sim_day=0,
            checkpoint_k=None,
            existing_users=existing,
            default_spaces_by_platform=default_spaces_by_platform,
        )
        assert empty == []

    asyncio.run(_run())


def test_chunked_spawner_orthogonal_variance_and_handle_shapes(tmp_db: Database) -> None:
    import statistics

    async def _run() -> None:
        p = tmp_db.create_project("Chunked Story", "original", "niche")
        spaces = tmp_db.list_spaces(p.id)
        default_spaces_by_platform: dict[str, list[str]] = {}
        for s in spaces:
            default_spaces_by_platform.setdefault(s.platform_id, []).append(s.space_id)

        class _ChunkCountingAdapter(_SpawnerStubAdapter):
            def __init__(self) -> None:
                super().__init__(payload=None)
                self.chunk_idx = 0

            async def generate(self, **kwargs: Any) -> ProviderResponse:
                self.prompts.append(kwargs["prompt"])
                idx = self.chunk_idx
                self.chunk_idx += 1
                users = [
                    {
                        "handle": f"c{idx}_user_{j}",
                        "display_name": f"u{idx}{j}",
                        "identity_anchor": "Reads fast for tense standoffs and sharp dialogue.",
                        "style_fingerprint": "lazy all-lowercase",
                        "temperament": {
                            "stubbornness": 0.5,
                            "friction": 0.5,
                            "irony_shield": 0.5,
                            "effort": 0.5,
                        },
                        "current_lenses": ["tension"],
                        "activity_drive": 0.5,
                        "has_recurring_output_habit": False,
                    }
                    for j in range(6)
                ]
                return ProviderResponse(text=json.dumps({"users": users}))

        adapter = _ChunkCountingAdapter()
        router = LLMRouter(LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=adapter)
        spawned = await spawn_user_cohort(
            router,
            project=p,
            signals=StorySignals(hook_categories=["mystery"]),
            count=18,
            current_chapter_num=1,
            current_sim_day=0,
            checkpoint_k=None,
            existing_users=[],
            default_spaces_by_platform=default_spaces_by_platform,
            rng=random.Random(123),
        )
        assert len(spawned) == 18
        assert len(adapter.prompts) == 3
        assert "c0_user_0" in adapter.prompts[1]
        assert "c1_user_0" in adapter.prompts[2]
        assert "handle_shape=" in adapter.prompts[0]
        # Python-enforced bimodal temperament variance even though stub returned constant 0.5
        stub_vals = [u.temperament.stubbornness for u in spawned if u.temperament is not None]
        fric_vals = [u.temperament.friction for u in spawned if u.temperament is not None]
        assert statistics.stdev(stub_vals) > 0.15
        assert statistics.stdev(fric_vals) > 0.15

    asyncio.run(_run())
