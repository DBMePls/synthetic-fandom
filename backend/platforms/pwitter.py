from __future__ import annotations

from backend.platforms.base import BaseCartridge

CARTRIDGE = BaseCartridge(
    platform_id="pwitter",
    display_name="Pwitter",
    topology="quote_graph",
    default_spaces=[
        {
            "space_id_template": "pwitter:global",
            "display_name_template": "Global Feed",
        }
    ],
    allowed_node_types=["post", "reply", "quote", "fanwork"],
    titled_node_types=[],
    wave_action_weights={
        "wave_1a": {"post": 0.90, "fanwork": 0.10},
        "wave_1b": {"post": 0.85, "fanwork": 0.15},
        "wave_2a": {"reply": 0.65, "quote": 0.35},
        "wave_2b": {"reply": 0.75, "quote": 0.25},
        "wave_3": {"post": 0.35, "quote": 0.45, "fanwork": 0.20},
        "time_skip_wave": {"post": 0.45, "reply": 0.25, "quote": 0.15, "fanwork": 0.15},
        "reactive_wave": {"reply": 0.60, "quote": 0.35, "post": 0.05},
    },
    temperament_modifiers={
        "effort_delta": -0.25,
        "irony_delta": 0.15,
    },
    metric_capabilities={
        "supports_dislikes": False,
        "supports_reposts": True,
        "supports_quotes": True,
        "virality_exponent": 1.45,
        "engagement_multiplier": 1.3,
    },
    replies_count_mode="direct",
    feed_ranking_strategy="affinity_plus_breach",
    spawns_chapter_megathread=False,
    megathread_min_visibility=0.0,
    megathread_title_template="",
    megathread_reply_share=0.0,
    supports_splinter_spaces=False,
    splinter_naming_template="",
    supports_moderation=False,
    mod_trigger_threshold={},
    cross_platform_reference_support=True,
    cross_platform_ref_node_type="quote",
    outsider_bleed_rate=0.18,
    attention_window_size=4,
    format_constraints=(
        "Short-form microblog without titles. Assume everyone already read the chapter—react "
        "directly, elliptically, emotionally, or address characters/users directly (exclamations, "
        "questions, blunt takes, shameless bias) rather than recapping a scene just to call it an "
        "adjective. Quote-posts broadcast dunks or disagreement; replies fuel messy back-and-forth. "
        "Non-fanwork media_desc should be a brief casual attachment (meme, screenshot, rough edit, "
        "doodle), never a polished art prompt."
    ),
    culture_physics=(
        "High-velocity broadcast graph with real opposing camps—unapologetic fans clashing with "
        "blunt skeptics via quote-dunks, petty disagreement, and viral pile-ons rather than "
        "unanimous agreement. Rewards immediacy and sharp back-and-forth over recaps or essays."
    ),
    root_volume_multiplier=3.6,
    reply_density_multiplier=1.3,
    batch_burst_mode="timeline_burst",
    burst_size_range=(5, 7),
)
