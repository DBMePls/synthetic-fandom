from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel

from backend.agents.llm_router import LLMRouter, LLMRouterConfig, ProviderResponse, StoryCacheHandle
from backend.core.models import Chapter, HistoricalSignals, StorySignals
from backend.core.signals import (
    build_cadence_trend,
    compute_drift_score,
    extract_chapter_signals,
    update_historical_signals,
)


def _ch(num: int, words: int, day: int) -> Chapter:
    return Chapter(
        id=f"c{num}",
        project_id="p1",
        chapter_num=num,
        title=f"Ch {num}",
        raw_text="word " * words,
        word_count=words,
        published_sim_day=day,
    )


class _StubAdapter:
    def __init__(self, response: ProviderResponse) -> None:
        self.response = response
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
        return self.response


def test_build_cadence_trend_variants() -> None:
    t1 = build_cadence_trend([], current_word_count=1200, days_since_last_chapter=0)
    assert "initial release" in t1
    assert "silent author" in t1

    prior = [_ch(1, 1000, 0), _ch(2, 1000, 3), _ch(3, 1000, 6)]
    same_day = build_cadence_trend(
        prior, current_word_count=1500, days_since_last_chapter=0, recent_human_author_posts=1
    )
    assert "same-day multi-chapter drop" in same_day
    assert "longer (+50%)" in same_day
    assert "occasional author presence" in same_day

    hiatus = build_cadence_trend(
        prior, current_word_count=600, days_since_last_chapter=21, recent_human_author_posts=4
    )
    assert "post-hiatus return (21d gap)" in hiatus
    assert "shorter (-40%)" in hiatus
    assert "active author presence" in hiatus


def test_drift_score_and_historical_baseline() -> None:
    empty_hist = HistoricalSignals()
    s1 = StorySignals(
        tone_maturity=0.4,
        volatility_potential=0.3,
        pacing_tempo=0.5,
        hook_categories=["mystery", "ensemble"],
        demographic_attractors={"slow_burn": 0.8},
    )
    # Chapter 1 baseline is always 0.0
    assert compute_drift_score(s1, empty_hist) == 0.0

    hist1 = update_historical_signals(empty_hist, s1)
    assert hist1.chapters_seen == 1
    assert hist1.hook_weights["mystery"] == 1.0

    # Smooth continuation has low drift
    s_smooth = StorySignals(
        tone_maturity=0.42,
        volatility_potential=0.32,
        pacing_tempo=0.48,
        hook_categories=["mystery", "ensemble"],
        demographic_attractors={"slow_burn": 0.75},
    )
    # Sharp pivot has high drift
    s_whiplash = StorySignals(
        tone_maturity=0.95,
        volatility_potential=0.95,
        pacing_tempo=0.95,
        hook_categories=["horror", "betrayal"],
        demographic_attractors={"action": 0.9},
    )
    drift_smooth = compute_drift_score(s_smooth, hist1)
    drift_whiplash = compute_drift_score(s_whiplash, hist1)
    assert 0.0 <= drift_smooth < 0.15
    assert drift_whiplash > 0.60
    assert drift_whiplash > drift_smooth


def test_extract_chapter_signals_fanfiction_and_fallback() -> None:
    async def _run() -> None:
        ok_adapter = _StubAdapter(
            ProviderResponse(
                text=(
                    '{"tone_maturity": 0.7, "volatility_potential": 0.6, '
                    '"pacing_tempo": 0.8, "hook_categories": ["Politics", " Intrigue "], '
                    '"demographic_attractors": {"strategy": 0.9}}'
                )
            )
        )
        router = LLMRouter(
            LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=ok_adapter
        )
        tracker = router.create_usage_tracker()
        sig, hist = await extract_chapter_signals(
            router,
            chapter_num=1,
            title="Opening",
            raw_text="Prose text.",
            author_note="Author note text.",
            work_type="fanfiction",
            fandom_context="Existing canon backdrop.",
            historical=HistoricalSignals(),
            tracker=tracker,
        )
        assert sig.drift_score == 0.0
        assert sig.hook_categories == ["politics", "intrigue"]
        assert hist.chapters_seen == 1
        assert "<CANON_FANDOM_CONTEXT>" in ok_adapter.prompts[0]
        assert "<AUTHOR_NOTE>" in ok_adapter.prompts[0]

        # Graceful fallback on refusal
        ref_adapter = _StubAdapter(ProviderResponse(text=None, refused=True, refusal_reason="SAFETY"))
        router_ref = LLMRouter(
            LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=ref_adapter
        )
        tracker_ref = router_ref.create_usage_tracker()
        fb_sig, fb_hist = await extract_chapter_signals(
            router_ref,
            chapter_num=2,
            title="Second",
            raw_text="Prose.",
            historical=hist,
            tracker=tracker_ref,
        )
        assert fb_sig.drift_score == 0.0
        assert fb_hist.chapters_seen == 2
        assert any("fell back" in w for w in tracker_ref.warnings)

    asyncio.run(_run())


def test_focal_anchors_verbatim_verification_and_fallback() -> None:
    from backend.core.signals import _fallback_verbatim_anchors, _verify_verbatim_anchors

    chapter_text = (
        "The tide at Port Veren went out three hours early on the night the bell tower cracked.\n\n"
        "Mara set the brass ledger on his desk while the broken harbor seal sat split through the crown.\n\n"
        "Three cargo manifests had been crossed out in red chalk beside the missing vessel name.\n\n"
        "Outside the squall drove the dockworkers under the tarped eaves of the fish market.\n\n"
        "Nine lanterns moved along the breakwater before the customs cutters broke the chain.\n\n"
        "Tomas latched the wooden shutter from the inside and stared at the ink on his knuckles."
    )
    verified = _verify_verbatim_anchors(
        [
            '"the bell tower cracked"',
            "split through the crown",
            "totally fabricated paraphrase not in text",
            "two words",
            "crossed out in red chalk",
        ],
        chapter_text,
    )
    assert verified == [
        "the bell tower cracked",
        "split through the crown",
        "crossed out in red chalk",
    ]

    topped = _fallback_verbatim_anchors(chapter_text, target_count=6, existing=verified)
    assert len(topped) == 6
    norm_lower = " ".join(chapter_text.split()).lower()
    for anchor in topped:
        assert anchor.lower() in norm_lower
