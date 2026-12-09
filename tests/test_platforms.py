from __future__ import annotations

import math
from pathlib import Path

import pytest

from backend.core.db import Database
from backend.core.models import CANONICAL_WAVE_KEYS
from backend.platforms.base import (
    BaseCartridge,
    PlatformCartridge,
    deduplicate_space_id,
    normalize_slug,
    render_default_spaces,
    render_splinter_space,
    requires_title,
    validate_node_type_for_account,
)
from backend.platforms.registry import CartridgeRegistry, get_cartridge, list_platform_ids


def test_dynamic_discovery_loads_phase1_cartridges() -> None:
    ids = list_platform_ids()
    assert ids == ["pwitter", "veddit"]

    pwitter = get_cartridge("pwitter")
    veddit = get_cartridge("veddit")
    assert isinstance(pwitter, PlatformCartridge)
    assert isinstance(veddit, PlatformCartridge)

    # Pwitter exact Phase 1 contract
    assert pwitter.topology == "quote_graph"
    assert pwitter.allowed_node_types == ["post", "reply", "quote", "fanwork"]
    assert pwitter.titled_node_types == []
    assert pwitter.replies_count_mode == "direct"
    assert pwitter.feed_ranking_strategy == "affinity_plus_breach"
    assert pwitter.spawns_chapter_megathread is False
    assert pwitter.supports_splinter_spaces is False
    assert pwitter.supports_moderation is False
    assert pwitter.metric_capabilities["supports_quotes"] is True
    assert pwitter.metric_capabilities["supports_reposts"] is True
    assert pwitter.metric_capabilities["supports_dislikes"] is False
    assert pwitter.cross_platform_reference_support is True
    assert pwitter.cross_platform_ref_node_type == "quote"
    assert pwitter.root_volume_multiplier == 3.6
    assert pwitter.reply_density_multiplier == 1.3
    assert pwitter.batch_burst_mode == "timeline_burst"
    assert pwitter.burst_size_range == (5, 7)

    # Veddit exact Phase 1 contract
    assert veddit.topology == "nested_tree"
    assert veddit.allowed_node_types == ["thread", "reply", "fanwork"]
    assert veddit.titled_node_types == ["thread", "fanwork"]
    assert veddit.replies_count_mode == "subtree"
    assert veddit.feed_ranking_strategy == "upvote_plus_controversy"
    assert veddit.spawns_chapter_megathread is True
    assert veddit.megathread_min_visibility == 0.20
    assert veddit.megathread_reply_share == 0.70
    assert veddit.supports_splinter_spaces is True
    assert veddit.supports_moderation is True
    assert veddit.metric_capabilities["supports_dislikes"] is True
    assert veddit.metric_capabilities["supports_reposts"] is False
    assert veddit.metric_capabilities["supports_quotes"] is False
    assert veddit.cross_platform_reference_support is True
    assert veddit.cross_platform_ref_node_type == "thread"
    assert veddit.root_volume_multiplier == 1.0
    assert veddit.reply_density_multiplier == 2.4
    assert veddit.batch_burst_mode == "nested_subtree"
    assert veddit.burst_size_range == (5, 7)

    for cartridge in (pwitter, veddit):
        assert set(CANONICAL_WAVE_KEYS).issubset(cartridge.wave_action_weights.keys())
        for wave_key, weights in cartridge.wave_action_weights.items():
            assert math.isclose(sum(weights.values()), 1.0, abs_tol=1e-6), wave_key


def test_slug_normalization_and_deduplication() -> None:
    assert normalize_slug("The Clockwork Harbor!!") == "the_clockwork_harbor"
    assert normalize_slug("   ---   ") == "story"
    assert normalize_slug("日本語タイトル") == "story"
    long_slug = normalize_slug("a" * 50)
    assert len(long_slug) == 32
    assert not long_slug.endswith("_")

    existing = {"veddit:v/story_alt", "veddit:v/story_alt_2"}
    assert deduplicate_space_id("veddit:v/story_alt", existing) == "veddit:v/story_alt_3"
    assert deduplicate_space_id("veddit:v/story_new", existing) == "veddit:v/story_new"

    veddit = get_cartridge("veddit")
    splinter = render_splinter_space(veddit, "Story", "Alt!", existing)
    assert splinter["space_id"] == "veddit:v/story_alt_3"
    assert splinter["display_name"] == "v/story_alt_3"


def test_title_and_account_node_type_validation() -> None:
    pwitter = get_cartridge("pwitter")
    veddit = get_cartridge("veddit")

    assert requires_title(pwitter, "post") is False
    assert requires_title(pwitter, "author_post") is False
    assert requires_title(veddit, "thread") is True
    assert requires_title(veddit, "fanwork") is True
    assert requires_title(veddit, "reply") is False
    assert requires_title(veddit, "author_post") is True

    assert validate_node_type_for_account(pwitter, "author_post", "human_author") is True
    assert validate_node_type_for_account(pwitter, "author_post", "sim") is False
    assert validate_node_type_for_account(pwitter, "author_post", "human_burner") is False
    assert validate_node_type_for_account(pwitter, "post", "human_burner") is True
    assert validate_node_type_for_account(pwitter, "thread", "sim") is False
    assert validate_node_type_for_account(veddit, "mod_notice", "sim") is True
    assert validate_node_type_for_account(pwitter, "mod_notice", "sim") is False


def test_custom_mock_cartridge_plugs_into_db_seeding(tmp_path: Path) -> None:
    mock_cartridge = BaseCartridge(
        platform_id="mockchat",
        display_name="MockChat",
        topology="flat_stream",
        default_spaces=[
            {
                "space_id_template": "mockchat:lobby_{slug}",
                "display_name_template": "#lobby-{slug}",
            }
        ],
        allowed_node_types=["chat_msg"],
        titled_node_types=[],
        wave_action_weights={k: {"chat_msg": 1.0} for k in CANONICAL_WAVE_KEYS},
        temperament_modifiers={"effort_delta": -0.3, "irony_delta": 0.1},
        metric_capabilities={
            "supports_dislikes": False,
            "supports_reposts": False,
            "supports_quotes": False,
            "virality_exponent": 1.0,
            "engagement_multiplier": 1.0,
        },
        replies_count_mode="direct",
        feed_ranking_strategy="chronological",
        spawns_chapter_megathread=False,
        megathread_min_visibility=0.0,
        megathread_title_template="",
        megathread_reply_share=0.0,
        supports_splinter_spaces=False,
        splinter_naming_template="",
        supports_moderation=False,
        mod_trigger_threshold={},
        cross_platform_reference_support=False,
        cross_platform_ref_node_type=None,
        outsider_bleed_rate=0.05,
        attention_window_size=10,
        format_constraints="Short sequential chat messages.",
        culture_physics="Fast synchronous room chatter.",
    )

    custom_registry = CartridgeRegistry()
    custom_registry.register(mock_cartridge)
    assert render_default_spaces(mock_cartridge, "Starlight Signal") == [
        {
            "space_id": "mockchat:lobby_starlight_signal",
            "display_name": "#lobby-starlight_signal",
        }
    ]

    db = Database(tmp_path / "custom.db", registry=custom_registry)
    db.init_schema()
    project = db.create_project("Starlight Signal", "original", "niche")
    spaces = db.list_spaces(project.id)
    assert len(spaces) == 1
    assert spaces[0].space_id == "mockchat:lobby_starlight_signal"
    assert spaces[0].platform_id == "mockchat"
