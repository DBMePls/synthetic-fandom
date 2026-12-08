from __future__ import annotations

import asyncio
import json
from typing import Any

from pydantic import BaseModel

from backend.agents.aftermath import (
    age_active_memes,
    clamp_proposed_reading_state,
    run_aftermath,
)
from backend.agents.llm_router import (
    LLMRouter,
    LLMRouterConfig,
    ProviderResponse,
    StoryCacheHandle,
)
from backend.core.db import Database
from backend.core.models import MemeEntry, ReadingState, TickMetadata, ZeitgeistState
from tests.conftest import make_content_node, make_sim_user


class _AftermathStubAdapter:
    def __init__(self, macro_json: dict[str, Any], micro_json: dict[str, Any]) -> None:
        self.macro_json = macro_json
        self.micro_json = micro_json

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
        if "Update the global community cultural state" in prompt:
            return ProviderResponse(text=json.dumps(self.macro_json))
        return ProviderResponse(text=json.dumps(self.micro_json))


def test_age_memes_and_clamp_reading_state() -> None:
    aged = age_active_memes([MemeEntry(id="m1", phrase="exact phrase", origin_chapter=1, age_ticks=2)])
    assert aged[0].age_ticks == 3
    assert aged[0].id == "m1"

    # caught_up -> dropped_lurking allowed
    cu = ReadingState(status="caught_up", last_chapter_read=3)
    assert clamp_proposed_reading_state(cu, "dropped_lurking", 3).status == "dropped_lurking"

    # behind(0) -> dropped_lurking clamped to osmosis_only(0)
    b0 = ReadingState(status="behind", last_chapter_read=0)
    clamped_b0 = clamp_proposed_reading_state(b0, "dropped_lurking", 3)
    assert clamped_b0.status == "osmosis_only"
    assert clamped_b0.last_chapter_read == 0

    # osmosis_only -> behind(0) allowed; osmosis_only -> caught_up REJECTED
    os0 = ReadingState(status="osmosis_only", last_chapter_read=0)
    assert clamp_proposed_reading_state(os0, "behind", 3).status == "behind"
    assert clamp_proposed_reading_state(os0, "caught_up", 3).status == "osmosis_only"


def test_run_aftermath_hard_validation_and_pending_sweep(tmp_db: Database) -> None:
    async def _run() -> None:
        p = tmp_db.create_project("Story", "original", "mid")
        author = tmp_db.get_human_author(p.id)
        u_sim = tmp_db.insert_user(
            make_sim_user(p.id, "sim1", reading_state=ReadingState(status="behind", last_chapter_read=0))
        )
        tmp_db.upsert_zeitgeist(
            p.id,
            0,
            ZeitgeistState(
                active_memes_with_age=[
                    MemeEntry(id="m_keep", phrase="keep me", origin_chapter=1, age_ticks=1),
                    MemeEntry(id="m_retire", phrase="retire me", origin_chapter=1, age_ticks=4),
                ]
            ),
        )

        # Prior completed tick with aftermath_pending=True
        t_pending = tmp_db.create_tick(
            p.id,
            "human_intervention",
            start_sim_day=0,
            sim_day=0,
            metadata=TickMetadata(aftermath_pending=True),
        )
        tmp_db.complete_tick(t_pending.id, advance_project_clock=False)

        t_cur = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)
        real_node = make_content_node(p, t_cur, u_sim.id, node_id="real_n1", body="Exact emergent phrase!")
        tmp_db.insert_content_nodes([real_node])

        macro = {
            "demographic_balance": "mixed",
            "dominant_vibe": "lively",
            "retire_meme_ids": ["m_retire"],
            "new_memes": [{"phrase": "Exact emergent phrase!", "origin_chapter": 1}],
            "fault_lines": ["split A"],
            "fanon_myths": ["myth A"],
            "author_perception": "engaged",
            "platform_splits": [{"platform_id": "pwitter", "summary": "fast"}],
            "iconic_moments": [
                {"node_id": "real_n1", "author_handle": "@sim1", "chapter_num": 1, "note": "valid"},
                {"node_id": "hallucinated_id", "author_handle": "ghost", "chapter_num": 1, "note": "bad"},
            ],
            "active_predictions": [],
            "space_culture_updates": [
                {"space_id": "pwitter:global", "local_culture_note": "Fast reactions."},
                {"space_id": "fake:space", "local_culture_note": "Should be dropped."},
            ],
        }
        micro = {
            "user_updates": [
                {
                    "user_id": u_sim.id,
                    "new_history_bullet": "Posted early.",
                    "updated_lenses": ["pacing"],
                    "proposed_reading_status": "dropped_lurking",  # behind(0) -> clamped to osmosis_only
                },
                {
                    "user_id": author.id,  # non-sim -> MUST be dropped
                    "new_history_bullet": "Illegal mutation",
                },
                {
                    "user_id": "nonexistent_user",  # hallucinated -> MUST be dropped
                    "new_history_bullet": "Ghost",
                },
            ]
        }

        router = LLMRouter(
            LLMRouterConfig(retry_base_delay_seconds=0.0),
            gemini_adapter=_AftermathStubAdapter(macro, micro),
        )
        res = await run_aftermath(
            tmp_db, router, project=p, tick=t_cur, current_chapter_num=1
        )
        assert res.swept_pending_tick_ids == [t_pending.id]
        assert res.zeitgeist.known_figures == []
        # Deterministic meme aging & delta ownership
        meme_by_phrase = {m.phrase: m for m in res.zeitgeist.active_memes_with_age}
        assert "retire me" not in meme_by_phrase
        assert meme_by_phrase["keep me"].age_ticks == 2
        assert meme_by_phrase["Exact emergent phrase!"].age_ticks == 0
        # Hallucinated node_id dropped & leading '@' stripped from author_handle
        assert [r.node_id for r in res.zeitgeist.iconic_moments] == ["real_n1"]
        assert res.zeitgeist.iconic_moments[0].author_handle == "sim1"
        assert res.zeitgeist.platform_splits == {"pwitter": "fast"}
        # Unknown space_id dropped
        assert list(res.space_culture_notes.keys()) == ["pwitter:global"]
        # Non-sim & ghost user_ids dropped; behind(0) clamped to osmosis_only
        assert list(res.sim_user_updates.keys()) == [u_sim.id]
        assert res.sim_user_updates[u_sim.id]["reading_state"].status == "osmosis_only"

    asyncio.run(_run())
