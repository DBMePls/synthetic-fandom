from __future__ import annotations

from backend.platforms.base import BaseCartridge

CARTRIDGE = BaseCartridge(
    platform_id="veddit",
    display_name="Veddit",
    topology="nested_tree",
    default_spaces=[
        {
            "space_id_template": "veddit:v/{slug}",
            "display_name_template": "v/{slug}",
        }
    ],
    allowed_node_types=["thread", "reply", "fanwork"],
    titled_node_types=["thread", "fanwork"],
    wave_action_weights={
        "wave_1a": {"thread": 0.85, "fanwork": 0.15},
        "wave_1b": {"thread": 0.80, "fanwork": 0.20},
        "wave_2a": {"reply": 1.0},
        "wave_2b": {"reply": 1.0},
        "wave_3": {"thread": 0.55, "reply": 0.25, "fanwork": 0.20},
        "time_skip_wave": {"thread": 0.40, "reply": 0.40, "fanwork": 0.20},
        "reactive_wave": {"reply": 0.85, "thread": 0.15},
    },
    temperament_modifiers={
        "effort_delta": 0.20,
        "irony_delta": -0.10,
    },
    metric_capabilities={
        "supports_dislikes": True,
        "supports_reposts": False,
        "supports_quotes": False,
        "virality_exponent": 1.15,
        "engagement_multiplier": 1.0,
    },
    replies_count_mode="subtree",
    feed_ranking_strategy="upvote_plus_controversy",
    spawns_chapter_megathread=True,
    megathread_min_visibility=0.20,
    megathread_title_template="[Discussion] Chapter {chapter_num}: {title}",
    megathread_reply_share=0.70,
    supports_splinter_spaces=True,
    splinter_naming_template="veddit:v/{slug}_{suffix}",
    supports_moderation=True,
    mod_trigger_threshold={"min_replies": 5, "min_friction": 0.75},
    cross_platform_reference_support=True,
    cross_platform_ref_node_type="thread",
    outsider_bleed_rate=0.06,
    attention_window_size=6,
    format_constraints=(
        "Topic-scoped forum with descriptive titled root threads (questions, [Theory]/Discussion-"
        "style topics, or sharp observations—not tiny 3-word lowercase fragments) and untitled "
        "nested comment trees. Comments naturally use forum habits: multi-sentence reasoning, "
        "direct peer pushback or clarification, occasional tangential side-jokes, and quoting a "
        "complete clause or sentence with '>' on its own line followed by a blank line (\\n\\n) "
        "before the reply text (never quote mid-phrase or run the reply onto the same line as "
        "the quote)."
    ),
    culture_physics=(
        "Community-bounded discussion boards ranked by net approval and controversy. Distinct "
        "top-level comment angles branch into nested multi-turn debates, theory breakdowns, "
        "direct peer rebuttals, and space-specific consensus norms."
    ),
    root_volume_multiplier=1.0,
    reply_density_multiplier=2.4,
    batch_burst_mode="nested_subtree",
    burst_size_range=(5, 7),
)
