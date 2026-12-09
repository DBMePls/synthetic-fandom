from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from backend.agents.broker import BrokeredPrompt, CrowdBatchSpec
from backend.agents.llm_router import (
    LLMRouter,
    StoryCacheHandle,
    TickUsageTracker,
    estimate_tokens,
)
from backend.core.models import (
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    NodeType,
    User,
)
from backend.platforms.base import PlatformCartridge

_CREATIVE_HABIT_TERMS: tuple[str, ...] = (
    "visual",
    "fanwork",
    "art",
    "sketch",
    "transformative",
    "creative",
    "illustration",
    "comic",
    "concept",
    "edit",
)


class _GeneratedNodeOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    body: str
    media_desc: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=3)


class _CrowdReplyItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    author_id: str
    body: str
    media_desc: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=3)


class _CrowdBatchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    replies: list[_CrowdReplyItem] = Field(default_factory=list)


def _has_creative_output_habit(user: User) -> bool:
    haystack = " ".join([user.identity_anchor, *user.current_lenses]).lower()
    return any(term in haystack for term in _CREATIVE_HABIT_TERMS)


def sample_node_type_for_wave(
    user: User,
    cartridge: PlatformCartridge,
    wave_key: str,
    *,
    allowed_override: Sequence[NodeType] | None = None,
    visibility: float | None = None,
    chapter_num: int | None = None,
    rng: random.Random | None = None,
) -> NodeType:
    """Sample a node_type from cartridge.wave_action_weights with visibility & output-habit scaling."""
    gen = rng if rng is not None else random
    raw_weights = cartridge.wave_action_weights.get(wave_key, {})
    if allowed_override is not None:
        allowed_set = set(allowed_override)
        weights = {k: v for k, v in raw_weights.items() if k in allowed_set and v > 0}
    else:
        weights = {k: v for k, v in raw_weights.items() if v > 0}

    if not weights:
        fallback = allowed_override[0] if allowed_override else cartridge.allowed_node_types[0]
        return fallback

    if "fanwork" in weights:
        weights = dict(weights)
        if (visibility is not None or chapter_num is not None) and len(weights) > 1:
            vis = 0.5 if visibility is None else max(0.0, min(1.0, visibility))
            ch = 2 if chapter_num is None else max(1, chapter_num)
            if vis < 0.30:
                vis_factor = 0.05 + (vis / 0.30) * 0.15
            else:
                vis_factor = 0.20 + ((vis - 0.30) / 0.70) * 0.90
            ch_factor = (
                0.25 if ch == 1 else (0.65 if ch == 2 else (0.85 if ch == 3 else 1.0))
            )
            weights["fanwork"] = weights["fanwork"] * vis_factor * ch_factor
        if _has_creative_output_habit(user):
            weights["fanwork"] = weights["fanwork"] * 1.75

    keys = list(weights.keys())
    vals = [weights[k] for k in keys]
    return gen.choices(keys, weights=vals, k=1)[0]  # type: ignore[return-value]


def _synthesize_fallback_title(body: str) -> str:
    clean = " ".join(body.split())
    if len(clean) <= 72:
        return clean or "Untitled"
    return clean[:69].rstrip() + "..."


def _synthesize_fallback_media_desc(title: str | None, body: str) -> str:
    anchor = (title or "").strip() or " ".join(body.split())[:110].rstrip()
    return f"Derivative fanwork piece inspired by the story: {anchor}."


async def generate_single_node(
    router: LLMRouter,
    brokered: BrokeredPrompt,
    *,
    tick_id: str,
    stage: str,
    sim_day: int,
    sim_timestamp: str,
    current_chapter_num: int = 1,
    tracker: TickUsageTracker | None = None,
    allow_detached_overflow: bool = False,
) -> ContentNode | None:
    """Generate a single ContentNode asynchronously; return None cleanly on refusal/skip."""
    effective_handle = brokered.cache_handle
    if effective_handle is None and brokered.skim_xml_prefix is not None:
        effective_handle = StoryCacheHandle(
            cache_key=f"skim:{brokered.user.id}",
            mode="verbatim_prefix",
            model_name=router.config.cache_story_model,
            cache_id=None,
            verbatim_xml=brokered.skim_xml_prefix,
            token_count=estimate_tokens(brokered.skim_xml_prefix),
            max_chapter_num=current_chapter_num,
            ttl_minutes=router.config.story_cache_ttl_minutes,
        )

    role = (
        "discourse"
        if (brokered.allow_discourse_model and effective_handle is None)
        else "cache_story"
    )
    res = await router.generate_structured(
        brokered.prompt,
        response_model=_GeneratedNodeOutput,
        role=role,
        system_instruction=brokered.system_instruction,
        temperature=brokered.register.temperature,
        cache_handle=effective_handle,
        tracker=tracker,
        allow_detached_overflow=allow_detached_overflow,
    )
    if not res.ok or res.parsed is None:
        return None

    parsed = res.parsed
    body = parsed.body.strip()
    if not body:
        return None

    if brokered.requires_title:
        title: str | None = (
            parsed.title.strip()
            if (parsed.title and parsed.title.strip())
            else _synthesize_fallback_title(body)
        )
    else:
        title = None

    if brokered.node_type == "fanwork":
        media_desc: str | None = (
            parsed.media_desc.strip()
            if (parsed.media_desc and parsed.media_desc.strip())
            else _synthesize_fallback_media_desc(title, body)
        )
    elif brokered.register.attach_media:
        raw_media = (parsed.media_desc or "").strip()
        media_desc = raw_media[:220].rstrip() if raw_media else None
    else:
        media_desc = None

    tags = [t.strip().lower() for t in parsed.tags if t.strip()][:3]
    if not tags:
        tags = ["discussion"]

    node_id = uuid.uuid4().hex
    if brokered.node_type == "reply":
        if not brokered.target_node_id or not brokered.target_root_id:
            return None
        parent_id: str | None = brokered.target_node_id
        root_id = brokered.target_root_id
    else:
        parent_id = None
        root_id = node_id

    return ContentNode(
        id=node_id,
        project_id=brokered.user.project_id,
        platform_id=brokered.platform_id,
        space_id=brokered.space_id,
        parent_id=parent_id,
        root_id=root_id,
        node_type=brokered.node_type,
        author_id=brokered.user.id,
        tick_id=tick_id,
        stage=stage,
        sim_day=sim_day,
        sim_timestamp=sim_timestamp,
        payload=ContentNodePayload(
            title=title,
            body=body,
            media_desc=media_desc,
            tags=tags,
            quoted_node_id=brokered.quoted_node_id,
            quoted_platform_id=brokered.quoted_platform_id,
            is_megathread=False,
        ),
        metrics=ContentNodeMetrics(),
        status="active",
    )


async def generate_wave_nodes(
    router: LLMRouter,
    prompts: Sequence[BrokeredPrompt],
    *,
    tick_id: str,
    stage: str,
    sim_day: int,
    timestamps: Sequence[str],
    sim_days: Sequence[int] | None = None,
    current_chapter_num: int = 1,
    tracker: TickUsageTracker | None = None,
    allow_detached_overflow: bool = False,
) -> list[ContentNode]:
    """Run parallel async single-agent generation for a wave, isolating per-agent failures."""
    if not prompts:
        return []
    tasks = [
        generate_single_node(
            router,
            prompt,
            tick_id=tick_id,
            stage=stage,
            sim_day=(
                sim_days[idx]
                if (sim_days is not None and idx < len(sim_days))
                else sim_day
            ),
            sim_timestamp=timestamps[idx] if idx < len(timestamps) else timestamps[-1],
            current_chapter_num=current_chapter_num,
            tracker=tracker,
            allow_detached_overflow=allow_detached_overflow,
        )
        for idx, prompt in enumerate(prompts)
    ]
    raw_results = await asyncio.gather(*tasks, return_exceptions=True)
    nodes: list[ContentNode] = []
    for item in raw_results:
        if isinstance(item, Exception):
            if tracker is not None:
                tracker.record_error(f"Isolated generator error in {stage}: {item}")
            continue
        if item is not None:
            nodes.append(item)
    return nodes


async def _generate_single_crowd_batch(
    router: LLMRouter,
    spec: CrowdBatchSpec,
    *,
    tick_id: str,
    stage: str,
    sim_day: int,
    timestamps: Sequence[str],
    tracker: TickUsageTracker | None = None,
    allow_detached_overflow: bool = True,
) -> list[ContentNode]:
    role = (
        "discourse"
        if (spec.allow_discourse_model and spec.cache_handle is None)
        else "cache_story"
    )
    res = await router.generate_structured(
        spec.prompt,
        response_model=_CrowdBatchOutput,
        role=role,
        system_instruction=spec.system_instruction,
        temperature=spec.temperature,
        cache_handle=spec.cache_handle,
        tracker=tracker,
        allow_detached_overflow=allow_detached_overflow,
    )
    if not res.ok or res.parsed is None:
        return []

    valid_users = {u.id: u for u in spec.users}
    seen_authors: set[str] = set()
    nodes: list[ContentNode] = []

    for idx, item in enumerate(res.parsed.replies):
        uid = item.author_id.strip()
        if uid not in valid_users or uid in seen_authors:
            continue
        body = item.body.strip()
        if not body:
            continue
        seen_authors.add(uid)
        if spec.attach_media_by_user.get(uid, False):
            raw_media = (item.media_desc or "").strip()
            media_desc = raw_media[:220].rstrip() if raw_media else None
        else:
            media_desc = None
        tags = [t.strip().lower() for t in item.tags if t.strip()][:3] or ["discussion"]
        ts = timestamps[idx] if idx < len(timestamps) else timestamps[-1]
        nodes.append(
            ContentNode(
                id=uuid.uuid4().hex,
                project_id=spec.target_node.project_id,
                platform_id=spec.cartridge.platform_id,
                space_id=spec.space.space_id,
                parent_id=spec.target_node.id,
                root_id=spec.target_node.root_id,
                node_type="reply",
                author_id=uid,
                tick_id=tick_id,
                stage=stage,
                sim_day=sim_day,
                sim_timestamp=ts,
                payload=ContentNodePayload(
                    title=None,
                    body=body,
                    media_desc=media_desc,
                    tags=tags,
                    is_megathread=False,
                ),
                metrics=ContentNodeMetrics(),
                status="active",
            )
        )
    return nodes


async def generate_crowd_batch_nodes(
    router: LLMRouter,
    batch_specs: Sequence[CrowdBatchSpec],
    *,
    tick_id: str,
    stage: str,
    sim_day: int,
    timestamps_by_batch: Sequence[Sequence[str]],
    tracker: TickUsageTracker | None = None,
    allow_detached_overflow: bool = True,
) -> list[ContentNode]:
    """Run concurrent budget-batched background crowd calls (1 call per batch of 4-6 replies)."""
    if not batch_specs:
        return []
    tasks = [
        _generate_single_crowd_batch(
            router,
            spec,
            tick_id=tick_id,
            stage=stage,
            sim_day=sim_day,
            timestamps=(
                timestamps_by_batch[idx]
                if idx < len(timestamps_by_batch) and timestamps_by_batch[idx]
                else [f"Day {sim_day:04d} 11:45"]
            ),
            tracker=tracker,
            allow_detached_overflow=allow_detached_overflow,
        )
        for idx, spec in enumerate(batch_specs)
    ]
    raw_results = await asyncio.gather(*tasks, return_exceptions=True)
    nodes: list[ContentNode] = []
    for item in raw_results:
        if isinstance(item, Exception):
            if tracker is not None:
                tracker.record_error(f"Isolated crowd batch error in {stage}: {item}")
            continue
        nodes.extend(item)
    return nodes
