# Changelog

## [Unreleased]

- Added declarative per-platform ecology fields to `PlatformCartridge` (`root_volume_multiplier`, `reply_density_multiplier`, `batch_burst_mode`, `burst_size_range`) and generalized batched generation to support multi-post timeline bursts (`TimelineBurstSpec`) and nested multi-turn reply subtrees (`NestedSubtreeSpec`), plus smoother high-visibility cast scaling and dedicated megathread subtree participation headroom so standalone threads never starve chapter megathreads.
- Simplified `broker.py` prompt framing to concise positive behavioral guidance instead of a long list of negative prohibitions, added anti-flanderization self-memory injection (`already_said`) across both single-turn and batched prompts, added configurable `gemini_batch_thinking_budget` (default `0`) and `gemini_structured_thinking_budget` (default `512`), forwarded `supports_thinking_budget` through wrapped LLM adapters, and made per-call timeouts fail fast instead of burning retries.
- Switched user spawning to small chunks (`chunk_size=6`) seeded with Python-sampled orthogonal handle shapes, bimodal temperament variance, and balanced platform assignment, paired with verbatim chapter `focal_anchors` extraction distributed across caught-up Wave 1 bursts.
- Overhauled multi-day `time_skip` hiatus ticks to spawn latecomer/binger cohorts (`delta_days >= 3`), spread old-thread revivals across multiple distinct roots with softer recency decay (`0.02`), run scaled multi-day hiatus timeline bursts and nested subtrees, and enforce strict temporal causality (zero backward-in-time replies or quotes).
- Rebalanced dislike-enabled vote math in `dynamics.py` so normal posts stay positive and ~8–12% of high-friction/contrarian comments land realistically negative (`-2` to `-18`); updated nested subtrees to branch with multiple top-level comments (`parent_ref='ROOT'`), fixed `>` quote spacing and duplicate `Chapter N:` megathread title prefixes, enforced strict `wave_3` knowledge walls (excluding `behind` users from current-chapter bursts and gating current-tick quotes by `outsider_bleed_rate`), prevented self-quoting in thread context and `time_skip_wave`, sharpened declarative Pwitter vs Veddit cultural contrast, and removed 1-note caricature mechanics slots from `spawner.py`.
- Added `scripts/eval_fandom.py` for repeatable multi-preset simulation runs, per-platform structural/cost metrics, markdown feed dumps, and anonymized blind A/B comparisons.

## [v1.1.0] - 2026-12-09

- Made Wave 3 cross-platform references rare and earned (~13% chance, restricted to standout locked, ratioed, or high-engagement posts) and scaled fanwork rarity smoothly by project visibility and chapter count.
- Moved non-fanwork inline `media_desc` attachments to a Python-rolled `attach_media` decision (~14% on low-effort platforms, ~7% on higher-effort forums, ~28% in meme-play mode, 100% on fanworks) with strict stripping when `False`.
- Added an optional hybrid batched background crowd pass inside `wave_2b` controlled by a new persisted `crowd_density` setting (`compact` / `standard` / `bustling` in `settings.json` and the Settings modal), enriching chapter megathreads, quieter standalone posts, and occasional prior-tick posts/fanworks while preserving strict same-tier knowledge-wall batch purity.
- Replaced real-name handle and formal punctuation biases in user spawning with anonymous internet pseudonyms, minimal/mismatched display names, and casual modern writing-mechanics distributions.
- Tightened short-form length bands (`fragment` 2–10 words, `brief` 10–25 words, `standard` 25–75 words, `deep` 75–180 words), shifted length-band weighting by platform effort and reply context, and added anti-template cadence rules banning semicolons/em-dashes on short posts and `"Honestly,"` / essay-closer fillers.
- Raised initial `niche` cast spawns, expanded the active cast soft cap (`35–85`), softened `activity_drive` sampling skew, and added a per-tick per-author participation cap so chapters surface more unique voices at the same token budget.
- Added automated Dead-Internet realism checks (short-form `< 12w` rate, semicolon rate, `"honestly"` opener rate, and unique active authors per chapter per platform) to `scripts/audit_quality.py`.
- Scaled `time_skip` ("Pass Time") activity budgets with both visibility and hiatus length (`+1d`, `+1w`, `+1m`) and added a soft long-tail decay floor so extended hiatuses cool down naturally without flatlining.
- Spread `time_skip_wave` posts across multiple days with front-loaded timestamps and added a second atomic reply/quote round so hiatus posts get real peer banter strictly after their parent timestamps.
- Fixed post-hiatus visibility double-decay on comeback chapters, preserved long-arc `active_predictions` and `iconic_moments` across chapters with explicit resolution, capped emergent memes to concise phrases (<= 7 words / 55 chars), and improved high-volatility thread friction and peer rivalry detection.
- Expanded spawner handle diversity window (up to 60 handles + overused root avoidance) and added optional inline `media_desc` attachments on regular posts/replies with cleaner hashtag and flair rendering on Pwitter and Veddit.

## [v1.0.0]

Initial standalone release of Synthetic Fandom.

- **Interactive parody feeds:** Browse and interact with **Pwitter** (microblogging, replies, quotes, likes/reposts, user profiles) and **Veddit** (nested collapsible comment threads, upvotes/downvotes, score-threshold collapsing, splinter communities).
- **Verbatim story engine & knowledge walls:** Uses provider context caching (with verbatim prefix fallback, zero RAG, and zero story summarization) paired with Python-enforced asymmetric knowledge walls (`caught_up`, `behind`, `dropped_lurking`, `osmosis_only`) and deterministic multi-wave engagement metrics.
- **Author Studio:** Bulk manuscript splitting into a chapter draft queue, **Silent Publish** (add canon with zero LLM ticks), **Post-Canon** batch publishing, and safe chapter editing or rewinding.
- **Pass Time & human accounts:** Run multi-day hiatus ticks with audience decay and latecomer binging, post announcements from the **Official Author** account, or participate anonymously through strictly isolated **Secret Burner** accounts.
- **Emergent community state:** Tracks aging recurring phrases/memes, fanon myths, micro-celebrities, splinter communities, moderation actions, directed peer relationships, and closed fandom eras in local SQLite storage.
- **Standalone portable builds:** Prebuilt Windows (`synthetic-fandom-windows-x64.zip`) and Linux (`synthetic-fandom-linux-x64.tar.gz`) archives with one-click browser launch and persistent local settings (`data/settings.json`).
