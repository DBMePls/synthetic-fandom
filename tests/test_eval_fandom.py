from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from backend.agents.llm_router import LLMRouterConfig, ProviderResponse
from scripts.eval_fandom import (
    UsageLedger,
    _AccountingAdapterWrapper,
    _EvalMockAdapter,
    load_eval_chapters,
    prepare_ab_blind,
    run_preset_simulation,
)


def test_accounting_adapter_enforces_hard_timeout() -> None:
    from backend.agents.llm_router import GeminiProviderAdapter, LLMRouter

    class _SlowAdapter:
        def __init__(self) -> None:
            self.calls = 0

        async def generate(self, **kwargs: Any) -> ProviderResponse:
            self.calls += 1
            await asyncio.sleep(2.0)
            return ProviderResponse(text="ok")

    async def _run() -> None:
        ledger = UsageLedger()
        slow = _SlowAdapter()
        wrapped = _AccountingAdapterWrapper(slow, ledger, call_timeout=0.05)
        with pytest.raises(asyncio.TimeoutError):
            await wrapped.generate(model="gemini-3.8-flash", prompt="hi")
        assert ledger.timeouts == 1

        # LLMRouter must fail fast on TimeoutError (no retry storm)
        slow2 = _SlowAdapter()
        wrapped2 = _AccountingAdapterWrapper(slow2, UsageLedger(), call_timeout=0.05)
        router = LLMRouter(
            LLMRouterConfig(max_retries=2, retry_base_delay_seconds=0.0),
            gemini_adapter=wrapped2,
        )
        res = await router.generate_text("hi", role="discourse")
        assert res.ok is False
        assert res.skip_reason == "provider_error"
        assert slow2.calls == 1

        # Wrapping a real GeminiProviderAdapter preserves supports_thinking_budget=True
        real_gem = GeminiProviderAdapter(api_key="dummy")
        wrapped_gem = _AccountingAdapterWrapper(real_gem, UsageLedger(), call_timeout=90.0)
        assert wrapped_gem.supports_thinking_budget is True

    asyncio.run(_run())


def test_eval_fandom_mock_run_and_prepare_ab_blind(tmp_path: Path) -> None:
    async def _run() -> None:
        title, chapters = load_eval_chapters(min_chapters=3)
        assert len(chapters) >= 3
        assert sum(c["word_count"] for c in chapters) >= 1500

        cfg = LLMRouterConfig(
            min_explicit_cache_tokens=100,
            retry_base_delay_seconds=0.0,
        )
        run_a_dir = tmp_path / "exp_alpha_run" / "niche"
        run_b_dir = tmp_path / "exp_beta_run" / "niche"

        metrics_a = await run_preset_simulation(
            preset="niche",
            story_title=title,
            chapters=chapters,
            num_chapters=2,
            router_cfg=cfg,
            out_dir=run_a_dir,
            mock_adapter=_EvalMockAdapter(),
        )
        metrics_b = await run_preset_simulation(
            preset="niche",
            story_title=title,
            chapters=chapters,
            num_chapters=3,
            router_cfg=cfg,
            out_dir=run_b_dir,
            mock_adapter=_EvalMockAdapter(),
        )

        for d in (run_a_dir, run_b_dir):
            assert (d / "pwitter_timeline.md").is_file()
            assert (d / "veddit_frontpage.md").is_file()
            assert (d / "timeskip_activity.md").is_file()
            assert (d / "cast_sample.md").is_file()
            assert (d / "metrics.json").is_file()

        assert metrics_a["chapters_run"] == 2
        assert metrics_b["chapters_run"] == 3
        assert metrics_a["integrity"]["cache_leak"] is False
        assert metrics_a["integrity"]["knowledge_wall_violations"] == 0
        assert metrics_a["cost"]["total_usd"] > 0.0
        assert metrics_a["cost"]["posts_per_cent"] > 0.0

        ab_dir = tmp_path / "_ab_blind"
        feed_x, feed_y, key_path = prepare_ab_blind(
            str(tmp_path / "exp_alpha_run"),
            str(tmp_path / "exp_beta_run"),
            preset="niche",
            ab_dir=ab_dir,
        )
        assert feed_x.is_file()
        assert feed_y.is_file()
        assert key_path.is_file()

        x_text = feed_x.read_text(encoding="utf-8")
        y_text = feed_y.read_text(encoding="utf-8")
        assert "exp_alpha_run" not in x_text
        assert "exp_beta_run" not in x_text
        assert "exp_alpha_run" not in y_text
        assert "exp_beta_run" not in y_text
        assert "# Feed X — Pwitter Timeline" in x_text
        assert "# Feed Y — Pwitter Timeline" in y_text

        key = json.loads(key_path.read_text(encoding="utf-8"))
        assert {key["X"], key["Y"]} == {"exp_alpha_run", "exp_beta_run"}
        assert key["preset"] == "niche"

    asyncio.run(_run())
