from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from backend.core.models import (
    BatchBurstMode,
    FeedRankingStrategy,
    NodeType,
    PlatformTopology,
    RepliesCountMode,
)


@runtime_checkable
class PlatformCartridge(Protocol):
    platform_id: str
    display_name: str
    topology: PlatformTopology
    default_spaces: list[dict[str, str]]
    allowed_node_types: list[NodeType]
    titled_node_types: list[NodeType]
    wave_action_weights: dict[str, dict[str, float]]
    temperament_modifiers: dict[str, float]
    metric_capabilities: dict[str, bool | float]
    replies_count_mode: RepliesCountMode
    feed_ranking_strategy: FeedRankingStrategy
    spawns_chapter_megathread: bool
    megathread_min_visibility: float
    megathread_title_template: str
    megathread_reply_share: float
    supports_splinter_spaces: bool
    splinter_naming_template: str
    supports_moderation: bool
    mod_trigger_threshold: dict[str, int | float]
    cross_platform_reference_support: bool
    cross_platform_ref_node_type: NodeType | None
    outsider_bleed_rate: float
    attention_window_size: int
    format_constraints: str
    culture_physics: str
    root_volume_multiplier: float
    reply_density_multiplier: float
    batch_burst_mode: BatchBurstMode
    burst_size_range: tuple[int, int]


@dataclass(frozen=True)
class BaseCartridge:
    platform_id: str
    display_name: str
    topology: PlatformTopology
    default_spaces: list[dict[str, str]]
    allowed_node_types: list[NodeType]
    titled_node_types: list[NodeType]
    wave_action_weights: dict[str, dict[str, float]]
    temperament_modifiers: dict[str, float]
    metric_capabilities: dict[str, bool | float]
    replies_count_mode: RepliesCountMode
    feed_ranking_strategy: FeedRankingStrategy
    spawns_chapter_megathread: bool
    megathread_min_visibility: float
    megathread_title_template: str
    megathread_reply_share: float
    supports_splinter_spaces: bool
    splinter_naming_template: str
    supports_moderation: bool
    mod_trigger_threshold: dict[str, int | float]
    cross_platform_reference_support: bool
    cross_platform_ref_node_type: NodeType | None
    outsider_bleed_rate: float
    attention_window_size: int
    format_constraints: str
    culture_physics: str
    root_volume_multiplier: float = 1.0
    reply_density_multiplier: float = 1.0
    batch_burst_mode: BatchBurstMode = "flat_replies"
    burst_size_range: tuple[int, int] = (4, 6)


def normalize_slug(text: str, fallback: str = "story", max_len: int = 32) -> str:
    """Deterministically normalize a title or suffix into a lowercase ASCII slug."""
    ascii_lower = text.encode("ascii", errors="ignore").decode("ascii").lower()
    collapsed = re.sub(r"[^a-z0-9]+", "_", ascii_lower).strip("_")
    trimmed = collapsed[:max_len].strip("_")
    return trimmed if trimmed else fallback


def deduplicate_space_id(candidate_space_id: str, existing_space_ids: set[str]) -> str:
    """Append a numeric suffix (_2, _3, ...) if candidate_space_id already exists."""
    if candidate_space_id not in existing_space_ids:
        return candidate_space_id
    counter = 2
    while f"{candidate_space_id}_{counter}" in existing_space_ids:
        counter += 1
    return f"{candidate_space_id}_{counter}"


def render_default_spaces(
    cartridge: PlatformCartridge, project_title: str
) -> list[dict[str, str]]:
    slug = normalize_slug(project_title, fallback="story")
    expected_prefix = f"{cartridge.platform_id}:"
    rendered: list[dict[str, str]] = []
    for template in cartridge.default_spaces:
        space_id = template["space_id_template"].format(slug=slug)
        display_name = template["display_name_template"].format(slug=slug)
        if not space_id.startswith(expected_prefix):
            raise ValueError(
                f"Rendered space_id {space_id!r} must start with {expected_prefix!r}"
            )
        rendered.append({"space_id": space_id, "display_name": display_name})
    return rendered


def render_splinter_space(
    cartridge: PlatformCartridge,
    project_title: str,
    suffix: str,
    existing_space_ids: set[str],
) -> dict[str, str]:
    if not cartridge.supports_splinter_spaces or not cartridge.splinter_naming_template:
        raise ValueError(
            f"Platform {cartridge.platform_id!r} does not support splinter spaces"
        )
    slug = normalize_slug(project_title, fallback="story")
    norm_suffix = normalize_slug(suffix, fallback="alt")
    candidate = cartridge.splinter_naming_template.format(
        slug=slug, suffix=norm_suffix
    )
    expected_prefix = f"{cartridge.platform_id}:"
    if not candidate.startswith(expected_prefix):
        raise ValueError(
            f"Rendered splinter space_id {candidate!r} must start with {expected_prefix!r}"
        )
    space_id = deduplicate_space_id(candidate, existing_space_ids)
    display_name = space_id[len(expected_prefix) :]
    return {"space_id": space_id, "display_name": display_name}


def requires_title(cartridge: PlatformCartridge, node_type: str) -> bool:
    if node_type == "author_post":
        return len(cartridge.titled_node_types) > 0
    return node_type in cartridge.titled_node_types


def validate_node_type_for_account(
    cartridge: PlatformCartridge, node_type: str, account_role: str
) -> bool:
    if node_type == "author_post":
        return account_role == "human_author"
    if node_type == "mod_notice":
        return cartridge.supports_moderation and account_role in ("sim", "system")
    return node_type in cartridge.allowed_node_types
