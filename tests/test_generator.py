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


def test_timeline_burst_and_nested_subtree_validation(tmp_db: Database) -> None:
    from backend.agents.broker import build_nested_subtree_prompt, build_timeline_burst_prompt
    from backend.agents.generator import (
        generate_nested_subtree_nodes,
        generate_timeline_burst_nodes,
    )
    from backend.core.models import ZeitgeistState
    from tests.conftest import make_content_node

    async def _run() -> None:
        p = tmp_db.create_project("Burst Story", "original", "niche")
        pw = get_cartridge("pwitter")
        vd = get_cartridge("veddit")
        pw_sp = tmp_db.get_space(p.id, "pwitter:global")
        vd_sp = tmp_db.get_space(p.id, "veddit:v/burst_story")
        assert pw_sp is not None and vd_sp is not None

        u1 = tmp_db.insert_user(make_sim_user(p.id, "u1", user_id="u1"))
        u2 = tmp_db.insert_user(make_sim_user(p.id, "u2", user_id="u2"))
        u3 = tmp_db.insert_user(make_sim_user(p.id, "u3", user_id="u3"))
        tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

        seed_post = make_content_node(
            p, tick, u3.id, node_id="seed_1", platform_id="pwitter", space_id=pw_sp.space_id, body="Seed take"
        )
        vd_root = make_content_node(
            p, tick, u3.id, node_id="vd_root", platform_id="veddit", space_id=vd_sp.space_id,
            node_type="thread", title="Main thread", body="Opening thought"
        )
        tmp_db.insert_content_nodes([seed_post, vd_root])

        # 1. Timeline burst: intra-burst p1 quote + seed e1 reply + hallucinated author dropped
        tb_spec = build_timeline_burst_prompt(
            project=p,
            cartridge=pw,
            space=pw_sp,
            users=[u1, u2],
            allowed_node_types=["post", "quote", "reply"],
            cache_handle=None,
            allow_discourse_model=True,
            zeitgeist=ZeitgeistState(),
            current_chapter_num=1,
            seed_nodes=[seed_post],
            handle_by_id={u1.id: u1.handle, u2.id: u2.handle, u3.id: u3.handle},
            rng=random.Random(1),
        )
        tb_adapter = _GenStubAdapter(
            [
                ProviderResponse(
                    text=json.dumps(
                        {
                            "items": [
                                {"item_ref": "p1", "author_id": "u1", "node_type": "post", "target_ref": None, "body": "first take", "tags": ["ch1"]},
                                {"item_ref": "p2", "author_id": "u2", "node_type": "quote", "target_ref": "p1", "body": "quoting u1!", "tags": ["ch1"]},
                                {"item_ref": "p3", "author_id": "ghost", "node_type": "post", "target_ref": None, "body": "bad", "tags": ["x"]},
                            ]
                        }
                    )
                )
            ]
        )
        tb_router = LLMRouter(LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=tb_adapter)
        tb_nodes = await generate_timeline_burst_nodes(
            tb_router,
            [tb_spec],
            tick_id=tick.id,
            stage="wave_1b",
            sim_day=0,
            timestamps_by_batch=[["Day 0000 10:00", "Day 0000 10:02"]],
        )
        assert len(tb_nodes) == 2
        assert tb_nodes[0].node_type == "post"
        assert tb_nodes[1].node_type == "quote"
        assert tb_nodes[1].payload.quoted_node_id == tb_nodes[0].id

        # 2. Nested subtree: anchor -> t1 -> t2 -> t3 (depth 3!) + self-reply rejected
        st_spec = build_nested_subtree_prompt(
            db=tmp_db,
            project=p,
            anchor_node=vd_root,
            root_node=vd_root,
            cartridge=vd,
            space=vd_sp,
            users=[u1, u2],
            target_turns=3,
            max_turns_by_user={"u1": 2, "u2": 1},
            cache_handle=None,
            allow_discourse_model=True,
            zeitgeist=ZeitgeistState(),
            current_chapter_num=1,
            rng=random.Random(2),
        )
        st_adapter = _GenStubAdapter(
            [
                ProviderResponse(
                    text=json.dumps(
                        {
                            "turns": [
                                {"turn_ref": "t1", "parent_ref": "anchor", "author_id": "u1", "body": "level 1", "tags": ["a"]},
                                {"turn_ref": "t2", "parent_ref": "t1", "author_id": "u2", "body": "level 2", "tags": ["a"]},
                                {"turn_ref": "t3", "parent_ref": "t2", "author_id": "u1", "body": "level 3", "tags": ["a"]},
                            ]
                        }
                    )
                )
            ]
        )
        st_router = LLMRouter(LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=st_adapter)
        st_nodes = await generate_nested_subtree_nodes(
            st_router,
            [st_spec],
            tick_id=tick.id,
            stage="wave_2a",
            sim_day=0,
            timestamps_by_batch=[["Day 0000 12:00", "Day 0000 12:02", "Day 0000 12:04"]],
        )
        assert len(st_nodes) == 3
        assert st_nodes[0].parent_id == vd_root.id
        assert st_nodes[1].parent_id == st_nodes[0].id
        assert st_nodes[2].parent_id == st_nodes[1].id
        # Verify topological FK-safe DB insert
        tmp_db.insert_content_nodes(st_nodes)

    asyncio.run(_run())
