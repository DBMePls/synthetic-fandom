from __future__ import annotations

import asyncio
import random
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from backend.agents.llm_router import (
    CacheRoutingError,
    CheckpointBudgetError,
    GeminiProviderAdapter,
    LLMRouter,
    LLMRouterConfig,
    OpenAICompatProviderAdapter,
    ProviderResponse,
    StoryCacheHandle,
    build_checkpoint_xml,
    build_full_story_xml,
    build_skim_slice_xml,
    compute_agent_temperature,
)
from backend.core.models import Chapter, TickMetadata, UserTemperament


class StrictSampleOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    score: int


def _make_chapter(
    num: int,
    raw_text: str,
    *,
    author_note: str = "",
) -> Chapter:
    return Chapter(
        id=f"ch_{num}",
        project_id="proj_1",
        chapter_num=num,
        title=f"Chapter {num}",
        raw_text=raw_text,
        word_count=len(raw_text.split()),
        author_note=author_note,
        published_sim_day=num,
    )


class FakeProviderAdapter:
    def __init__(
        self,
        *,
        token_count_override: int | None = None,
        responses: list[ProviderResponse | Exception] | None = None,
        delay_seconds: float = 0.0,
    ) -> None:
        self.token_count_override = token_count_override
        self.responses = list(responses or [])
        self.delay_seconds = delay_seconds
        self.generate_calls: list[dict[str, Any]] = []
        self.created_caches: list[dict[str, Any]] = []
        self.deleted_caches: list[str] = []
        self.active_in_flight = 0
        self.max_in_flight = 0

    async def count_tokens(self, *, model: str, text: str) -> int:
        if self.token_count_override is not None:
            return self.token_count_override
        return max(1, (len(text) + 3) // 4)

    async def create_cache(
        self,
        *,
        model: str,
        verbatim_xml: str,
        system_instruction: str,
        ttl_minutes: int,
    ) -> tuple[str, int]:
        cid = f"cachedContents/fake_{len(self.created_caches) + 1}"
        tokens = await self.count_tokens(model=model, text=verbatim_xml)
        self.created_caches.append(
            {
                "cache_id": cid,
                "model": model,
                "verbatim_xml": verbatim_xml,
                "system_instruction": system_instruction,
                "ttl_minutes": ttl_minutes,
            }
        )
        return cid, tokens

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
        self.active_in_flight += 1
        self.max_in_flight = max(self.max_in_flight, self.active_in_flight)
        try:
            if self.delay_seconds > 0:
                await asyncio.sleep(self.delay_seconds)
            self.generate_calls.append(
                {
                    "model": model,
                    "prompt": prompt,
                    "system_instruction": system_instruction,
                    "temperature": temperature,
                    "cache_handle": cache_handle,
                    "response_model": response_model,
                }
            )
            if self.responses:
                nxt = self.responses.pop(0)
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt
            return ProviderResponse(
                text="ok",
                prompt_tokens=100,
                cached_tokens=80 if cache_handle else 0,
                completion_tokens=20,
            )
        finally:
            self.active_in_flight -= 1


# ---------------------------------------------------------------------------
# 1. Verbatim XML Builders
# ---------------------------------------------------------------------------


def test_verbatim_xml_builders_preserve_prose_notes_and_knowledge_walls() -> None:
    ch1 = _make_chapter(1, 'Line 1 & "verbatim" <raw>', author_note="Note on Ch 1")
    ch2 = _make_chapter(2, "Chapter two prose.", author_note="")
    ch3 = _make_chapter(3, "Chapter three finale.", author_note="Note on Ch 3")

    # Chapter 1 original: no <PREVIOUSLY_PUBLISHED_CHAPTERS>, no <CANON_FANDOM_CONTEXT>
    xml_ch1 = build_full_story_xml([ch1], work_type="original", fandom_context="ignored")
    assert "<CANON_FANDOM_CONTEXT>" not in xml_ch1
    assert "<PREVIOUSLY_PUBLISHED_CHAPTERS>" not in xml_ch1
    assert '<NEWLY_RELEASED_CHAPTER num="1">' in xml_ch1
    assert 'Line 1 & "verbatim" <raw>' in xml_ch1
    assert "<AUTHOR_NOTE>\nNote on Ch 1\n</AUTHOR_NOTE>" in xml_ch1

    # Multi-chapter fanfiction: includes canon context + historical & current author notes
    xml_full = build_full_story_xml(
        [ch3, ch1, ch2], work_type="fanfiction", fandom_context="Shared canon setting."
    )
    assert "<CANON_FANDOM_CONTEXT>\nShared canon setting.\n</CANON_FANDOM_CONTEXT>" in xml_full
    assert "<PREVIOUSLY_PUBLISHED_CHAPTERS>" in xml_full
    assert '<CHAPTER num="1">' in xml_full
    assert "<AUTHOR_NOTE>\nNote on Ch 1\n</AUTHOR_NOTE>" in xml_full
    assert '<CHAPTER num="2">\nChapter two prose.\n</CHAPTER>' in xml_full
    assert '<NEWLY_RELEASED_CHAPTER num="3">' in xml_full
    assert "<AUTHOR_NOTE>\nNote on Ch 3\n</AUTHOR_NOTE>" in xml_full

    # Checkpoint K=2 strictly excludes Chapter 3
    xml_k2 = build_checkpoint_xml([ch1, ch2, ch3], checkpoint_k=2)
    assert '<CHAPTER num="1">' in xml_k2
    assert '<NEWLY_RELEASED_CHAPTER num="2">' in xml_k2
    assert "Chapter three finale." not in xml_k2
    assert "Note on Ch 3" not in xml_k2

    # Skim slice emits only NEWLY_RELEASED_CHAPTER without prior chapters
    xml_skim = build_skim_slice_xml(ch3, work_type="fanfiction", fandom_context="Canon")
    assert "<PREVIOUSLY_PUBLISHED_CHAPTERS>" not in xml_skim
    assert '<NEWLY_RELEASED_CHAPTER num="3">' in xml_skim
    assert "Chapter three finale." in xml_skim
    assert "Note on Ch 3" in xml_skim


# ---------------------------------------------------------------------------
# 2. Cache Warm, Fallback, Lazy Re-Warm & Eviction
# ---------------------------------------------------------------------------


def test_cache_min_threshold_fallback_and_explicit_eviction() -> None:
    async def _run() -> None:
        ch1 = _make_chapter(1, "Short chapter text.")
        cfg = LLMRouterConfig(
            cache_story_model="gemini-2.5-flash",
            min_explicit_cache_tokens=500,
            story_cache_ttl_minutes=15,
            retry_base_delay_seconds=0.0,
        )

        # Below threshold -> verbatim_prefix fallback
        fake_low = FakeProviderAdapter(token_count_override=120)
        router_low = LLMRouter(cfg, gemini_adapter=fake_low)
        tracker_low = router_low.create_usage_tracker()
        async with router_low.cache_session(tracker_low) as session:
            handle = await session.warm_full_story([ch1])
            assert handle.mode == "verbatim_prefix"
            assert handle.cache_id is None
            assert fake_low.created_caches == []
            assert tracker_low.prefix_fallbacks == 1

        # Above threshold -> explicit_cache, evicted even on exception inside block
        fake_high = FakeProviderAdapter(token_count_override=5000)
        router_high = LLMRouter(cfg, gemini_adapter=fake_high)
        tracker_high = router_high.create_usage_tracker()
        with pytest.raises(RuntimeError, match="boom"):
            async with router_high.cache_session(tracker_high) as session:
                handle = await session.warm_full_story([ch1])
                assert handle.mode == "explicit_cache"
                assert handle.cache_id == "cachedContents/fake_1"
                assert fake_high.created_caches[0]["ttl_minutes"] == 15
                raise RuntimeError("boom")

        assert fake_high.deleted_caches == ["cachedContents/fake_1"]
        assert tracker_high.explicit_caches_created == 1
        assert tracker_high.explicit_caches_evicted == 1

        # Lazy re-warm after explicit eviction
        tracker_rewarm = router_high.create_usage_tracker()
        async with router_high.cache_session(tracker_rewarm) as session:
            h1 = await session.warm_full_story([ch1])
            await router_high.evict_cache(h1, tracker=tracker_rewarm)
            assert h1.evicted is True
            h2 = await session.get_or_rewarm_full_story([ch1])
            assert h2.evicted is False
            assert h2.cache_id != h1.cache_id
        assert len(fake_high.deleted_caches) == 3

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. Checkpoint Guardrails (Single Bucket K + >=2 Behind Users)
# ---------------------------------------------------------------------------


def test_checkpoint_cache_guardrails() -> None:
    async def _run() -> None:
        chapters = [_make_chapter(i, f"Chapter {i} content.") for i in range(1, 5)]
        cfg = LLMRouterConfig(
            cache_story_model="gemini-2.5-flash",
            min_explicit_cache_tokens=1000,
            retry_base_delay_seconds=0.0,
        )
        fake = FakeProviderAdapter(token_count_override=2000)
        router = LLMRouter(cfg, gemini_adapter=fake)
        tracker = router.create_usage_tracker()

        async with router.cache_session(tracker) as session:
            # Invalid K >= current_chapter_num
            with pytest.raises(ValueError):
                await session.warm_checkpoint(
                    chapters, checkpoint_k=4, current_chapter_num=4, participating_behind_count=3
                )

            # Above threshold with only 1 behind user -> skipped (returns None)
            skipped = await session.warm_checkpoint(
                chapters, checkpoint_k=2, current_chapter_num=4, participating_behind_count=1
            )
            assert skipped is None
            assert tracker.checkpoint_skipped_single_user is True
            assert fake.created_caches == []

            # With >= 2 behind users -> warms explicit checkpoint cache
            cp = await session.warm_checkpoint(
                chapters, checkpoint_k=2, current_chapter_num=4, participating_behind_count=2
            )
            assert cp is not None
            assert cp.mode == "explicit_cache"
            assert cp.max_chapter_num == 2
            assert tracker.active_checkpoint_k == 2

            # Requesting a second distinct K in the same tick raises CheckpointBudgetError
            with pytest.raises(CheckpointBudgetError):
                await session.warm_checkpoint(
                    chapters, checkpoint_k=3, current_chapter_num=4, participating_behind_count=2
                )

        assert fake.deleted_caches == [cp.cache_id]

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. Hard Cache Routing, Multi-Model Routing & MAX_CACHED_CALLS_PER_TICK
# ---------------------------------------------------------------------------


def test_hard_cache_routing_and_budget_overflow_both_modes() -> None:
    async def _run() -> None:
        ch1 = _make_chapter(1, "Story text.")
        cfg = LLMRouterConfig(
            cache_story_model="gemini-2.5-flash",
            discourse_model="openrouter/meta-llama-3",
            structured_json_model="gemini-2.5-flash",
            max_cached_calls_per_tick=2,
            min_explicit_cache_tokens=1000,
            retry_base_delay_seconds=0.0,
        )
        fake_gem = FakeProviderAdapter(token_count_override=2000)
        fake_oai = FakeProviderAdapter()
        router = LLMRouter(cfg, gemini_adapter=fake_gem, openai_adapter=fake_oai)
        tracker = router.create_usage_tracker()

        async with router.cache_session(tracker) as session:
            handle = await session.warm_full_story([ch1])

            # Even with role="discourse", attached cache_handle ALWAYS routes to CACHE_STORY_MODEL
            r1 = await router.generate_text(
                "react", role="discourse", cache_handle=handle, tracker=tracker
            )
            assert r1.ok is True
            assert r1.model_used == "gemini-2.5-flash"
            assert len(fake_gem.generate_calls) == 1
            assert len(fake_oai.generate_calls) == 0

            # Conflicting model_override with attached cache raises CacheRoutingError
            with pytest.raises(CacheRoutingError):
                router.resolve_model(
                    "cache_story",
                    cache_handle=handle,
                    model_override="openrouter/meta-llama-3",
                )

            # Use 2nd cached call slot
            r2 = await router.generate_text("react 2", cache_handle=handle, tracker=tracker)
            assert r2.ok is True
            assert tracker.cached_calls_used == 2

            # 3rd call with allow_detached_overflow=False -> skips with budget reason
            r3 = await router.generate_text(
                "react 3", cache_handle=handle, tracker=tracker, allow_detached_overflow=False
            )
            assert r3.ok is False
            assert r3.skipped is True
            assert r3.skip_reason == "cached_call_budget_exceeded"

            # 3rd call with allow_detached_overflow=True -> detaches and routes to DISCOURSE_MODEL
            r4 = await router.generate_text(
                "react 4", cache_handle=handle, tracker=tracker, allow_detached_overflow=True
            )
            assert r4.ok is True
            assert r4.detached_overflow is True
            assert r4.used_cache is False
            assert r4.model_used == "openrouter/meta-llama-3"
            assert len(fake_oai.generate_calls) == 1
            assert tracker.detached_overflow_calls == 1

        # Safeguard #2: verbatim_prefix calls ALSO count against MAX_CACHED_CALLS_PER_TICK
        fake_low = FakeProviderAdapter(token_count_override=50)
        router_low = LLMRouter(cfg, gemini_adapter=fake_low, openai_adapter=fake_oai)
        tracker_low = router_low.create_usage_tracker()
        async with router_low.cache_session(tracker_low) as session:
            prefix_handle = await session.warm_full_story([ch1])
            assert prefix_handle.mode == "verbatim_prefix"
            await router_low.generate_text("p1", cache_handle=prefix_handle, tracker=tracker_low)
            await router_low.generate_text("p2", cache_handle=prefix_handle, tracker=tracker_low)
            r_over = await router_low.generate_text(
                "p3", cache_handle=prefix_handle, tracker=tracker_low, allow_detached_overflow=False
            )
            assert tracker_low.cached_calls_used == 2
            assert r_over.skip_reason == "cached_call_budget_exceeded"

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 5. Context-Limit Warning Telemetry
# ---------------------------------------------------------------------------


def test_context_limit_warning_telemetry_never_drops_chapters() -> None:
    async def _run() -> None:
        ch1 = _make_chapter(1, "Full verbatim chapter content.")
        cfg = LLMRouterConfig(
            cache_story_context_limit=1000,
            context_warning_ratio=0.80,
            min_explicit_cache_tokens=2000,
        )
        fake = FakeProviderAdapter(token_count_override=960)
        router = LLMRouter(cfg, gemini_adapter=fake)
        tracker = router.create_usage_tracker()

        handle = await router.warm_story_cache([ch1], tracker=tracker)
        assert "Full verbatim chapter content." in handle.verbatim_xml
        assert tracker.max_story_tokens == 960
        assert any("CRITICAL" in w for w in tracker.warnings)

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 6. Gemini & OpenAI Real Adapter Safeguards (Mocked SDK Clients)
# ---------------------------------------------------------------------------


def test_gemini_adapter_explicit_cache_system_instruction_and_strict_json_safeguards() -> None:
    async def _run() -> None:
        captured: list[dict[str, Any]] = []

        class _FakeModels:
            async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
                captured.append({"model": model, "contents": contents, "config": config})
                return SimpleNamespace(
                    text='{"summary": "concise", "score": 7}',
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=50,
                        cached_content_token_count=40,
                        candidates_token_count=10,
                    ),
                    prompt_feedback=None,
                    candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
                )

            async def count_tokens(self, *, model: str, contents: Any) -> Any:
                return SimpleNamespace(total_tokens=5000)

        fake_client = SimpleNamespace(aio=SimpleNamespace(models=_FakeModels()))
        adapter = GeminiProviderAdapter(
            api_key="test-key", safety_threshold="BLOCK_NONE", client=fake_client
        )
        router = LLMRouter(
            LLMRouterConfig(retry_base_delay_seconds=0.0), gemini_adapter=adapter
        )
        tracker = router.create_usage_tracker()

        explicit_handle = StoryCacheHandle(
            cache_key="full:ch_1",
            mode="explicit_cache",
            model_name="gemini-2.5-flash",
            cache_id="cachedContents/live_1",
            verbatim_xml="<NEWLY_RELEASED_CHAPTER num=\"1\">text</NEWLY_RELEASED_CHAPTER>",
            token_count=5000,
            max_chapter_num=1,
            ttl_minutes=20,
        )

        # Safeguard #1 + #2: explicit_cache + per-call system_instruction + extra="forbid" model
        res = await router.generate_structured(
            "Analyze the chapter.",
            response_model=StrictSampleOutput,
            role="cache_story",
            system_instruction="Per-call persona rules.",
            cache_handle=explicit_handle,
            tracker=tracker,
        )
        assert res.ok is True
        assert res.parsed == StrictSampleOutput(summary="concise", score=7)

        call = captured[0]
        cfg_sent = call["config"]
        assert cfg_sent.cached_content == "cachedContents/live_1"
        assert cfg_sent.system_instruction is None
        assert "Per-call persona rules." in call["contents"]
        assert "Analyze the chapter." in call["contents"]
        assert cfg_sent.response_mime_type == "application/json"
        assert "additionalProperties" not in str(cfg_sent.response_json_schema)
        assert len(cfg_sent.safety_settings) >= 4

    asyncio.run(_run())


def test_openai_adapter_refusal_detection() -> None:
    async def _run() -> None:
        class _FakeCompletions:
            async def create(self, **kwargs: Any) -> Any:
                return SimpleNamespace(
                    usage=SimpleNamespace(
                        prompt_tokens=30, completion_tokens=0, prompt_tokens_details=None
                    ),
                    choices=[
                        SimpleNamespace(
                            finish_reason="content_filter",
                            message=SimpleNamespace(content=None, refusal="blocked"),
                        )
                    ],
                )

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
        adapter = OpenAICompatProviderAdapter(
            api_key="test", base_url="https://openrouter.ai/api/v1", client=fake_client
        )
        router = LLMRouter(
            LLMRouterConfig(
                discourse_model="vendor/model",
                max_retries=2,
                retry_base_delay_seconds=0.0,
            ),
            openai_adapter=adapter,
        )
        tracker = router.create_usage_tracker()
        res = await router.generate_text("hello", role="discourse", tracker=tracker)
        assert res.ok is False
        assert res.skipped is True
        assert res.skip_reason == "safety_refusal"
        assert tracker.refusal_skips == 1
        assert tracker.retry_count == 0

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 7. Temperature Jitter, Concurrency Semaphore, Retries & TickMetadata
# ---------------------------------------------------------------------------


def test_temperature_jitter_bounds_and_weighting() -> None:
    rng = random.Random(42)
    low_irony_high_effort = UserTemperament(irony_shield=0.0, effort=1.0)
    high_irony_low_effort = UserTemperament(irony_shield=1.0, effort=0.0)

    low_samples = [compute_agent_temperature(low_irony_high_effort, rng=rng) for _ in range(50)]
    high_samples = [compute_agent_temperature(high_irony_low_effort, rng=rng) for _ in range(50)]

    assert all(0.75 <= t <= 1.05 for t in low_samples)
    assert all(0.75 <= t <= 1.05 for t in high_samples)
    assert sum(high_samples) / len(high_samples) > sum(low_samples) / len(low_samples)


def test_concurrency_semaphore_retries_malformed_json_and_tick_metadata() -> None:
    async def _run() -> None:
        # Concurrency cap = 2
        fake_sem = FakeProviderAdapter(delay_seconds=0.02)
        router_sem = LLMRouter(
            LLMRouterConfig(max_concurrency=2, retry_base_delay_seconds=0.0),
            gemini_adapter=fake_sem,
        )
        tracker_sem = router_sem.create_usage_tracker()
        await asyncio.gather(
            *[router_sem.generate_text(f"p{i}", tracker=tracker_sem) for i in range(6)]
        )
        assert fake_sem.max_in_flight <= 2

        # Transient error retries and recovers; malformed extra-key JSON skips after retries
        fake_retry = FakeProviderAdapter(
            responses=[
                RuntimeError("429 rate limit"),
                ProviderResponse(text='{"summary": "recovered", "score": 3}', prompt_tokens=10, completion_tokens=5),
                ProviderResponse(text='{"summary": "bad", "score": 1, "extra_key": true}'),
                ProviderResponse(text='{"summary": "bad", "score": 1, "extra_key": true}'),
            ]
        )
        router_retry = LLMRouter(
            LLMRouterConfig(max_retries=1, retry_base_delay_seconds=0.0),
            gemini_adapter=fake_retry,
        )
        tracker = router_retry.create_usage_tracker()

        ok_res = await router_retry.generate_structured(
            "call 1", response_model=StrictSampleOutput, tracker=tracker
        )
        assert ok_res.ok is True
        assert ok_res.parsed == StrictSampleOutput(summary="recovered", score=3)
        assert tracker.retry_count == 1

        bad_res = await router_retry.generate_structured(
            "call 2", response_model=StrictSampleOutput, tracker=tracker
        )
        assert bad_res.ok is False
        assert bad_res.skipped is True
        assert bad_res.skip_reason == "malformed_output"
        assert tracker.parse_error_skips == 1

        # Validates cleanly into Milestone 1 TickMetadata
        meta = TickMetadata(**tracker.to_tick_metadata_fields())
        assert meta.token_usage["retry_count"] == 2
        assert meta.token_usage["parse_error_skips"] == 1

    asyncio.run(_run())


def test_gemini_thinking_budget_by_role_and_unsupported_fallback() -> None:
    async def _run() -> None:
        captured: list[Any] = []
        fail_first_thinking = True

        class _FakeModels:
            async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
                nonlocal fail_first_thinking
                captured.append(config)
                if (
                    model == "gemini-no-zero-think"
                    and config.thinking_config is not None
                    and fail_first_thinking
                ):
                    fail_first_thinking = False
                    raise RuntimeError("400 INVALID_ARGUMENT: Request contains an invalid argument.")
                return SimpleNamespace(
                    text='{"summary": "ok", "score": 5}',
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10,
                        cached_content_token_count=0,
                        candidates_token_count=5,
                    ),
                    prompt_feedback=None,
                    candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
                )

        fake_client = SimpleNamespace(aio=SimpleNamespace(models=_FakeModels()))
        adapter = GeminiProviderAdapter(api_key="k", client=fake_client)
        router = LLMRouter(
            LLMRouterConfig(
                cache_story_model="gemini-3.8-flash",
                discourse_model="gemini-3.5-flash-lite",
                structured_json_model="gemini-3.8-flash",
                gemini_discourse_thinking_budget=0,
                gemini_structured_thinking_budget=None,
                retry_base_delay_seconds=0.0,
            ),
            gemini_adapter=adapter,
        )

        # discourse role -> thinking_budget=0
        r_disc = await router.generate_text("hi", role="discourse")
        assert r_disc.ok is True
        assert captured[0].thinking_config is not None
        assert captured[0].thinking_config.thinking_budget == 0

        # structured_json role -> None (model default)
        r_struct = await router.generate_structured(
            "hi", response_model=StrictSampleOutput, role="structured_json"
        )
        assert r_struct.ok is True
        assert captured[1].thinking_config is None

        # Unsupported model retries once without thinking_config and remembers for next call
        r_fb1 = await router.generate_text(
            "hi", role="discourse", model_override="gemini-no-zero-think"
        )
        assert r_fb1.ok is True
        assert captured[2].thinking_config is not None
        assert captured[3].thinking_config is None

        r_fb2 = await router.generate_text(
            "hi", role="discourse", model_override="gemini-no-zero-think"
        )
        assert r_fb2.ok is True
        assert captured[4].thinking_config is None

    asyncio.run(_run())


def test_implicit_only_cache_create_failure_falls_back_to_verbatim_prefix() -> None:
    async def _run() -> None:
        class _ImplicitOnlyAdapter(FakeProviderAdapter):
            async def create_cache(self, **kwargs: Any) -> tuple[str, int]:
                raise RuntimeError("Explicit caching not supported; use implicit caching")

        chapters = [_make_chapter(1, "Ch 1"), _make_chapter(2, "Ch 2")]
        cfg = LLMRouterConfig(
            cache_story_model="gemini-3.8-flash",
            min_explicit_cache_tokens=500,
            retry_base_delay_seconds=0.0,
        )
        router = LLMRouter(cfg, gemini_adapter=_ImplicitOnlyAdapter(token_count_override=5000))
        tracker = router.create_usage_tracker()

        async with router.cache_session(tracker) as session:
            h_full = await session.warm_full_story(chapters)
            assert h_full.mode == "verbatim_prefix"
            assert h_full.cache_id is None

            h_cp = await session.warm_checkpoint(
                chapters, checkpoint_k=1, current_chapter_num=2, participating_behind_count=2
            )
            assert h_cp is not None
            assert h_cp.mode == "verbatim_prefix"
            assert h_cp.cache_id is None

        assert tracker.prefix_fallbacks == 2
        assert len(tracker.warnings) >= 2

    asyncio.run(_run())


def test_batch_thinking_budget_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_BATCH_THINKING_BUDGET", raising=False)
    cfg_default = LLMRouterConfig.from_env(load_dotenv_file=False)
    assert cfg_default.gemini_batch_thinking_budget == 0

    monkeypatch.setenv("GEMINI_BATCH_THINKING_BUDGET", "256")
    cfg_256 = LLMRouterConfig.from_env(load_dotenv_file=False)
    assert cfg_256.gemini_batch_thinking_budget == 256

    monkeypatch.setenv("GEMINI_BATCH_THINKING_BUDGET", "none")
    cfg_none = LLMRouterConfig.from_env(load_dotenv_file=False)
    assert cfg_none.gemini_batch_thinking_budget is None

    async def _run() -> None:
        recorded_budgets: list[int | None] = []

        class _ThinkingAwareAdapter(FakeProviderAdapter):
            supports_thinking_budget = True

            async def generate(self, **kwargs: Any) -> ProviderResponse:
                recorded_budgets.append(kwargs.pop("thinking_budget", None))
                return await super().generate(**kwargs)

        adapter = _ThinkingAwareAdapter(
            responses=[
                ProviderResponse(text='{"summary": "a", "score": 1}'),
                ProviderResponse(text='{"summary": "b", "score": 2}'),
            ]
        )
        router = LLMRouter(
            LLMRouterConfig(
                gemini_discourse_thinking_budget=0,
                gemini_batch_thinking_budget=256,
                retry_base_delay_seconds=0.0,
            ),
            gemini_adapter=adapter,
        )
        r1 = await router.generate_structured(
            "batched call",
            response_model=StrictSampleOutput,
            role="cache_story",
            thinking_budget_override=router.config.gemini_batch_thinking_budget,
        )
        r2 = await router.generate_structured(
            "normal call",
            response_model=StrictSampleOutput,
            role="cache_story",
        )
        assert r1.ok and r2.ok
        assert recorded_budgets == [256, 0]

    asyncio.run(_run())


def test_prefix_ordering_for_automatic_caching_gemini_and_openai() -> None:
    async def _run() -> None:
        # 1. Gemini verbatim_prefix: static system_instruction + verbatim_xml FIRST
        gem_calls: list[dict[str, Any]] = []

        class _FakeGemModels:
            async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
                gem_calls.append({"contents": contents, "config": config})
                return SimpleNamespace(
                    text="ok",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=100,
                        cached_content_token_count=80,
                        candidates_token_count=5,
                    ),
                    prompt_feedback=None,
                    candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
                )

        gem_adapter = GeminiProviderAdapter(
            api_key="k",
            client=SimpleNamespace(aio=SimpleNamespace(models=_FakeGemModels())),
        )
        prefix_handle = StoryCacheHandle(
            cache_key="full:ch_1",
            mode="verbatim_prefix",
            model_name="gemini-4-flash",
            cache_id=None,
            verbatim_xml='<NEWLY_RELEASED_CHAPTER num="1">STATIC_STORY_TEXT</NEWLY_RELEASED_CHAPTER>',
            token_count=500,
            max_chapter_num=1,
            ttl_minutes=20,
            system_instruction="STATIC_PREAMBLE",
        )
        await gem_adapter.generate(
            model="gemini-4-flash",
            prompt="Persona A prompt",
            system_instruction="Platform A instructions",
            temperature=0.8,
            cache_handle=prefix_handle,
            response_model=None,
        )
        await gem_adapter.generate(
            model="gemini-4-flash",
            prompt="Persona B prompt",
            system_instruction="Platform B instructions",
            temperature=0.8,
            cache_handle=prefix_handle,
            response_model=None,
        )
        assert gem_calls[0]["config"].system_instruction == "STATIC_PREAMBLE"
        assert gem_calls[1]["config"].system_instruction == "STATIC_PREAMBLE"
        assert gem_calls[0]["contents"].startswith(prefix_handle.verbatim_xml)
        assert gem_calls[1]["contents"].startswith(prefix_handle.verbatim_xml)
        assert "Platform A instructions" in gem_calls[0]["contents"]
        assert "Platform B instructions" in gem_calls[1]["contents"]

        # 2. OpenAI-compat: static system message FIRST, varying instructions in user message
        oai_calls: list[dict[str, Any]] = []

        class _FakeCompletions:
            async def create(self, **kwargs: Any) -> Any:
                oai_calls.append(kwargs)
                return SimpleNamespace(
                    usage=SimpleNamespace(
                        prompt_tokens=120,
                        completion_tokens=10,
                        prompt_tokens_details=SimpleNamespace(cached_tokens=90),
                    ),
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content='{"summary": "hi", "score": 4}', refusal=None),
                        )
                    ],
                )

        oai_adapter = OpenAICompatProviderAdapter(
            api_key="k",
            base_url="https://api.deepseek.com/v1",
            client=SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions())),
        )
        await oai_adapter.generate(
            model="deepseek-chat",
            prompt="Persona A",
            system_instruction="Platform A",
            temperature=0.8,
            cache_handle=prefix_handle,
            response_model=StrictSampleOutput,
        )
        await oai_adapter.generate(
            model="deepseek-chat",
            prompt="Persona B",
            system_instruction="Platform B",
            temperature=0.8,
            cache_handle=prefix_handle,
            response_model=None,
        )
        assert oai_calls[0]["messages"][0] == oai_calls[1]["messages"][0]
        assert oai_calls[0]["messages"][0]["role"] == "system"
        assert oai_calls[0]["messages"][0]["content"].startswith("STATIC_PREAMBLE")
        assert prefix_handle.verbatim_xml in oai_calls[0]["messages"][0]["content"]
        assert "Platform A" in oai_calls[0]["messages"][1]["content"]
        assert "Platform B" in oai_calls[1]["messages"][1]["content"]

    asyncio.run(_run())


def test_anthropic_adapter_and_openrouter_cache_control() -> None:
    from backend.agents.llm_router import AnthropicProviderAdapter, detect_provider

    assert detect_provider("claude-3-5-sonnet-latest") == ("anthropic", "claude-3-5-sonnet-latest")
    assert detect_provider("anthropic/claude-3-5-sonnet-latest") == (
        "anthropic",
        "claude-3-5-sonnet-latest",
    )
    assert detect_provider(
        "anthropic/claude-3.5-sonnet",
        openai_base_url="https://openrouter.ai/api/v1",
        anthropic_api_key="",
    ) == ("openai_compat", "anthropic/claude-3.5-sonnet")

    async def _run() -> None:
        captured_ant: list[dict[str, Any]] = []

        class _FakeResp:
            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, Any]:
                return {
                    "content": [{"type": "text", "text": '{"summary": "claude", "score": 9}'}],
                    "stop_reason": "end_turn",
                    "usage": {
                        "input_tokens": 20,
                        "cache_read_input_tokens": 300,
                        "cache_creation_input_tokens": 0,
                        "output_tokens": 12,
                    },
                }

        class _FakeHttpClient:
            async def post(self, path: str, *, json: dict[str, Any], headers: dict[str, str]) -> Any:
                captured_ant.append({"path": path, "json": json, "headers": headers})
                return _FakeResp()

        ant_adapter = AnthropicProviderAdapter(api_key="sk-ant-test", client=_FakeHttpClient())
        router = LLMRouter(
            LLMRouterConfig(
                cache_story_model="claude-3-5-sonnet-latest",
                anthropic_api_key="sk-ant-test",
                retry_base_delay_seconds=0.0,
            ),
            anthropic_adapter=ant_adapter,
        )
        prefix_handle = StoryCacheHandle(
            cache_key="full:ch_1",
            mode="verbatim_prefix",
            model_name="claude-3-5-sonnet-latest",
            cache_id=None,
            verbatim_xml='<NEWLY_RELEASED_CHAPTER num="1">STORY_XML</NEWLY_RELEASED_CHAPTER>',
            token_count=300,
            max_chapter_num=1,
            ttl_minutes=20,
            system_instruction="STATIC_PREAMBLE",
        )
        res = await router.generate_structured(
            "React!",
            response_model=StrictSampleOutput,
            role="cache_story",
            system_instruction="Per-call rules",
            cache_handle=prefix_handle,
        )
        assert res.ok is True
        assert res.parsed == StrictSampleOutput(summary="claude", score=9)
        assert res.cached_tokens == 300
        assert res.prompt_tokens == 320
        req = captured_ant[0]
        assert req["headers"]["x-api-key"] == "sk-ant-test"
        assert req["json"]["system"][1]["cache_control"] == {"type": "ephemeral"}
        assert req["json"]["system"][1]["text"] == prefix_handle.verbatim_xml

        # OpenRouter anthropic/* also injects cache_control on system story block
        or_calls: list[dict[str, Any]] = []

        class _FakeORCompletions:
            async def create(self, **kwargs: Any) -> Any:
                or_calls.append(kwargs)
                return SimpleNamespace(
                    usage=SimpleNamespace(prompt_tokens=50, completion_tokens=5, prompt_tokens_details=None),
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(content="nice", refusal=None),
                        )
                    ],
                )

        or_adapter = OpenAICompatProviderAdapter(
            api_key="or-key",
            base_url="https://openrouter.ai/api/v1",
            client=SimpleNamespace(chat=SimpleNamespace(completions=_FakeORCompletions())),
        )
        await or_adapter.generate(
            model="anthropic/claude-3.5-sonnet",
            prompt="Hi",
            system_instruction="Rules",
            temperature=0.7,
            cache_handle=prefix_handle,
            response_model=None,
        )
        sys_content = or_calls[0]["messages"][0]["content"]
        assert isinstance(sys_content, list)
        assert sys_content[1]["cache_control"] == {"type": "ephemeral"}

    asyncio.run(_run())


def test_gemini_thinking_level_and_openai_json_mode_fallback() -> None:
    async def _run() -> None:
        # 1. Gemini thinking_level
        gem_cfgs: list[Any] = []

        class _FakeGemModels:
            async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
                gem_cfgs.append(config)
                return SimpleNamespace(
                    text="ok",
                    usage_metadata=SimpleNamespace(
                        prompt_token_count=10,
                        cached_content_token_count=0,
                        candidates_token_count=3,
                    ),
                    prompt_feedback=None,
                    candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
                )

        gem_adapter = GeminiProviderAdapter(
            api_key="k",
            client=SimpleNamespace(aio=SimpleNamespace(models=_FakeGemModels())),
        )
        router_g = LLMRouter(
            LLMRouterConfig(
                cache_story_model="gemini-4-flash",
                gemini_thinking_level="low",
                retry_base_delay_seconds=0.0,
            ),
            gemini_adapter=gem_adapter,
        )
        rg = await router_g.generate_text("hi", role="cache_story")
        assert rg.ok is True
        assert gem_cfgs[0].thinking_config is not None
        assert str(gem_cfgs[0].thinking_config.thinking_level).upper().endswith("LOW")

        # 2. OpenAI-compat response_format={"type": "json_object"} fallback & capability caching
        oai_kwargs: list[dict[str, Any]] = []

        class _NoJsonModeCompletions:
            async def create(self, **kwargs: Any) -> Any:
                oai_kwargs.append(dict(kwargs))
                if "response_format" in kwargs:
                    raise RuntimeError("400 Bad Request: response_format json_object is unsupported")
                return SimpleNamespace(
                    usage=SimpleNamespace(prompt_tokens=20, completion_tokens=8, prompt_tokens_details=None),
                    choices=[
                        SimpleNamespace(
                            finish_reason="stop",
                            message=SimpleNamespace(
                                content='Here is the JSON:\n```json\n{"summary": "fallback", "score": 6}\n```',
                                refusal=None,
                            ),
                        )
                    ],
                )

        oai_adapter = OpenAICompatProviderAdapter(
            api_key="k",
            base_url="http://localhost:11434/v1",
            client=SimpleNamespace(chat=SimpleNamespace(completions=_NoJsonModeCompletions())),
        )
        router_o = LLMRouter(
            LLMRouterConfig(
                structured_json_model="local-llama",
                openai_base_url="http://localhost:11434/v1",
                retry_base_delay_seconds=0.0,
            ),
            openai_adapter=oai_adapter,
        )
        r1 = await router_o.generate_structured("go 1", response_model=StrictSampleOutput)
        r2 = await router_o.generate_structured("go 2", response_model=StrictSampleOutput)
        assert r1.ok and r1.parsed == StrictSampleOutput(summary="fallback", score=6)
        assert r2.ok and r2.parsed == StrictSampleOutput(summary="fallback", score=6)
        # First call tried response_format then retried without; second call skipped response_format
        assert "response_format" in oai_kwargs[0]
        assert "response_format" not in oai_kwargs[1]
        assert "response_format" not in oai_kwargs[2]

    asyncio.run(_run())
