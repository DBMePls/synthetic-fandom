from __future__ import annotations

import asyncio
import json
import random
from typing import Any

from pydantic import BaseModel

from backend.agents.broker import BrokeredPrompt, MomentaryRegister
from backend.agents.generator import generate_wave_nodes, sample_node_type_for_wave
from backend.agents.llm_router import (
    LLMRouter,
    LLMRouterConfig,
    ProviderResponse,
    StoryCacheHandle,
)
from backend.core.db import Database
from backend.platforms.registry import get_cartridge
from tests.conftest import make_sim_user


class _GenStubAdapter:
    def __init__(self, responses: list[ProviderResponse]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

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
        self.calls.append({"model": model, "cache_handle": cache_handle})
        return self.responses.pop(0)


def _brokered(
    user: Any,
    *,
    platform_id: str,
    space_id: str,
    node_type: Any,
    requires_title: bool,
    skim_xml_prefix: str | None = None,
) -> BrokeredPrompt:
    return BrokeredPrompt(
        user=user,
        platform_id=platform_id,
        space_id=space_id,
        node_type=node_type,
        system_instruction="sys",
        prompt="write post",
        cache_handle=None,
        skim_xml_prefix=skim_xml_prefix,
        register=MomentaryRegister(
            effective_effort=0.5,
            effective_irony_shield=0.5,
            mask_slip_mode="baseline",
            length_band="brief",
            focus_mode="visceral_reaction",
            temperature=0.85,
        ),
        allow_discourse_model=skim_xml_prefix is None,
        requires_title=requires_title,
    )


def test_generator_title_enforcement_skim_budget_and_refusal_isolation(tmp_db: Database) -> None:
    async def _run() -> None:
        p = tmp_db.create_project("Story", "original", "mid")
        u1 = make_sim_user(p.id, "u1")
        u2 = make_sim_user(p.id, "u2")
        u3 = make_sim_user(p.id, "u3")

        adapter = _GenStubAdapter(
            [
                # u1: titled veddit thread omitting title -> fallback title synthesized
                ProviderResponse(text=json.dumps({"title": None, "body": "Strong chapter pacing.", "tags": ["Pacing"]})),
                # u2: untitled pwitter post emitting title -> title stripped to None; uses skim_xml_prefix
                ProviderResponse(text=json.dumps({"title": "Should Strip", "body": "Quick reaction!", "tags": []})),
                # u3: safety refusal -> isolated skip
                ProviderResponse(text=None, refused=True, refusal_reason="SAFETY"),
            ]
        )
        router = LLMRouter(
            LLMRouterConfig(max_cached_calls_per_tick=5, retry_base_delay_seconds=0.0),
            gemini_adapter=adapter,
        )
        tracker = router.create_usage_tracker()

        prompts = [
            _brokered(u1, platform_id="veddit", space_id="veddit:v/story", node_type="thread", requires_title=True),
            _brokered(
                u2,
                platform_id="pwitter",
                space_id="pwitter:global",
                node_type="post",
                requires_title=False,
                skim_xml_prefix='<NEWLY_RELEASED_CHAPTER num="2">text</NEWLY_RELEASED_CHAPTER>',
            ),
            _brokered(u3, platform_id="pwitter", space_id="pwitter:global", node_type="post", requires_title=False),
        ]
        nodes = await generate_wave_nodes(
            router,
            prompts,
            tick_id="t1",
            stage="wave_1b",
            sim_day=0,
            timestamps=["Day 0000 10:00", "Day 0000 10:05", "Day 0000 10:10"],
            current_chapter_num=2,
            tracker=tracker,
        )
        assert len(nodes) == 2
        assert nodes[0].payload.title == "Strong chapter pacing."
        assert nodes[1].payload.title is None
        assert nodes[1].payload.tags == ["discussion"]
        # Skim slice was wrapped as verbatim_prefix and counted against MAX_CACHED_CALLS_PER_TICK
        assert tracker.cached_calls_used == 1
        assert tracker.refusal_skips == 1

    asyncio.run(_run())


def test_sample_node_type_creative_habit_bias() -> None:
    pw = get_cartridge("pwitter")
    plain = make_sim_user("p1", "plain").model_copy(
        update={"identity_anchor": "Casual commuter reading on mobile.", "current_lenses": []}
    )
    creative = make_sim_user("p1", "artist").model_copy(
        update={"identity_anchor": "Enjoys sketching visual fanwork concepts.", "current_lenses": ["illustration"]}
    )
    rng1 = random.Random(10)
    rng2 = random.Random(10)
    plain_fw = sum(1 for _ in range(300) if sample_node_type_for_wave(plain, pw, "wave_1b", rng=rng1) == "fanwork")
    creative_fw = sum(1 for _ in range(300) if sample_node_type_for_wave(creative, pw, "wave_1b", rng=rng2) == "fanwork")
    assert creative_fw > plain_fw
