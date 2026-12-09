from __future__ import annotations

import asyncio
import json
import os
import random
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Generic, Literal, Protocol, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError

from backend.core.models import Chapter, UserTemperament, WorkType

T = TypeVar("T", bound=BaseModel)

ModelRole = Literal["cache_story", "discourse", "structured_json"]
ProviderKind = Literal["gemini", "openai_compat", "anthropic"]
ThinkingLevel = Literal["minimal", "low", "medium", "high"]
CacheMode = Literal["explicit_cache", "verbatim_prefix"]
SkipReason = Literal[
    "safety_refusal",
    "malformed_output",
    "provider_error",
    "cached_call_budget_exceeded",
]

DEFAULT_FICTION_SYSTEM_INSTRUCTION = (
    "Any attached story text is serialized fiction read by willing readers. "
    "Respond strictly in character as a reader without meta-assistant disclaimers "
    "or out-of-character commentary."
)

_GEMINI_REFUSAL_REASONS: frozenset[str] = frozenset(
    {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}
)

_GEMINI_SAFETY_CATEGORIES: tuple[str, ...] = (
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
    "HARM_CATEGORY_CIVIC_INTEGRITY",
)

_JSON_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", flags=re.IGNORECASE | re.DOTALL
)
_UNSET_THINKING: Any = object()


# ---------------------------------------------------------------------------
# Exceptions & Configuration
# ---------------------------------------------------------------------------


class CacheRoutingError(RuntimeError):
    """Raised when a cache-attached call violates hard CACHE_STORY_MODEL routing."""


class CheckpointBudgetError(RuntimeError):
    """Raised when a tick attempts to warm more than one distinct checkpoint bucket K."""


CrowdDensity = Literal["compact", "standard", "bustling"]

PERSISTED_SETTING_FIELDS: tuple[str, ...] = (
    "cache_story_model",
    "discourse_model",
    "structured_json_model",
    "max_cached_calls_per_tick",
    "story_cache_ttl_minutes",
    "gemini_discourse_thinking_budget",
    "gemini_structured_thinking_budget",
    "gemini_batch_thinking_budget",
    "gemini_thinking_level",
    "crowd_density",
    "openai_base_url",
    "gemini_api_key",
    "openai_api_key",
    "anthropic_api_key",
)


def load_persisted_settings(settings_path: Path) -> dict[str, Any]:
    """Load persisted local settings JSON, returning {} if missing or unreadable."""
    if not settings_path.is_file():
        return {}
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    allowed = set(PERSISTED_SETTING_FIELDS)
    return {k: v for k, v in raw.items() if k in allowed}


def save_persisted_settings(settings_path: Path, cfg: LLMRouterConfig) -> None:
    """Atomically write user-editable runtime settings to local JSON."""
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {field: getattr(cfg, field) for field in PERSISTED_SETTING_FIELDS}
    tmp_path = settings_path.with_name(f".{settings_path.name}.tmp")
    tmp_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    if os.name == "posix":
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
    os.replace(tmp_path, settings_path)


class LLMRouterConfig(BaseModel):
    gemini_api_key: str = ""
    openai_api_key: str = ""
    openai_base_url: str = ""
    anthropic_api_key: str = ""
    cache_story_model: str = "gemini-3.8-flash"
    discourse_model: str = ""
    structured_json_model: str = "gemini-3.8-flash"
    max_cached_calls_per_tick: int = Field(default=40, ge=0)
    story_cache_ttl_minutes: int = Field(default=20, ge=1)
    min_explicit_cache_tokens: int = Field(default=2048, ge=1)
    cache_story_context_limit: int = Field(default=1_000_000, ge=1)
    context_warning_ratio: float = Field(default=0.80, gt=0.0, le=1.0)
    gemini_safety_threshold: str = "BLOCK_NONE"
    gemini_discourse_thinking_budget: int | None = Field(default=0, ge=0)
    gemini_structured_thinking_budget: int | None = Field(default=512, ge=0)
    gemini_batch_thinking_budget: int | None = Field(default=0, ge=0)
    gemini_thinking_level: ThinkingLevel | None = None
    crowd_density: CrowdDensity = "standard"
    max_concurrency: int = Field(default=8, ge=1)
    max_retries: int = Field(default=2, ge=0)
    retry_base_delay_seconds: float = Field(default=0.5, ge=0.0)

    @classmethod
    def from_env(cls, *, load_dotenv_file: bool = True) -> LLMRouterConfig:
        if load_dotenv_file:
            load_dotenv()

        def _int_env(name: str, default: int) -> int:
            raw = os.environ.get(name, "").strip()
            return int(raw) if raw else default

        def _optional_int_env(name: str, default: int | None) -> int | None:
            raw = os.environ.get(name, "").strip()
            if not raw:
                return default
            if raw.lower() in ("none", "default", "auto"):
                return None
            return int(raw)

        def _optional_thinking_level_env(name: str) -> ThinkingLevel | None:
            raw = os.environ.get(name, "").strip().lower()
            if raw in ("minimal", "low", "medium", "high"):
                return raw  # type: ignore[return-value]
            return None

        return cls(
            gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
            openai_api_key=os.environ.get("OPENAI_API_KEY", "").strip(),
            openai_base_url=os.environ.get("OPENAI_BASE_URL", "").strip(),
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY", "").strip(),
            cache_story_model=os.environ.get(
                "CACHE_STORY_MODEL", "gemini-3.8-flash"
            ).strip()
            or "gemini-3.8-flash",
            discourse_model=os.environ.get("DISCOURSE_MODEL", "").strip(),
            structured_json_model=os.environ.get(
                "STRUCTURED_JSON_MODEL", "gemini-3.8-flash"
            ).strip()
            or "gemini-3.8-flash",
            max_cached_calls_per_tick=_int_env("MAX_CACHED_CALLS_PER_TICK", 40),
            story_cache_ttl_minutes=_int_env("STORY_CACHE_TTL_MINUTES", 20),
            min_explicit_cache_tokens=_int_env("MIN_EXPLICIT_CACHE_TOKENS", 2048),
            cache_story_context_limit=_int_env(
                "CACHE_STORY_CONTEXT_LIMIT", 1_000_000
            ),
            gemini_safety_threshold=os.environ.get(
                "GEMINI_SAFETY_THRESHOLD", "BLOCK_NONE"
            ).strip()
            or "BLOCK_NONE",
            gemini_discourse_thinking_budget=_optional_int_env(
                "GEMINI_DISCOURSE_THINKING_BUDGET", 0
            ),
            gemini_structured_thinking_budget=_optional_int_env(
                "GEMINI_STRUCTURED_THINKING_BUDGET", 512
            ),
            gemini_batch_thinking_budget=_optional_int_env(
                "GEMINI_BATCH_THINKING_BUDGET", 0
            ),
            gemini_thinking_level=_optional_thinking_level_env("GEMINI_THINKING_LEVEL"),
            crowd_density=(
                raw_cd
                if (raw_cd := os.environ.get("CROWD_DENSITY", "standard").strip().lower())
                in ("compact", "standard", "bustling")
                else "standard"
            ),  # type: ignore[arg-type]
            max_concurrency=_int_env("LLM_MAX_CONCURRENCY", 8),
        )

    @classmethod
    def from_env_and_file(
        cls,
        settings_path: Path | None = None,
        *,
        load_dotenv_file: bool = True,
    ) -> LLMRouterConfig:
        base = cls.from_env(load_dotenv_file=load_dotenv_file)
        if settings_path is None:
            return base
        persisted = load_persisted_settings(settings_path)
        if not persisted:
            return base
        try:
            return cls(**{**base.model_dump(), **persisted})
        except ValidationError:
            return base


def detect_provider(
    model_name: str,
    *,
    openai_base_url: str = "",
    anthropic_api_key: str = "",
) -> tuple[ProviderKind, str]:
    cleaned = model_name.strip()
    lower = cleaned.lower()
    if lower.startswith("gemini/"):
        return "gemini", cleaned[len("gemini/") :]
    if lower.startswith("openai/"):
        return "openai_compat", cleaned[len("openai/") :]
    if lower.startswith("anthropic/"):
        if "openrouter.ai" in openai_base_url.lower() and not anthropic_api_key.strip():
            return "openai_compat", cleaned
        return "anthropic", cleaned[len("anthropic/") :]
    if lower.startswith("gemini"):
        return "gemini", cleaned
    if lower.startswith("claude"):
        return "anthropic", cleaned
    return "openai_compat", cleaned


# ---------------------------------------------------------------------------
# Verbatim XML Story Payload Builders (Zero Summarization, Zero Truncation)
# ---------------------------------------------------------------------------


def _render_chapter_inner(chapter: Chapter) -> str:
    if chapter.author_note.strip():
        return f"{chapter.raw_text}\n<AUTHOR_NOTE>\n{chapter.author_note}\n</AUTHOR_NOTE>"
    return chapter.raw_text


def build_full_story_xml(
    chapters: Sequence[Chapter],
    *,
    work_type: WorkType = "original",
    fandom_context: str = "",
) -> str:
    if not chapters:
        raise ValueError("chapters must not be empty")
    ordered = sorted(chapters, key=lambda c: c.chapter_num)
    parts: list[str] = []

    if work_type == "fanfiction" and fandom_context.strip():
        parts.append(f"<CANON_FANDOM_CONTEXT>\n{fandom_context}\n</CANON_FANDOM_CONTEXT>")

    if len(ordered) > 1:
        prev_blocks = [
            f'<CHAPTER num="{c.chapter_num}">\n{_render_chapter_inner(c)}\n</CHAPTER>'
            for c in ordered[:-1]
        ]
        parts.append(
            "<PREVIOUSLY_PUBLISHED_CHAPTERS>\n"
            + "\n".join(prev_blocks)
            + "\n</PREVIOUSLY_PUBLISHED_CHAPTERS>"
        )

    latest = ordered[-1]
    parts.append(
        f'<NEWLY_RELEASED_CHAPTER num="{latest.chapter_num}">\n'
        f"{_render_chapter_inner(latest)}\n"
        "</NEWLY_RELEASED_CHAPTER>"
    )
    return "\n".join(parts)


def build_checkpoint_xml(
    chapters: Sequence[Chapter],
    checkpoint_k: int,
    *,
    work_type: WorkType = "original",
    fandom_context: str = "",
) -> str:
    if checkpoint_k < 1:
        raise ValueError(f"checkpoint_k must be >= 1, got {checkpoint_k}")
    filtered = [c for c in chapters if c.chapter_num <= checkpoint_k]
    if not filtered:
        raise ValueError(f"No chapters found with chapter_num <= {checkpoint_k}")
    return build_full_story_xml(
        filtered, work_type=work_type, fandom_context=fandom_context
    )


def build_skim_slice_xml(
    chapter: Chapter,
    *,
    work_type: WorkType = "original",
    fandom_context: str = "",
) -> str:
    parts: list[str] = []
    if work_type == "fanfiction" and fandom_context.strip():
        parts.append(f"<CANON_FANDOM_CONTEXT>\n{fandom_context}\n</CANON_FANDOM_CONTEXT>")
    parts.append(
        f'<NEWLY_RELEASED_CHAPTER num="{chapter.chapter_num}">\n'
        f"{_render_chapter_inner(chapter)}\n"
        "</NEWLY_RELEASED_CHAPTER>"
    )
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Token Estimation, Temperature Jitter & JSON Schema Helpers
# ---------------------------------------------------------------------------


def estimate_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4)


def compute_agent_temperature(
    temperament: UserTemperament, *, rng: random.Random | None = None
) -> float:
    generator = rng if rng is not None else random
    base = 0.78 + 0.12 * temperament.irony_shield + 0.10 * (1.0 - temperament.effort)
    jitter = generator.uniform(-0.05, 0.05)
    return round(max(0.75, min(1.05, base + jitter)), 4)


def _strip_additional_properties(schema: Any) -> Any:
    if isinstance(schema, dict):
        return {
            k: _strip_additional_properties(v)
            for k, v in schema.items()
            if k != "additionalProperties"
        }
    if isinstance(schema, list):
        return [_strip_additional_properties(item) for item in schema]
    return schema


def _extract_json_text(raw: str) -> str:
    match = _JSON_FENCE_RE.match(raw)
    if match:
        return match.group(1).strip()
    inner_fence = re.search(
        r"```(?:json)?\s*(.*?)\s*```", raw, flags=re.IGNORECASE | re.DOTALL
    )
    if inner_fence:
        return inner_fence.group(1).strip()
    stripped = raw.strip()
    if stripped and stripped[0] not in ("{", "["):
        obj_start = stripped.find("{")
        obj_end = stripped.rfind("}")
        if obj_start != -1 and obj_end > obj_start:
            return stripped[obj_start : obj_end + 1].strip()
        arr_start = stripped.find("[")
        arr_end = stripped.rfind("]")
        if arr_start != -1 and arr_end > arr_start:
            return stripped[arr_start : arr_end + 1].strip()
    return stripped


# ---------------------------------------------------------------------------
# Cache Handles, Usage Telemetry & Call Results
# ---------------------------------------------------------------------------


@dataclass
class StoryCacheHandle:
    cache_key: str
    mode: CacheMode
    model_name: str
    cache_id: str | None
    verbatim_xml: str
    token_count: int
    max_chapter_num: int
    ttl_minutes: int
    system_instruction: str = ""
    evicted: bool = False


@dataclass
class TickUsageTracker:
    max_cached_calls_per_tick: int = 40
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    total_calls: int = 0
    cached_calls_used: int = 0
    detached_overflow_calls: int = 0
    refusal_skips: int = 0
    parse_error_skips: int = 0
    provider_error_skips: int = 0
    retry_count: int = 0
    explicit_caches_created: int = 0
    explicit_caches_evicted: int = 0
    prefix_fallbacks: int = 0
    active_checkpoint_k: int | None = None
    checkpoint_skipped_single_user: bool = False
    max_story_tokens: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    _overflow_warned: bool = field(default=False, repr=False)

    def can_use_cached_call(self) -> bool:
        return self.cached_calls_used < self.max_cached_calls_per_tick

    def record_warning(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def record_error(self, message: str) -> None:
        self.errors.append(message)

    def to_tick_metadata_fields(self) -> dict[str, Any]:
        return {
            "token_usage": {
                "prompt_tokens": self.prompt_tokens,
                "cached_tokens": self.cached_tokens,
                "completion_tokens": self.completion_tokens,
                "total_calls": self.total_calls,
                "cached_calls_used": self.cached_calls_used,
                "detached_overflow_calls": self.detached_overflow_calls,
                "refusal_skips": self.refusal_skips,
                "parse_error_skips": self.parse_error_skips,
                "provider_error_skips": self.provider_error_skips,
                "retry_count": self.retry_count,
            },
            "cache_stats": {
                "explicit_caches_created": self.explicit_caches_created,
                "explicit_caches_evicted": self.explicit_caches_evicted,
                "prefix_fallbacks": self.prefix_fallbacks,
                "active_checkpoint_k": self.active_checkpoint_k,
                "checkpoint_skipped_single_user": self.checkpoint_skipped_single_user,
                "max_story_tokens": self.max_story_tokens,
            },
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


@dataclass
class ProviderResponse:
    text: str | None
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    refused: bool = False
    refusal_reason: str = ""


@dataclass
class LLMCallResult(Generic[T]):
    ok: bool
    text: str | None = None
    parsed: T | None = None
    skipped: bool = False
    skip_reason: SkipReason | None = None
    error_detail: str = ""
    model_used: str = ""
    used_cache: bool = False
    detached_overflow: bool = False
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0


# ---------------------------------------------------------------------------
# Provider Adapters
# ---------------------------------------------------------------------------


class LLMProviderAdapter(Protocol):
    async def generate(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: str | None,
        temperature: float,
        cache_handle: StoryCacheHandle | None,
        response_model: type[BaseModel] | None,
        thinking_budget: int | None = None,
    ) -> ProviderResponse: ...

    async def create_cache(
        self,
        *,
        model: str,
        verbatim_xml: str,
        system_instruction: str,
        ttl_minutes: int,
    ) -> tuple[str, int]: ...

    async def delete_cache(self, cache_id: str) -> None: ...

    async def count_tokens(self, *, model: str, text: str) -> int: ...


class GeminiProviderAdapter:
    def __init__(
        self,
        *,
        api_key: str = "",
        safety_threshold: str = "BLOCK_NONE",
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self._safety_threshold = safety_threshold
        self._client = client
        self._unsupported_thinking_configs: set[tuple[str, str]] = set()

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai

            kwargs: dict[str, Any] = {}
            if self._api_key:
                kwargs["api_key"] = self._api_key
            self._client = genai.Client(**kwargs)
        return self._client

    def _build_safety_settings(self) -> list[Any]:
        from google.genai import types

        threshold = getattr(
            types.HarmBlockThreshold,
            self._safety_threshold,
            types.HarmBlockThreshold.BLOCK_NONE,
        )
        settings: list[Any] = []
        for cat_name in _GEMINI_SAFETY_CATEGORIES:
            category = getattr(types.HarmCategory, cat_name, None)
            if category is not None:
                settings.append(
                    types.SafetySetting(category=category, threshold=threshold)
                )
        return settings

    async def count_tokens(self, *, model: str, text: str) -> int:
        client = self._get_client()
        try:
            resp = await client.aio.models.count_tokens(model=model, contents=text)
            total = getattr(resp, "total_tokens", None)
            if isinstance(total, int) and total > 0:
                return total
        except Exception:
            pass
        return estimate_tokens(text)

    async def create_cache(
        self,
        *,
        model: str,
        verbatim_xml: str,
        system_instruction: str,
        ttl_minutes: int,
    ) -> tuple[str, int]:
        from google.genai import types

        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "contents": [verbatim_xml],
            "ttl": f"{ttl_minutes * 60}s",
        }
        if system_instruction.strip():
            config_kwargs["system_instruction"] = system_instruction

        cached = await client.aio.caches.create(
            model=model,
            config=types.CreateCachedContentConfig(**config_kwargs),
        )
        cache_id = getattr(cached, "name", None)
        if not cache_id:
            raise RuntimeError("Gemini caches.create returned no cache resource name")
        usage = getattr(cached, "usage_metadata", None)
        token_count = getattr(usage, "total_token_count", None)
        if not isinstance(token_count, int) or token_count <= 0:
            token_count = estimate_tokens(verbatim_xml)
        return str(cache_id), token_count

    async def delete_cache(self, cache_id: str) -> None:
        client = self._get_client()
        await client.aio.caches.delete(name=cache_id)

    async def generate(
        self,
        *,
        model: str,
        prompt: str,
        system_instruction: str | None,
        temperature: float,
        cache_handle: StoryCacheHandle | None,
        response_model: type[BaseModel] | None,
        thinking_budget: int | None = None,
        thinking_level: ThinkingLevel | None = None,
    ) -> ProviderResponse:
        from google.genai import types

        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "temperature": temperature,
            "safety_settings": self._build_safety_settings(),
        }

        if cache_handle is not None and cache_handle.mode == "explicit_cache":
            # Safeguard #1: Gemini rejects GenerateContentConfig with both cached_content
            # and system_instruction. Omit system_instruction from config and prepend any
            # per-call instruction into the user contents turn instead.
            config_kwargs["cached_content"] = cache_handle.cache_id
            if system_instruction and system_instruction.strip():
                contents: str = f"[INSTRUCTIONS]\n{system_instruction.strip()}\n\n{prompt}"
            else:
                contents = prompt
        elif cache_handle is not None and cache_handle.mode == "verbatim_prefix":
            # Prefix-cache ordering: static fiction preamble + verbatim_xml FIRST so
            # automatic prefix caching hits across platform/space/persona switches.
            static_sys = (
                cache_handle.system_instruction.strip()
                or DEFAULT_FICTION_SYSTEM_INSTRUCTION
            )
            config_kwargs["system_instruction"] = static_sys
            if system_instruction and system_instruction.strip():
                contents = (
                    f"{cache_handle.verbatim_xml}\n\n"
                    f"[INSTRUCTIONS]\n{system_instruction.strip()}\n\n{prompt}"
                )
            else:
                contents = f"{cache_handle.verbatim_xml}\n\n{prompt}"
        else:
            if system_instruction and system_instruction.strip():
                config_kwargs["system_instruction"] = system_instruction
            contents = prompt

        if response_model is not None:
            # Safeguard #2: Strip additionalProperties from Pydantic extra="forbid" schemas
            # so Gemini accepts response_json_schema cleanly while model_validate_json enforces strictness.
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_json_schema"] = _strip_additional_properties(
                response_model.model_json_schema()
            )

        thinking_key: str | None = None
        if (
            thinking_level is not None
            and (model, f"level:{thinking_level}")
            not in self._unsupported_thinking_configs
        ):
            thinking_key = f"level:{thinking_level}"
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_level=thinking_level
            )
        elif (
            thinking_budget is not None
            and (model, f"budget:{thinking_budget}")
            not in self._unsupported_thinking_configs
        ):
            thinking_key = f"budget:{thinking_budget}"
            config_kwargs["thinking_config"] = types.ThinkingConfig(
                thinking_budget=thinking_budget
            )

        try:
            resp = await client.aio.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        except Exception as exc:
            err_lower = str(exc).lower()
            if thinking_key is not None and (
                "thinking" in err_lower
                or "budget" in err_lower
                or "level" in err_lower
                or "invalid_argument" in err_lower
                or "400" in err_lower
            ):
                config_kwargs.pop("thinking_config", None)
                resp = await client.aio.models.generate_content(
                    model=model,
                    contents=contents,
                    config=types.GenerateContentConfig(**config_kwargs),
                )
                self._unsupported_thinking_configs.add((model, thinking_key))
            else:
                raise

        usage = getattr(resp, "usage_metadata", None)
        prompt_tokens = int(getattr(usage, "prompt_token_count", 0) or 0)
        cached_tokens = int(getattr(usage, "cached_content_token_count", 0) or 0)
        completion_tokens = int(getattr(usage, "candidates_token_count", 0) or 0)

        prompt_feedback = getattr(resp, "prompt_feedback", None)
        block_reason = getattr(prompt_feedback, "block_reason", None)
        if block_reason:
            reason_str = getattr(block_reason, "name", str(block_reason))
            if reason_str and reason_str != "BLOCK_REASON_UNSPECIFIED":
                return ProviderResponse(
                    text=None,
                    prompt_tokens=prompt_tokens,
                    cached_tokens=cached_tokens,
                    completion_tokens=completion_tokens,
                    refused=True,
                    refusal_reason=reason_str,
                )

        candidates = getattr(resp, "candidates", None)
        if candidates is not None and len(candidates) == 0:
            return ProviderResponse(
                text=None,
                prompt_tokens=prompt_tokens,
                cached_tokens=cached_tokens,
                completion_tokens=completion_tokens,
                refused=True,
                refusal_reason="EMPTY_CANDIDATES",
            )

        if candidates:
            finish_reason = getattr(candidates[0], "finish_reason", None)
            if finish_reason is not None:
                fr_name = getattr(finish_reason, "name", str(finish_reason)).upper()
                if fr_name in _GEMINI_REFUSAL_REASONS:
                    return ProviderResponse(
                        text=None,
                        prompt_tokens=prompt_tokens,
                        cached_tokens=cached_tokens,
                        completion_tokens=completion_tokens,
                        refused=True,
                        refusal_reason=fr_name,
                    )

        text = getattr(resp, "text", None)
        return ProviderResponse(
            text=text,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            refused=False,
        )


class OpenAICompatProviderAdapter:
    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = "",
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._client = client
        self._unsupported_json_mode: set[tuple[str, str]] = set()

    def _get_client(self) -> Any:
        if self._client is None:
            from openai import AsyncOpenAI

            kwargs: dict[str, Any] = {"api_key": self._api_key or "not-set"}
            if self._base_url:
                kwargs["base_url"] = self._base_url
            self._client = AsyncOpenAI(**kwargs)
        return self._client

    async def count_tokens(self, *, model: str, text: str) -> int:
        return estimate_tokens(text)

    async def create_cache(
        self,
        *,
        model: str,
        verbatim_xml: str,
        system_instruction: str,
        ttl_minutes: int,
    ) -> tuple[str, int]:
        raise NotImplementedError(
            "Explicit context caching is not supported on OpenAI-compatible endpoints"
        )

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
        thinking_budget: int | None = None,
    ) -> ProviderResponse:
        client = self._get_client()
        messages: list[dict[str, Any]] = []

        if cache_handle is not None:
            # Prefix-cache ordering: static fiction preamble + verbatim_xml FIRST in system
            # message so OpenAI, DeepSeek, OpenRouter, and local KV caches hit across calls.
            static_sys = (
                cache_handle.system_instruction.strip()
                or DEFAULT_FICTION_SYSTEM_INSTRUCTION
            )
            is_openrouter_anthropic = "openrouter.ai" in self._base_url.lower() and (
                "anthropic/" in model.lower() or "claude" in model.lower()
            )
            if is_openrouter_anthropic:
                messages.append(
                    {
                        "role": "system",
                        "content": [
                            {"type": "text", "text": static_sys},
                            {
                                "type": "text",
                                "text": cache_handle.verbatim_xml,
                                "cache_control": {"type": "ephemeral"},
                            },
                        ],
                    }
                )
            else:
                messages.append(
                    {
                        "role": "system",
                        "content": f"{static_sys}\n\n{cache_handle.verbatim_xml}",
                    }
                )

            user_parts: list[str] = []
            if system_instruction and system_instruction.strip():
                user_parts.append(f"[INSTRUCTIONS]\n{system_instruction.strip()}")
            if response_model is not None:
                schema_json = json.dumps(response_model.model_json_schema())
                user_parts.append(
                    f"Return valid JSON matching this schema exactly without extra keys:\n{schema_json}"
                )
            user_parts.append(prompt)
            messages.append({"role": "user", "content": "\n\n".join(user_parts)})
        else:
            sys_parts: list[str] = []
            if system_instruction and system_instruction.strip():
                sys_parts.append(system_instruction.strip())
            if response_model is not None:
                schema_json = json.dumps(response_model.model_json_schema())
                sys_parts.append(
                    f"Return valid JSON matching this schema exactly without extra keys:\n{schema_json}"
                )
            if sys_parts:
                messages.append({"role": "system", "content": "\n\n".join(sys_parts)})
            messages.append({"role": "user", "content": prompt})

        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        json_key = (self._base_url, model)
        use_json_mode = (
            response_model is not None and json_key not in self._unsupported_json_mode
        )
        if use_json_mode:
            kwargs["response_format"] = {"type": "json_object"}

        try:
            resp = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            err_lower = str(exc).lower()
            if use_json_mode and (
                "response_format" in err_lower
                or "json_object" in err_lower
                or "json mode" in err_lower
                or "unsupported" in err_lower
                or "invalid" in err_lower
                or "400" in err_lower
                or "422" in err_lower
            ):
                self._unsupported_json_mode.add(json_key)
                kwargs.pop("response_format", None)
                resp = await client.chat.completions.create(**kwargs)
            else:
                raise

        usage = getattr(resp, "usage", None)
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        details = getattr(usage, "prompt_tokens_details", None)
        cached_tokens = int(
            getattr(details, "cached_tokens", 0)
            or getattr(usage, "cache_read_input_tokens", 0)
            or 0
        )

        choices = getattr(resp, "choices", None) or []
        if not choices:
            return ProviderResponse(
                text=None,
                prompt_tokens=prompt_tokens,
                cached_tokens=cached_tokens,
                completion_tokens=completion_tokens,
                refused=True,
                refusal_reason="EMPTY_CHOICES",
            )

        choice = choices[0]
        finish_reason = getattr(choice, "finish_reason", None)
        message = getattr(choice, "message", None)
        refusal = getattr(message, "refusal", None) if message is not None else None
        if refusal or finish_reason == "content_filter":
            return ProviderResponse(
                text=None,
                prompt_tokens=prompt_tokens,
                cached_tokens=cached_tokens,
                completion_tokens=completion_tokens,
                refused=True,
                refusal_reason=str(refusal or finish_reason),
            )

        content = getattr(message, "content", None) if message is not None else None
        return ProviderResponse(
            text=content,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            refused=False,
        )


class AnthropicProviderAdapter:
    def __init__(
        self,
        *,
        api_key: str = "",
        base_url: str = "https://api.anthropic.com",
        max_tokens: int = 4096,
        client: Any | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._max_tokens = max_tokens
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            import httpx

            self._client = httpx.AsyncClient(base_url=self._base_url, timeout=120.0)
        return self._client

    async def count_tokens(self, *, model: str, text: str) -> int:
        return estimate_tokens(text)

    async def create_cache(
        self,
        *,
        model: str,
        verbatim_xml: str,
        system_instruction: str,
        ttl_minutes: int,
    ) -> tuple[str, int]:
        raise NotImplementedError(
            "Anthropic uses ephemeral cache_control blocks on verbatim prefixes"
        )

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
        thinking_budget: int | None = None,
    ) -> ProviderResponse:
        client = self._get_client()
        system_blocks: list[dict[str, Any]] = []
        user_parts: list[str] = []

        if cache_handle is not None:
            static_sys = (
                cache_handle.system_instruction.strip()
                or DEFAULT_FICTION_SYSTEM_INSTRUCTION
            )
            system_blocks.append({"type": "text", "text": static_sys})
            system_blocks.append(
                {
                    "type": "text",
                    "text": cache_handle.verbatim_xml,
                    "cache_control": {"type": "ephemeral"},
                }
            )
            if system_instruction and system_instruction.strip():
                user_parts.append(f"[INSTRUCTIONS]\n{system_instruction.strip()}")
            if response_model is not None:
                schema_json = json.dumps(response_model.model_json_schema())
                user_parts.append(
                    f"Return valid JSON matching this schema exactly without extra keys:\n{schema_json}"
                )
            user_parts.append(prompt)
        else:
            if system_instruction and system_instruction.strip():
                system_blocks.append({"type": "text", "text": system_instruction.strip()})
            if response_model is not None:
                schema_json = json.dumps(response_model.model_json_schema())
                system_blocks.append(
                    {
                        "type": "text",
                        "text": (
                            "Return valid JSON matching this schema exactly without extra keys:\n"
                            f"{schema_json}"
                        ),
                    }
                )
            user_parts.append(prompt)

        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": self._max_tokens,
            "temperature": min(1.0, max(0.0, temperature)),
            "messages": [{"role": "user", "content": "\n\n".join(user_parts)}],
        }
        if system_blocks:
            payload["system"] = system_blocks

        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        resp = await client.post("/v1/messages", json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()

        usage = data.get("usage") or {}
        input_tokens = int(usage.get("input_tokens", 0) or 0)
        cache_read = int(usage.get("cache_read_input_tokens", 0) or 0)
        cache_create = int(usage.get("cache_creation_input_tokens", 0) or 0)
        prompt_tokens = input_tokens + cache_read + cache_create
        completion_tokens = int(usage.get("output_tokens", 0) or 0)

        stop_reason = str(data.get("stop_reason") or "").lower()
        blocks = data.get("content") or []
        text_parts = [
            str(b.get("text", ""))
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        combined_text = "\n".join(p for p in text_parts if p).strip() or None
        if stop_reason == "refusal" or combined_text is None:
            return ProviderResponse(
                text=None,
                prompt_tokens=prompt_tokens,
                cached_tokens=cache_read,
                completion_tokens=completion_tokens,
                refused=True,
                refusal_reason=stop_reason or "EMPTY_CONTENT",
            )
        return ProviderResponse(
            text=combined_text,
            prompt_tokens=prompt_tokens,
            cached_tokens=cache_read,
            completion_tokens=completion_tokens,
            refused=False,
        )


# ---------------------------------------------------------------------------
# Cache Session & Unified LLM Router
# ---------------------------------------------------------------------------


class StoryCacheSession:
    def __init__(self, router: LLMRouter, tracker: TickUsageTracker) -> None:
        self._router = router
        self._tracker = tracker
        self._handles: list[StoryCacheHandle] = []
        self._full_handle: StoryCacheHandle | None = None
        self._checkpoint_handle: StoryCacheHandle | None = None

    async def __aenter__(self) -> StoryCacheSession:
        return self

    async def evict_all(self) -> None:
        for handle in self._handles:
            await self._router.evict_cache(handle, tracker=self._tracker)

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        await self.evict_all()

    async def warm_full_story(
        self,
        chapters: Sequence[Chapter],
        *,
        work_type: WorkType = "original",
        fandom_context: str = "",
        system_instruction: str = DEFAULT_FICTION_SYSTEM_INSTRUCTION,
        participating_caught_up_count: int | None = None,
        min_participants_for_explicit_cache: int = 1,
        ttl_minutes_override: int | None = None,
    ) -> StoryCacheHandle | None:
        handle = await self._router.warm_story_cache(
            chapters,
            tracker=self._tracker,
            work_type=work_type,
            fandom_context=fandom_context,
            system_instruction=system_instruction,
            participating_caught_up_count=participating_caught_up_count,
            min_participants_for_explicit_cache=min_participants_for_explicit_cache,
            ttl_minutes_override=ttl_minutes_override,
        )
        if handle is not None:
            self._handles.append(handle)
            self._full_handle = handle
        return handle

    async def get_or_rewarm_full_story(
        self,
        chapters: Sequence[Chapter],
        *,
        work_type: WorkType = "original",
        fandom_context: str = "",
        system_instruction: str = DEFAULT_FICTION_SYSTEM_INSTRUCTION,
    ) -> StoryCacheHandle:
        if self._full_handle is not None and not self._full_handle.evicted:
            return self._full_handle
        return await self.warm_full_story(
            chapters,
            work_type=work_type,
            fandom_context=fandom_context,
            system_instruction=system_instruction,
        )

    async def warm_checkpoint(
        self,
        chapters: Sequence[Chapter],
        checkpoint_k: int,
        current_chapter_num: int,
        *,
        participating_behind_count: int,
        work_type: WorkType = "original",
        fandom_context: str = "",
        system_instruction: str = DEFAULT_FICTION_SYSTEM_INSTRUCTION,
    ) -> StoryCacheHandle | None:
        if (
            self._checkpoint_handle is not None
            and not self._checkpoint_handle.evicted
            and self._checkpoint_handle.max_chapter_num == checkpoint_k
        ):
            return self._checkpoint_handle
        handle = await self._router.warm_checkpoint_cache(
            chapters,
            checkpoint_k,
            current_chapter_num,
            participating_behind_count=participating_behind_count,
            tracker=self._tracker,
            work_type=work_type,
            fandom_context=fandom_context,
            system_instruction=system_instruction,
        )
        if handle is not None:
            self._handles.append(handle)
            self._checkpoint_handle = handle
        return handle


class LLMRouter:
    def __init__(
        self,
        config: LLMRouterConfig | None = None,
        *,
        gemini_adapter: LLMProviderAdapter | None = None,
        openai_adapter: LLMProviderAdapter | None = None,
        anthropic_adapter: LLMProviderAdapter | None = None,
    ) -> None:
        self.config = config or LLMRouterConfig()
        self._custom_gemini = gemini_adapter is not None
        self._custom_openai = openai_adapter is not None
        self._custom_anthropic = anthropic_adapter is not None
        self._gemini = gemini_adapter or GeminiProviderAdapter(
            api_key=self.config.gemini_api_key,
            safety_threshold=self.config.gemini_safety_threshold,
        )
        self._openai = openai_adapter or OpenAICompatProviderAdapter(
            api_key=self.config.openai_api_key,
            base_url=self.config.openai_base_url,
        )
        self._anthropic = anthropic_adapter or AnthropicProviderAdapter(
            api_key=self.config.anthropic_api_key,
        )
        self._semaphore = asyncio.Semaphore(self.config.max_concurrency)

    def update_config(self, new_config: LLMRouterConfig) -> None:
        self.config = new_config
        self._semaphore = asyncio.Semaphore(new_config.max_concurrency)
        if not self._custom_gemini:
            self._gemini = GeminiProviderAdapter(
                api_key=new_config.gemini_api_key,
                safety_threshold=new_config.gemini_safety_threshold,
            )
        if not self._custom_openai:
            self._openai = OpenAICompatProviderAdapter(
                api_key=new_config.openai_api_key,
                base_url=new_config.openai_base_url,
            )
        if not self._custom_anthropic:
            self._anthropic = AnthropicProviderAdapter(
                api_key=new_config.anthropic_api_key,
            )

    def _adapter_for(self, provider: ProviderKind) -> LLMProviderAdapter:
        if provider == "gemini":
            return self._gemini
        if provider == "anthropic":
            return self._anthropic
        return self._openai

    def create_usage_tracker(self) -> TickUsageTracker:
        return TickUsageTracker(
            max_cached_calls_per_tick=self.config.max_cached_calls_per_tick
        )

    def cache_session(self, tracker: TickUsageTracker) -> StoryCacheSession:
        return StoryCacheSession(self, tracker)

    def resolve_model(
        self,
        role: ModelRole,
        *,
        cache_handle: StoryCacheHandle | None = None,
        model_override: str | None = None,
    ) -> tuple[ProviderKind, str, str]:
        if cache_handle is not None:
            if (
                model_override is not None
                and model_override != self.config.cache_story_model
            ):
                raise CacheRoutingError(
                    f"Cannot override model to {model_override!r} when a story cache handle "
                    f"is attached; must route to CACHE_STORY_MODEL ({self.config.cache_story_model!r})"
                )
            canonical = self.config.cache_story_model
            provider, api_model = detect_provider(
                canonical,
                openai_base_url=self.config.openai_base_url,
                anthropic_api_key=self.config.anthropic_api_key,
            )
            if cache_handle.mode == "explicit_cache" and provider != "gemini":
                raise CacheRoutingError(
                    f"Explicit cache handle requires Gemini provider, got {provider!r} for {canonical!r}"
                )
            return provider, api_model, canonical

        if model_override:
            canonical = model_override
        elif role == "cache_story":
            canonical = self.config.cache_story_model
        elif role == "discourse":
            canonical = self.config.discourse_model or self.config.cache_story_model
        else:
            canonical = self.config.structured_json_model or self.config.cache_story_model

        provider, api_model = detect_provider(
            canonical,
            openai_base_url=self.config.openai_base_url,
            anthropic_api_key=self.config.anthropic_api_key,
        )
        return provider, api_model, canonical

    def _check_context_limit(
        self, token_count: int, tracker: TickUsageTracker
    ) -> None:
        tracker.max_story_tokens = max(tracker.max_story_tokens, token_count)
        limit = self.config.cache_story_context_limit
        ratio = token_count / limit
        if ratio >= 0.95:
            tracker.record_warning(
                f"CRITICAL: verbatim story token count ({token_count}) is at {ratio:.1%} "
                f"of CACHE_STORY_MODEL context limit ({limit}); chapters are never dropped."
            )
        elif ratio >= self.config.context_warning_ratio:
            tracker.record_warning(
                f"Verbatim story token count ({token_count}) is approaching "
                f"CACHE_STORY_MODEL context limit ({limit}, {ratio:.1%})."
            )

    async def warm_story_cache(
        self,
        chapters: Sequence[Chapter],
        *,
        tracker: TickUsageTracker,
        work_type: WorkType = "original",
        fandom_context: str = "",
        system_instruction: str = DEFAULT_FICTION_SYSTEM_INSTRUCTION,
        cache_key: str | None = None,
        participating_caught_up_count: int | None = None,
        min_participants_for_explicit_cache: int = 1,
        ttl_minutes_override: int | None = None,
    ) -> StoryCacheHandle | None:
        xml = build_full_story_xml(
            chapters, work_type=work_type, fandom_context=fandom_context
        )
        max_ch = max(c.chapter_num for c in chapters)
        key = cache_key or f"full:ch_{max_ch}"
        provider, api_model, canonical = self.resolve_model("cache_story")
        adapter = self._adapter_for(provider)
        token_count = await adapter.count_tokens(model=api_model, text=xml)
        self._check_context_limit(token_count, tracker)

        if (
            token_count >= self.config.min_explicit_cache_tokens
            and participating_caught_up_count is not None
            and participating_caught_up_count < min_participants_for_explicit_cache
        ):
            tracker.record_warning(
                f"Skipped full-story cache ({token_count} tokens) because "
                f"participating_caught_up_count={participating_caught_up_count} "
                f"< {min_participants_for_explicit_cache}; routing story-detached."
            )
            return None

        effective_ttl = (
            ttl_minutes_override
            if ttl_minutes_override is not None
            else self.config.story_cache_ttl_minutes
        )

        if provider == "gemini" and token_count >= self.config.min_explicit_cache_tokens:
            try:
                cache_id, actual_tokens = await adapter.create_cache(
                    model=api_model,
                    verbatim_xml=xml,
                    system_instruction=system_instruction,
                    ttl_minutes=effective_ttl,
                )
                tracker.explicit_caches_created += 1
                self._check_context_limit(actual_tokens, tracker)
                return StoryCacheHandle(
                    cache_key=key,
                    mode="explicit_cache",
                    model_name=canonical,
                    cache_id=cache_id,
                    verbatim_xml=xml,
                    token_count=actual_tokens,
                    max_chapter_num=max_ch,
                    ttl_minutes=effective_ttl,
                    system_instruction=system_instruction,
                )
            except Exception as exc:
                tracker.record_warning(
                    f"Explicit cache creation fell back to verbatim prefix ({exc})"
                )

        tracker.prefix_fallbacks += 1
        return StoryCacheHandle(
            cache_key=key,
            mode="verbatim_prefix",
            model_name=canonical,
            cache_id=None,
            verbatim_xml=xml,
            token_count=token_count,
            max_chapter_num=max_ch,
            ttl_minutes=effective_ttl,
            system_instruction=system_instruction,
        )

    async def warm_checkpoint_cache(
        self,
        chapters: Sequence[Chapter],
        checkpoint_k: int,
        current_chapter_num: int,
        *,
        participating_behind_count: int,
        tracker: TickUsageTracker,
        work_type: WorkType = "original",
        fandom_context: str = "",
        system_instruction: str = DEFAULT_FICTION_SYSTEM_INSTRUCTION,
    ) -> StoryCacheHandle | None:
        if checkpoint_k < 1 or checkpoint_k >= current_chapter_num:
            raise ValueError(
                f"checkpoint_k must satisfy 1 <= K < {current_chapter_num}, got {checkpoint_k}"
            )
        if (
            tracker.active_checkpoint_k is not None
            and tracker.active_checkpoint_k != checkpoint_k
        ):
            raise CheckpointBudgetError(
                f"Only 1 checkpoint bucket K is allowed per tick "
                f"(active={tracker.active_checkpoint_k}, requested={checkpoint_k})"
            )

        xml = build_checkpoint_xml(
            chapters,
            checkpoint_k,
            work_type=work_type,
            fandom_context=fandom_context,
        )
        provider, api_model, canonical = self.resolve_model("cache_story")
        adapter = self._adapter_for(provider)
        token_count = await adapter.count_tokens(model=api_model, text=xml)
        self._check_context_limit(token_count, tracker)

        if token_count >= self.config.min_explicit_cache_tokens:
            if participating_behind_count < 2:
                tracker.checkpoint_skipped_single_user = True
                tracker.record_warning(
                    f"Skipped large checkpoint K={checkpoint_k} cache ({token_count} tokens) "
                    f"because participating_behind_count={participating_behind_count} < 2."
                )
                return None

        tracker.active_checkpoint_k = checkpoint_k
        if provider == "gemini" and token_count >= self.config.min_explicit_cache_tokens:
            try:
                cache_id, actual_tokens = await adapter.create_cache(
                    model=api_model,
                    verbatim_xml=xml,
                    system_instruction=system_instruction,
                    ttl_minutes=self.config.story_cache_ttl_minutes,
                )
                tracker.explicit_caches_created += 1
                return StoryCacheHandle(
                    cache_key=f"checkpoint:ch_{checkpoint_k}",
                    mode="explicit_cache",
                    model_name=canonical,
                    cache_id=cache_id,
                    verbatim_xml=xml,
                    token_count=actual_tokens,
                    max_chapter_num=checkpoint_k,
                    ttl_minutes=self.config.story_cache_ttl_minutes,
                    system_instruction=system_instruction,
                )
            except Exception as exc:
                tracker.record_warning(
                    f"Checkpoint explicit cache fell back to verbatim prefix ({exc})"
                )

        tracker.prefix_fallbacks += 1
        return StoryCacheHandle(
            cache_key=f"checkpoint:ch_{checkpoint_k}",
            mode="verbatim_prefix",
            model_name=canonical,
            cache_id=None,
            verbatim_xml=xml,
            token_count=token_count,
            max_chapter_num=checkpoint_k,
            ttl_minutes=self.config.story_cache_ttl_minutes,
            system_instruction=system_instruction,
        )

    async def evict_cache(
        self,
        handle: StoryCacheHandle,
        *,
        tracker: TickUsageTracker | None = None,
    ) -> None:
        if handle.mode != "explicit_cache" or not handle.cache_id or handle.evicted:
            return
        provider, _ = detect_provider(
            handle.model_name,
            openai_base_url=self.config.openai_base_url,
            anthropic_api_key=self.config.anthropic_api_key,
        )
        adapter = self._adapter_for(provider)
        try:
            await adapter.delete_cache(handle.cache_id)
            handle.evicted = True
            if tracker is not None:
                tracker.explicit_caches_evicted += 1
        except Exception as exc:
            if tracker is not None:
                tracker.record_error(
                    f"Failed to evict cache {handle.cache_id!r}: {exc}"
                )

    async def generate_text(
        self,
        prompt: str,
        *,
        role: ModelRole = "cache_story",
        system_instruction: str | None = None,
        temperature: float = 0.85,
        cache_handle: StoryCacheHandle | None = None,
        tracker: TickUsageTracker | None = None,
        allow_detached_overflow: bool = False,
        model_override: str | None = None,
        thinking_budget_override: int | None = _UNSET_THINKING,
    ) -> LLMCallResult[str]:
        return await self._execute_call(
            prompt=prompt,
            role=role,
            system_instruction=system_instruction,
            temperature=temperature,
            cache_handle=cache_handle,
            response_model=None,
            tracker=tracker,
            allow_detached_overflow=allow_detached_overflow,
            model_override=model_override,
            thinking_budget_override=thinking_budget_override,
        )

    async def generate_structured(
        self,
        prompt: str,
        *,
        response_model: type[T],
        role: ModelRole = "structured_json",
        system_instruction: str | None = None,
        temperature: float = 0.2,
        cache_handle: StoryCacheHandle | None = None,
        tracker: TickUsageTracker | None = None,
        allow_detached_overflow: bool = False,
        model_override: str | None = None,
        thinking_budget_override: int | None = _UNSET_THINKING,
    ) -> LLMCallResult[T]:
        return await self._execute_call(
            prompt=prompt,
            role=role,
            system_instruction=system_instruction,
            temperature=temperature,
            cache_handle=cache_handle,
            response_model=response_model,
            tracker=tracker,
            allow_detached_overflow=allow_detached_overflow,
            model_override=model_override,
            thinking_budget_override=thinking_budget_override,
        )

    async def _execute_call(
        self,
        *,
        prompt: str,
        role: ModelRole,
        system_instruction: str | None,
        temperature: float,
        cache_handle: StoryCacheHandle | None,
        response_model: type[BaseModel] | None,
        tracker: TickUsageTracker | None,
        allow_detached_overflow: bool,
        model_override: str | None,
        thinking_budget_override: int | None = _UNSET_THINKING,
    ) -> LLMCallResult[Any]:
        active_tracker = tracker or self.create_usage_tracker()
        effective_handle = cache_handle
        effective_role = role
        detached_overflow = False

        # Safeguard #2: Count ANY story-attached call (explicit_cache OR verbatim_prefix)
        # against MAX_CACHED_CALLS_PER_TICK.
        if effective_handle is not None:
            if not active_tracker.can_use_cached_call():
                if allow_detached_overflow:
                    effective_handle = None
                    effective_role = "discourse"
                    detached_overflow = True
                    active_tracker.detached_overflow_calls += 1
                    if not active_tracker._overflow_warned:
                        active_tracker._overflow_warned = True
                        active_tracker.record_warning(
                            f"MAX_CACHED_CALLS_PER_TICK ({active_tracker.max_cached_calls_per_tick}) "
                            "reached; routing overflow calls story-detached to DISCOURSE_MODEL."
                        )
                else:
                    return LLMCallResult(
                        ok=False,
                        skipped=True,
                        skip_reason="cached_call_budget_exceeded",
                        error_detail=(
                            f"MAX_CACHED_CALLS_PER_TICK "
                            f"({active_tracker.max_cached_calls_per_tick}) exceeded"
                        ),
                    )
            else:
                active_tracker.cached_calls_used += 1

        provider, api_model, canonical_model = self.resolve_model(
            effective_role,
            cache_handle=effective_handle,
            model_override=model_override,
        )
        adapter = self._adapter_for(provider)
        used_cache = effective_handle is not None
        if thinking_budget_override is not _UNSET_THINKING:
            thinking_budget = thinking_budget_override
        else:
            thinking_budget = (
                self.config.gemini_discourse_thinking_budget
                if effective_role in ("cache_story", "discourse")
                else self.config.gemini_structured_thinking_budget
            )

        async with self._semaphore:
            last_error = ""
            for attempt in range(self.config.max_retries + 1):
                call_t0 = time.monotonic()
                rm_name = response_model.__name__ if response_model is not None else "text"
                try:
                    gen_kwargs: dict[str, Any] = {
                        "model": api_model,
                        "prompt": prompt,
                        "system_instruction": system_instruction,
                        "temperature": temperature,
                        "cache_handle": effective_handle,
                        "response_model": response_model,
                    }
                    if isinstance(adapter, GeminiProviderAdapter) or getattr(
                        adapter, "supports_thinking_budget", False
                    ):
                        gen_kwargs["thinking_budget"] = thinking_budget
                    if self.config.gemini_thinking_level is not None and (
                        isinstance(adapter, GeminiProviderAdapter)
                        or getattr(adapter, "supports_thinking_level", False)
                    ):
                        gen_kwargs["thinking_level"] = self.config.gemini_thinking_level
                    resp = await adapter.generate(**gen_kwargs)
                except Exception as exc:
                    elapsed_s = time.monotonic() - call_t0
                    last_error = str(exc)
                    is_timeout = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
                    if is_timeout:
                        active_tracker.record_warning(
                            f"Timeout ({elapsed_s:.1f}s) on {canonical_model} role={effective_role} "
                            f"schema={rm_name} prompt_chars={len(prompt)} thinking_budget={thinking_budget}"
                        )
                    if not is_timeout and attempt < self.config.max_retries:
                        active_tracker.retry_count += 1
                        delay = self.config.retry_base_delay_seconds * (2**attempt)
                        if delay > 0:
                            await asyncio.sleep(delay)
                        continue
                    active_tracker.provider_error_skips += 1
                    active_tracker.record_error(
                        f"Provider error on {canonical_model} (role={effective_role}, schema={rm_name}, "
                        f"prompt_chars={len(prompt)}, elapsed={elapsed_s:.1f}s): {last_error}"
                    )
                    return LLMCallResult(
                        ok=False,
                        skipped=True,
                        skip_reason="provider_error",
                        error_detail=last_error,
                        model_used=canonical_model,
                        used_cache=used_cache,
                        detached_overflow=detached_overflow,
                    )

                elapsed_s = time.monotonic() - call_t0
                if elapsed_s >= 20.0:
                    active_tracker.record_warning(
                        f"Slow LLM call ({elapsed_s:.1f}s) on {canonical_model} role={effective_role} "
                        f"schema={rm_name} prompt_chars={len(prompt)} thinking_budget={thinking_budget}"
                    )

                active_tracker.total_calls += 1
                active_tracker.prompt_tokens += resp.prompt_tokens
                active_tracker.cached_tokens += resp.cached_tokens
                active_tracker.completion_tokens += resp.completion_tokens

                if resp.refused:
                    active_tracker.refusal_skips += 1
                    return LLMCallResult(
                        ok=False,
                        skipped=True,
                        skip_reason="safety_refusal",
                        error_detail=resp.refusal_reason,
                        model_used=canonical_model,
                        used_cache=used_cache,
                        detached_overflow=detached_overflow,
                        prompt_tokens=resp.prompt_tokens,
                        cached_tokens=resp.cached_tokens,
                        completion_tokens=resp.completion_tokens,
                    )

                if response_model is not None:
                    raw_json = _extract_json_text(resp.text or "")
                    try:
                        parsed = response_model.model_validate_json(raw_json)
                    except (ValidationError, ValueError) as exc:
                        last_error = str(exc)
                        if attempt < self.config.max_retries:
                            active_tracker.retry_count += 1
                            continue
                        active_tracker.parse_error_skips += 1
                        return LLMCallResult(
                            ok=False,
                            text=resp.text,
                            skipped=True,
                            skip_reason="malformed_output",
                            error_detail=last_error,
                            model_used=canonical_model,
                            used_cache=used_cache,
                            detached_overflow=detached_overflow,
                            prompt_tokens=resp.prompt_tokens,
                            cached_tokens=resp.cached_tokens,
                            completion_tokens=resp.completion_tokens,
                        )
                    return LLMCallResult(
                        ok=True,
                        text=resp.text,
                        parsed=parsed,
                        model_used=canonical_model,
                        used_cache=used_cache,
                        detached_overflow=detached_overflow,
                        prompt_tokens=resp.prompt_tokens,
                        cached_tokens=resp.cached_tokens,
                        completion_tokens=resp.completion_tokens,
                    )

                return LLMCallResult(
                    ok=True,
                    text=resp.text or "",
                    model_used=canonical_model,
                    used_cache=used_cache,
                    detached_overflow=detached_overflow,
                    prompt_tokens=resp.prompt_tokens,
                    cached_tokens=resp.cached_tokens,
                    completion_tokens=resp.completion_tokens,
                )

        # Unreachable safeguard
        return LLMCallResult(
            ok=False,
            skipped=True,
            skip_reason="provider_error",
            error_detail="Exhausted retry loop",
            model_used=canonical_model,
            used_cache=used_cache,
            detached_overflow=detached_overflow,
        )
