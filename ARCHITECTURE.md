# ARCHITECTURE.md — Cross-Platform Emergent Fandom Simulator

> **INSTRUCTIONS FOR AI CODING AGENTS (READ FIRST):**
> This document is the single source of truth for system architecture, data contracts, and engineering invariants. Do not violate module boundaries, do not introduce platform-specific conditionals into `/core` or `/agents`, and **NEVER hardcode concrete fandom memes, sample character tropes, franchise references, cliché slang, or static persona stereotypes into code or LLM prompt templates.** All cultural behavior must emerge strictly from the submitted story text, user state, platform topology, and prior simulation events.

---

## 1. Project Overview & Non-Negotiable Invariants

This application is a local, Bring-Your-Own-Key (BYOK), multi-agent sociological simulator for serialized fiction (both original works and fanfiction). As an author releases chapters, passes simulated time, or participates directly, an ecosystem of persistent, heterogeneous agents forms across distinct simulated social platforms.

### Core System Invariants
1. **100% Verbatim Story Text (Zero Summarization, Zero RAG):**
   - Story chapters are **never** summarized, compressed, or chunked into a RAG vector database.
   - Agents who read the story receive exact verbatim chapter text via explicit context caching or verbatim prefix prompting.
   - *(Note: Individual user memories and cultural state are intentionally lossy and compact—just like real readers—while the source text itself remains untouched.)*
2. **Enforce Hard Boundaries in Code; Trust the LLM on Cognition:**
   - **Code enforces:** Hard knowledge walls (unread chapters, zero-read users, strict checkpoint `K` boundaries, `behind`-filtered receipts, and validation/clamping of any Aftermath-proposed `reading_state` transitions), validation of all Aftermath-emitted `node_id` and `user_id` references (rejecting hallucinated IDs, self-relationships, or non-`sim` mutations), engagement metrics (views, likes, dislikes, reposts, quotes, growth, decay, ratios), thread friction & moderation thresholds, simulated clock progression, feed routing, cast caps, visibility-scaled participation budgets, cached-call cost guardrails, concrete length-band rolls, deterministic meme ID/`age_ticks` ownership via delta updates, SQLite-hydrated receipt snippets, non-`sim` account protection, root-only lock & node removal enforcement, atomic stage persistence, and state caps.
   - **LLM handles:** Attention/skimming behavior, selective focus, imperfect recall across discourse waves, misinterpretation, tone, dialect, and emergent cultural drift.
3. **Author as *Affect*, Never *Direction*:**
   - Chapters, Author's Notes, upload cadence, and direct author posts act strictly as external stimuli colliding with existing community inertia and user state. The engine never scripts or forces a uniform crowd reaction.
4. **Platform-Agnostic Core (Zero Legacy Cruft):**
   - Every artifact across every social site (short posts, nested forum threads, replies, quotes, chat messages, video posts, fanworks, human-authored posts) is stored in one unified `content_nodes` table.
   - All platform-specific behavior, title requirements, metrics capabilities, chapter megathread behavior, moderation support, cross-platform reference node types, and feed-ranking rules live strictly inside plug-and-play Cartridges in `/platforms`.
5. **No Hardcoded Fandom Archetypes or Popularity Ceilings:**
   - Users are defined by universal psychological/demographic primitives, not rigid fandom role enums.
   - Popularity uses soft probabilistic momentum, decay, and stochastic catalysts rather than artificial walls or unrealistic instant virality.
6. **Zero Example Anchoring (Anti-Overfitting):**
   - Prompts must specify *abstract mechanics, structural habits, and constraints only*. Never seed prompt templates with illustrative jokes, catchphrases, or specific genre clichés.

---

## 2. Tech Stack

Keep the stack minimal, transparent, and easy to inspect:
- **Backend:** Python 3.11+ with **FastAPI** and Pydantic v2 (strict JSON schemas for structured LLM outputs).
- **Database:** **SQLite** (single local `.db` file per workspace/project; raw SQL or lightweight SQLAlchemy/SQLModel without complex migration overhead; enable `PRAGMA foreign_keys = ON`).
- **LLM Layer:** Provider-agnostic adapter supporting **Explicit Context Caching** and **Prefix Prompt Caching** (primary target: Google Gemini API via `google-genai` for 1M-token verbatim context caching; secondary: OpenAI-compatible endpoints / OpenRouter / local endpoints via BYOK `.env` or UI settings).
- **Frontend:** **React + TypeScript + Vite + Tailwind CSS** (thin presentation layer rendering `content_nodes` dynamically per platform cartridge).

---

## 3. Directory Structure & Strict Boundaries

```text
/fandom-sim
├── ARCHITECTURE.md
├── .env.example              # BYOK API keys, default model config & MAX_CACHED_CALLS_PER_TICK
├── backend/
│   ├── main.py               # FastAPI entry point & API routes
│   ├── core/                 # PURE ENGINE — NO platform-specific logic allowed
│   │   ├── db.py             # SQLite initialization & clean CRUD repositories
│   │   ├── models.py         # Pydantic domain schemas (Users, Nodes, Spaces, Zeitgeist, Dynamics, etc.)
│   │   ├── dynamics.py       # Soft momentum, visibility, decay, catalysts, friction, reading-state churn, cadence trends, two-pass metrics
│   │   ├── signals.py        # Story signal extraction & smooth-vs-whiplash drift math
│   │   └── engine.py         # World Clock & unified Tick Orchestrator (Waves, Time Skip, Interventions)
│   ├── agents/               # COGNITION & MEMORY — NO platform-specific logic allowed
│   │   ├── llm_router.py     # Multi-model client, explicit story/checkpoint cache lifecycle, refusal & token/budget guardrails
│   │   ├── spawner.py        # Cohort user generation weighted by active Story Signals
│   │   ├── broker.py         # Context Broker (hard walls, feed routing, self-memory, eras, tenure, length-band, mask-slip & focus rolls)
│   │   ├── generator.py      # Async single-agent (default) & optional budget-batched ContentNode generation
│   │   └── aftermath.py      # Dual parallel batched post-cycle updater (Macro Culture + Micro Users/Ties)
│   └── platforms/            # PLUG-AND-PLAY CARTRIDGES — All site-specific rules live here
│       ├── base.py           # Abstract PlatformCartridge interface
│       ├── registry.py       # Dynamic cartridge loader
│       ├── pwitter.py        # Phase 1: High-velocity microblog/quote-graph cartridge
│       ├── veddit.py         # Phase 1: Nested forum/sub-community cartridge
│       └── (future: fiscord.py, vidtube.py, fiktak.py, instafam.py)
└── frontend/
    └── src/
        ├── api/              # Typed backend API client
        ├── components/       # Shared UI (World Clock bar, Chapter uploader, Author/Burner composer)
        └── platforms/        # Platform-specific visual renderers mapped by platform_id
            ├── PwitterView.tsx
            └── VedditView.tsx
```

### Mandatory Boundary Rules
- Files in `backend/core/` and `backend/agents/` **MUST NEVER** contain platform-specific branches (e.g., no `if platform == "pwitter"` or `if platform == "veddit"`). Query declarative properties from `PlatformCartridge` via `platforms/registry.py` instead.
- All LLM prompts must be assembled dynamically from structured templates in `agents/` + abstract cartridge descriptors in `platforms/`.

---

## 4. Database Schema (SQLite)

Every table is designed for long-term extensibility without schema rewrites. All 9 tables and indexes are created cleanly on startup in dependency order. On project creation, `db.py` seeds default platform-prefixed rows in `spaces`, one `'system'` utility user, one `'human_author'` account, and an initial empty valid JSON row in `zeitgeist_state`. Exact JSON field types for `dynamics_json`, `zeitgeist_state.state_json` (including typed `MemeEntry` and `ReceiptRef` entries, `fault_lines: list[str]`, `platform_splits: dict[str, str]`, etc.), `temperament_json`, and `reading_state_json` are pinned strictly as Pydantic v2 models in `backend/core/models.py` and shared across `db.py`, `aftermath.py`, and `broker.py`.

```sql
-- 1. Story Workspace & Global Simulation State
CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    work_type TEXT NOT NULL,          -- 'original' | 'fanfiction'
    fandom_context TEXT DEFAULT '',   -- Optional existing-canon context if work_type == 'fanfiction'
    scale_preset TEXT NOT NULL,       -- Soft initial visibility prior: 'obscure' | 'niche' | 'mid' | 'breakout'
    sim_day INTEGER DEFAULT 0,
    last_chapter_num INTEGER DEFAULT 0,
    last_chapter_sim_day INTEGER DEFAULT 0,
    dynamics_json TEXT NOT NULL,      -- JSON: visibility, stickiness, volatility, mood_inertia, active_reader_est
    historical_signals_json TEXT NOT NULL, -- JSON: rolling baseline of story demographic attractors
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 2. Full Raw Verbatim Chapters (NEVER summarized)
CREATE TABLE chapters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    chapter_num INTEGER NOT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,           -- Exact verbatim prose
    word_count INTEGER NOT NULL,      -- Computed on insert for cadence/length metadata
    author_note TEXT DEFAULT '',      -- Optional author's note attached to release
    signals_json TEXT DEFAULT '{}',   -- Extracted cultural/demographic attractors & drift score
    metrics_json TEXT DEFAULT '{}',   -- Silent majority metrics (views, likes, bookmarks, drop-offs)
    published_sim_day INTEGER NOT NULL,
    UNIQUE(project_id, chapter_num)
);

-- 3. Persistent Platform Spaces (Default Spaces + Dynamic Splinter Spaces)
-- Namespace & Slug Normalization Rule:
--   * space_id MUST always be platform-prefixed ("{platform_id}:{local_slug}"),
--     e.g. 'pwitter:global', 'veddit:v/story_slug', 'veddit:v/story_slug_alt', so future platforms
--     sharing a 'global' feed never collide on PRIMARY KEY or inside users.is_mod_spaces_json / active_spaces_json.
--   * {slug} is deterministically normalized from projects.title (lowercase ASCII alphanumeric + underscores,
--     collapsed/trimmed to <= 32 chars, fallback 'story'). Splinter {suffix} is normalized identically and
--     deduplicated (e.g. numeric suffix) against existing spaces.space_id for that project_id before insert.
CREATE TABLE spaces (
    project_id TEXT NOT NULL REFERENCES projects(id),
    space_id TEXT NOT NULL,           -- Platform-prefixed canonical ID (e.g. 'veddit:v/story_slug', 'pwitter:global')
    platform_id TEXT NOT NULL,        -- e.g. 'pwitter', 'veddit'
    display_name TEXT NOT NULL,       -- Human-facing label (e.g. 'v/story_slug', 'Global Feed')
    is_default INTEGER DEFAULT 1,     -- 1 for cartridge-seeded spaces, 0 for emergent splinter spaces
    is_active INTEGER DEFAULT 1,
    created_sim_day INTEGER NOT NULL,
    founding_context TEXT DEFAULT '', -- Concise reason if spawned as a splinter space
    local_culture_note TEXT DEFAULT '', -- Compact (~60-100 word) rolling local vibe/norms for this space
    PRIMARY KEY (project_id, space_id)
);

-- 4. Persistent Users (3-Layer Soul Model + Human Player & System Utility Accounts)
-- Note: On project creation, db.py seeds one 'system' utility account (for automated megathreads/notices)
-- and one 'human_author' account ('human_burner' accounts may be created on demand in Phase 2).
-- Layer 1/2 fields default to empty for 'human_author', 'human_burner', and 'system' accounts.
-- Autonomous tick selection, dormancy rotation, dormant re-awakening, reading-state churn,
-- reputation updates, and user-row aftermath mutations MUST filter strictly to account_role == 'sim'.
CREATE TABLE users (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    handle TEXT NOT NULL,             -- Intentionally shared across platforms for user recognition
    display_name TEXT NOT NULL,
    account_role TEXT DEFAULT 'sim',  -- 'sim' | 'human_author' | 'human_burner' | 'system'
    joined_chapter INTEGER NOT NULL,
    joined_sim_day INTEGER NOT NULL,
    is_dormant INTEGER DEFAULT 0,
    is_mod_spaces_json TEXT DEFAULT '[]', -- JSON list of platform-prefixed space_ids where user holds moderation status
    reputation_score REAL DEFAULT 0.0,    -- Rolling engagement metric driving organic micro-celebrities
    activity_drive REAL DEFAULT 0.5,      -- Likelihood of participating in active ticks
    -- Layer 1 (Stable Bones; populated for 'sim' accounts):
    identity_anchor TEXT DEFAULT '',      -- Freeform concise demographic/background prose + asymmetric interpretive blind spots (may include an abstract recurring output habit)
    style_fingerprint TEXT DEFAULT '',    -- Orthogonal abstract writing mechanics (casing, punctuation, rhythm/fragmentation, paragraphing; NO slang)
    temperament_json TEXT DEFAULT '{}',   -- JSON: { stubbornness, friction, irony_shield, effort } (0.0-1.0)
    -- Layer 2 (Mutable Flesh; populated for 'sim' accounts):
    reading_state_json TEXT DEFAULT '{}', -- JSON: { status, last_chapter_read, attention }
    current_lenses_json TEXT DEFAULT '[]',-- JSON list (0-3 freeform strings; optional attachments, interpretive biases, or recurring creative habits)
    personal_history_json TEXT DEFAULT '[]', -- JSON list (max 4 compressed rolling memory bullets)
    active_platforms_json TEXT DEFAULT '[]', -- JSON list of platform_ids this user frequents (~70-80% single-platform locals, ~20-30% cross-platform bridges)
    active_spaces_json TEXT DEFAULT '[]',    -- JSON list of platform-prefixed space_ids this user frequents (enables persistent splinter-space factions)
    UNIQUE(project_id, handle)
);

-- 5. Sparse Personal Relationships (Capped at Top 6 per user_a; weak ties decay)
-- Directed tie from user_a_id (MUST be account_role == 'sim') toward user_b_id (MAY be 'sim',
-- 'human_author', or 'human_burner' so simulated users remember recurring ties with human accounts;
-- MUST enforce user_a_id != user_b_id).
CREATE TABLE user_relationships (
    project_id TEXT NOT NULL REFERENCES projects(id),
    user_a_id TEXT NOT NULL REFERENCES users(id),
    user_b_id TEXT NOT NULL REFERENCES users(id),
    interaction_count INTEGER DEFAULT 1,
    affinity REAL DEFAULT 0.0,            -- -1.0 (hostile) to +1.0 (friendly)
    memory_note TEXT NOT NULL,            -- 1 concise sentence describing dynamic
    last_sim_day INTEGER NOT NULL,
    PRIMARY KEY (project_id, user_a_id, user_b_id)
);

-- 6. World Clock & Tick Audit Log (Supports Atomic Stage-Idempotent Checkpointing & Crash Recovery)
-- Valid last_completed_stage sequences by tick_type (always execute in exact canonical order):
--   * chapter_drop:       'signals' -> 'spawn' -> 'megathread' -> 'wave_1a' -> 'wave_1b' -> 'wave_2a' -> 'wave_2b' -> 'mod_action' -> 'wave_3' -> 'reputation' -> 'aftermath'
--                         (Note: 'mod_action' ALWAYS runs in both Phase 1 and Phase 2; moderation checks are a clean no-op when disabled/Phase 1, and Metric Pass 2 always commits here.)
--   * time_skip:          'time_skip_decay' -> 'time_skip_wave' -> 'aftermath'
--   * human_intervention: 'human_post' -> 'reactive_wave' -> 'aftermath' (if Aftermath is coalesced/deferred, tick commits status='completed' at 'reactive_wave' with metadata_json.aftermath_pending=true; an explicit Consolidate action later executes 'aftermath' directly on the latest pending human_intervention tick, advancing its last_completed_stage to 'aftermath' and clearing all pending flags)
CREATE TABLE simulation_ticks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    tick_type TEXT NOT NULL,              -- 'chapter_drop' | 'time_skip' | 'human_intervention'
    status TEXT DEFAULT 'running',        -- 'running' | 'completed' | 'failed'
    last_completed_stage TEXT DEFAULT '', -- Sole source of truth for stage completion on resume (handles legitimate 0-row stages cleanly)
    start_sim_day INTEGER NOT NULL,       -- Anchored start day (after any days_since_last_chapter_override adjustment)
    sim_day INTEGER NOT NULL,             -- Final tick sim_day (used by aftermath timestamps & end-of-tick clock advancement)
    clock_advanced INTEGER DEFAULT 0,     -- 1 once end-of-tick projects.sim_day advancement has committed (prevents double-advance on resume)
    chapter_num INTEGER,
    metadata_json TEXT DEFAULT '{}',      -- Frozen days_since_last_chapter, cadence_trend, catalysts, drift scores, token/cache stats, aftermath_pending, warnings, error logs
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- 7. Universal Content Nodes (ALL platforms, ALL post/thread/message/fanwork types)
-- Graph & Status Semantics:
--   * Root items ('post', 'thread', 'fanwork', 'author_post') AND standalone quotes ('quote'):
--     parent_id = NULL, root_id = id.
--   * Human accounts ('human_author', 'human_burner') MUST use standard structural node_types
--     validated against the target cartridge's allowed_node_types when posting/replying/quoting in feeds
--     (identified via users.account_role); 'author_post' is the sole exception validated outside
--     allowed_node_types, reserved strictly for standalone top-level official announcements
--     (accepting/requiring payload_json.title whenever the target cartridge's titled_node_types is non-empty,
--     and omitting it when titled_node_types is empty).
--   * Quotes and cross-platform references attach payload_json.quoted_node_id (and quoted_platform_id in Wave 3)
--     using the target cartridge's declarative cross_platform_ref_node_type when cross-platform.
--   * Replies ('reply') set parent_id = replied_node.id and root_id = replied_node.root_id.
--   * Status Locking Rule: status = 'locked' MUST ONLY ever be applied to root nodes (id == root_id);
--     status = 'removed' may be applied to any individual reply or root node.
--   * Reply eligibility MUST verify BOTH target_node.status == 'active' AND root_node.status == 'active'
--     so locking a root thread blocks replies to every nested child node inside it.
--     (Exception: During stage 'mod_action', inserting a 'mod_notice' occurs prior to updating
--     root status to 'locked' and is exempt from the 'locked' reply guard.)
--   * Quote eligibility MUST verify quoted_node.status != 'removed' ('locked' nodes remain readable/quotable).
--   * When status == 'removed', payload_json.body is retained in SQLite for audit/replay, while
--     broker.py and the frontend MUST mask the body (including when rendered as an embedded quoted preview
--     or hydrated receipt snippet) with a removed-content placeholder.
--   * Stage idempotency: `stage` records the producing pipeline stage (e.g., 'megathread', 'wave_1a',
--     'wave_1b', 'wave_2a', 'wave_2b', 'wave_3', 'mod_action', 'time_skip_wave', 'human_post', 'reactive_wave').
--     Each node-generating stage commits all its nodes (inserting root/parent nodes before child replies
--     to satisfy PRAGMA foreign_keys = ON), any in-stage metric pass updates, AND
--     simulation_ticks.last_completed_stage atomically in a single SQLite transaction so crash recovery
--     never skips a partially written stage, skips a metric pass, or duplicates nodes. Any defensive cleanup
--     of orphaned post-checkpoint rows MUST delete child nodes (parent_id IS NOT NULL, deepest-first /
--     iteratively) before root nodes (parent_id IS NULL) to satisfy PRAGMA foreign_keys = ON.
CREATE TABLE content_nodes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    platform_id TEXT NOT NULL,            -- e.g. 'pwitter', 'veddit', future cartridges
    space_id TEXT NOT NULL,               -- Must match an existing platform-prefixed spaces.space_id
    parent_id TEXT REFERENCES content_nodes(id), -- NULL for root items & standalone quotes; non-NULL for replies
    root_id TEXT REFERENCES content_nodes(id),   -- Fast thread lookup (equals id for root/quote items)
    node_type TEXT NOT NULL,              -- 'post' | 'thread' | 'reply' | 'quote' | 'chat_msg' | 'fanwork' | 'author_post' | 'mod_notice'
    author_id TEXT NOT NULL REFERENCES users(id),
    tick_id TEXT NOT NULL REFERENCES simulation_ticks(id),
    stage TEXT NOT NULL,                  -- Pipeline stage for crash-safe atomic idempotent recovery
    sim_day INTEGER NOT NULL,
    sim_timestamp TEXT NOT NULL,          -- Display timestamp (supports intra-tick progression across hours/days)
    payload_json TEXT NOT NULL,           -- JSON: { title?, body, media_desc?, tags?, quoted_node_id?, quoted_platform_id?, is_megathread? }
    metrics_json TEXT NOT NULL,           -- JSON: { likes, dislikes?, reposts?, quotes_count?, views, replies_count }
    status TEXT DEFAULT 'active',         -- 'active' | 'locked' (root-only; readable/quotable, no new replies) | 'removed' (body masked)
    FOREIGN KEY (project_id, space_id) REFERENCES spaces(project_id, space_id)
);
CREATE INDEX idx_content_nodes_tick_stage ON content_nodes(tick_id, stage);
CREATE INDEX idx_content_nodes_root ON content_nodes(project_id, root_id);
CREATE INDEX idx_content_nodes_author_day ON content_nodes(project_id, author_id, sim_day DESC);

-- 8. Living Cultural State (Compact rolling state per project; ~450-600 words with per-field slot caps)
-- Seeded with an empty valid JSON skeleton on project creation (validated by core/models.py) so Chapter 1
-- cold-start reads never hit NULL.
CREATE TABLE zeitgeist_state (
    project_id TEXT PRIMARY KEY REFERENCES projects(id),
    updated_sim_day INTEGER NOT NULL,
    state_json TEXT NOT NULL              -- JSON: demographic_balance, dominant_vibe, active_memes_with_age
                                          -- (structured list of { id, phrase, origin_chapter, age_ticks }; exact emergent
                                          -- phrasing/nicknames preserved verbatim; Python deterministically increments
                                          -- age_ticks prior to Aftermath Call A and applies Call A's retire_ids/new_memes
                                          -- deltas so IDs, verbatim phrases, and age_ticks are never corrupted or reset),
                                          -- fault_lines, fanon_myths, author_perception, known_figures (Phase 2; stays []
                                          -- in Phase 1), platform_splits, iconic_moments (capped ~6-8 hall-of-fame/infamy
                                          -- posts storing validated node_id, author_handle, chapter_num, and 1-line note),
                                          -- active_predictions (capped ~6-8 unresolved bold claims/bets storing validated
                                          -- node_id, author_handle, chapter_num, and 1-line claim; retained across long
                                          -- arcs until canon confirms or debunks them; broker.py hydrates original verbatim
                                          -- snippets by node_id from SQLite, filtering to chapter_num <= last_chapter_read
                                          -- for 'behind' users)
);

-- 9. Collective History Chronicle (Append-only closed eras; 1-2 sentences each)
CREATE TABLE fandom_eras (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    era_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    chapter_range TEXT NOT NULL,
    sim_day_range TEXT NOT NULL,
    summary TEXT NOT NULL                 -- Concise historical tombstone for nostalgia/backlash continuity
);
```

---

## 5. The Universal "3-Layer Soul" User Model

To prevent one-dimensional caricatures while working identically across every platform, every simulated user (`account_role == 'sim'`) operates on three layers:

### Layer 1: Stable Bones (Rarely Changes)
- **`identity_anchor`:** One concise freeform sentence capturing age bracket, background, baseline internet habits, and **asymmetric interpretive priors / blind spots** (what kinds of storytelling choices, tonal flaws, or character actions this reader instinctively excuses vs. refuses to forgive—countering single-model consensus gravity toward uniform "fair-minded critic" takes) without rigid checkboxes. For a small random subset (~15–20%) of spawned users, this (or `current_lenses`) may also include an abstract recurring output habit (e.g., expressing reactions through visual fanwork concepts, long-form structural breakdowns, or transformative alternate-angle riffs) without introducing rigid role enums.
- **`style_fingerprint`:** One concise abstract descriptor generated dynamically at spawn across **orthogonal structural writing axes**—casing habit, punctuation density, sentence rhythm/fragmentation, and paragraphing preference (**never** hardcoded catchphrases or slang). Prevents dozens of users from converging onto a single uniform "LLM accent."
- **`temperament` (4 continuous floats, `0.0–1.0`):**
  - `stubbornness`: Propensity to double down and rationalize vs. update opinions when contradicted.
  - `friction`: Propensity toward debate, sarcasm, pettiness, or provocation vs. warmth/conflict-avoidance.
  - `irony_shield`: Propensity to communicate through detached humor, exaggeration, or ironic framing vs. direct sincerity.
  - `effort`: Propensity for brief low-effort remarks vs. structured multi-paragraph responses.

### Layer 2: Mutable Flesh (Evolves Non-Linearly)
- **`reading_state`:**
  - `status`: `"caught_up" | "behind" | "dropped_lurking" | "osmosis_only"`
  - `last_chapter_read`: Integer (`0` for `osmosis_only`, `0..N-1` for `behind` where `0` denotes newly intending to read prior to reaching checkpoint `K`, `1..N` for `dropped_lurking` allowing readers to drop immediately after reading any chapter including `N` or Chapter `1`, `N` for `caught_up`).
  - `attention`: Float (`0.0–1.0`) guiding how closely or casually the LLM engages with verbatim text (casual surface impression vs. meticulous detail retention).
- **`current_lenses`:** `0–3` freeform strings describing current personal focus (attachments, selective-empathy biases, grievances, indifference, technical focus, recurring creative habits, or pure casual browsing). Empty or non-character-focused lists are explicitly valid.
- **`personal_history`:** Hard-capped at 4 rolling short bullets tracking how this user got to their current stance.
- **`active_platforms_json` & `active_spaces_json`:** Platform IDs and platform-prefixed `space_id`s this user frequents (~70–80% spawned as single-platform locals to cultivate distinct rival site cultures, ~20–30% as cross-platform bridges; `active_spaces_json` seeded from default spaces of their assigned platform(s) and mutated as users join or migrate into splinter spaces).

### Layer 3: Situational Masks, Length Bands, Tenure, Self-Memory, Focus Mode & "Mask-Slip" (Fluidity Engine)
Immediately before generation, `agents/broker.py` computes a **Momentary Register** and **Memory Context** for that single post:
1. **Platform Code-Switching:** Adjusts effective `effort` and `irony_shield` using the target `PlatformCartridge`'s `temperament_modifiers`, and injects the target space's `local_culture_note` from `spaces`.
2. **Stochastic Mask-Slip Roll:**
   - Default (~85%): Baseline effective temperament.
   - Rare Unmasked Shift (~10%, boosted if current chapter/thread directly intersects `current_lenses`): Injects an abstract stage direction instructing the agent to momentarily lower its usual shield/detachment for one candid, half-serious, or unexpectedly thorough response while staying in character.
   - Low-Effort Drive-By (~5%): Even high-effort users occasionally leave an ultra-brief, tired, or offhand remark.
3. **Python-Rolled Concrete Length Band (Anti-Essay Enforcement):**
   - Because LLMs poorly calibrate length from raw floats alone, `broker.py` deterministically rolls an explicit structural length band from `(effective_effort, PlatformCartridge, mask_slip)`:
     - `fragment` (ultra-brief reaction, single line or fragment), `brief` (1–2 casual sentences), `standard` (1 compact paragraph), or `deep` (structured multi-paragraph response, gated to higher effective `effort` / appropriate platforms).
4. **Momentary Engagement Focus Roll (Anti-Over-Analysis):**
   - Stochastically selects an abstract engagement posture weighted by effective `effort`, `attention`, and `current_lenses` (never hardcoded clichés): e.g., brief visceral reaction, hyper-narrow fixation on one minor element/line, tangential/non-plot interpersonal or character-dynamic fixation, broader plot/craft speculation, creative/transformative riffing, or social/pacing/meta chatter. Prevents verbatim-cached agents from collapsing into uniform literary analysis or plot-only book-club commentary.
   - Frames `zeitgeist_state.fanon_myths` as widely repeated community consensus that lower-`attention` or socially driven users may casually lean into or exaggerate, even when verbatim text is more nuanced.
5. **Tenure, Receipts, Era & Cross-Tick Self-Consistency Framing:**
   - Surfaces `joined_chapter` and `joined_sim_day` relative to the current chapter (e.g., long-term reader following chapter-by-chapter vs. recent binger who arrived late).
   - Injects `zeitgeist_state` directly, including both `iconic_moments` (~6–8 hall-of-fame/infamy posts) and `active_predictions` (~6–8 unresolved long-arc bets/receipts; **no RAG or search layer**). `broker.py` deterministically hydrates compact verbatim original snippets for those `node_id`s directly from SQLite (masking if `status == 'removed'`) so receipts never degrade into recursive LLM paraphrases over long runs. **Knowledge-Wall Receipt & Zeitgeist Guard for `behind` Users:** For `behind` users (`last_chapter_read < N`), `broker.py` strictly filters hydrated `iconic_moments` and `active_predictions` to `chapter_num <= last_chapter_read` and withholds unfiltered later-arc `zeitgeist_state` plot context (`dominant_vibe`, `fault_lines`, `fanon_myths`, `active_memes_with_age` originating after `last_chapter_read`) unless the user rolled an explicit `outsider_bleed_rate` exposure (whereas `osmosis_only` and `dropped_lurking` users receive full ambient `zeitgeist_state` osmosis as intended).
   - (Phase 2) Injects compact `fandom_eras` tombstones (eras overlapping or following `joined_chapter` are framed as lived experience; earlier eras are framed as second-hand community history; for `behind` users, filtered to eras ending at or before `last_chapter_read`).
   - **Cross-Tick & Intra-Tick Personal Self-Memory (Pure SQLite, Zero RAG):**
     - **Cross-Tick:** For every participating `sim` user, `broker.py` queries their last 2–3 `content_nodes` from prior ticks (`idx_content_nodes_author_day`, truncated to compact snippets, **strictly excluding `payload_json.is_megathread == true` and `node_type == 'mod_notice'`**) so recurring regulars organically remember their own past takes, predictions, and grudges across chapters even when not selected for full Aftermath mutation.
     - **Intra-Tick:** Whenever an agent posts again in Wave 2a, Wave 2b, or Wave 3, `broker.py` also injects that user's own earlier `content_nodes` from the current tick (likewise excluding `is_megathread` and `mod_notice`) so agents stay self-consistent across waves.

### Non-Linear Evolution (Event-Driven, Not Linear)
During the batched Aftermath step, participating and impacted `sim` users undergo narrative mutation:
- Outcomes interact with `stubbornness`: low stubbornness shifts `current_lenses` organically; high stubbornness causes doubling-down, goal-post shifting, fixation spirals, or spite-driven pivots.
- `reputation_score` decays slightly every tick and rises deterministically with engagement after Wave 3 Pass 2 metrics (excluding automated `is_megathread` and `mod_notice` nodes so space mods do not artificially farm reputation); (Phase 2) the top 3–5 `sim` users automatically populate `zeitgeist_state.known_figures` (creating zero-cost asymmetric micro-celebrity awareness across the whole fandom).

---

## 6. Platform Cartridge Architecture

Every social platform is a stateless Python module implementing `PlatformCartridge` in `backend/platforms/base.py`. All platform differences are declared here so `/core` and `/agents` remain 100% platform-agnostic. At project initialization, `default_spaces` seeds initial platform-prefixed rows in the `spaces` table (normalizing `{slug}` deterministically from `projects.title`); any dynamically spawned splinter spaces are persisted in `spaces` (normalizing and deduplicating `{suffix}` against existing `spaces.space_id` for that project).

```python
class PlatformCartridge(Protocol):
    platform_id: str                       # e.g., "pwitter", "veddit"
    display_name: str
    topology: str                          # "quote_graph" | "nested_tree" | "flat_stream" | "media_comments"
    default_spaces: list[dict]             # Templates seeded into `spaces` on project creation:
                                           # [{"space_id_template": "veddit:v/{slug}", "display_name_template": "v/{slug}"}]
    allowed_node_types: list[str]          # Autonomous `sim` generation & standard human node types, e.g., ["post", "reply", "quote", "fanwork"]
                                           # (Note: 'author_post' and 'mod_notice' are official-announcement/mod-only node types outside this list)
    titled_node_types: list[str]           # Node types requiring/allowing payload_json.title (e.g., ["thread", "fanwork"] for veddit, [] for pwitter;
                                           # 'author_post' inherits title requirement iff titled_node_types is non-empty)
    wave_action_weights: dict              # Per-wave probabilities over allowed_node_types (wave_1a, wave_1b, wave_2a, wave_2b, wave_3,
                                           # time_skip_wave, reactive_wave)
    temperament_modifiers: dict            # e.g., {"effort_delta": -0.25, "irony_delta": +0.15}
    metric_capabilities: dict              # e.g., {"supports_dislikes": bool, "supports_reposts": bool, "supports_quotes": bool,
                                           #        "virality_exponent": float, "engagement_multiplier": float}
    replies_count_mode: str                # "direct" (immediate children) | "subtree" (all descendants on root threads, direct on child replies)
    feed_ranking_strategy: str             # "affinity_plus_breach" | "upvote_plus_controversy" | "chronological"
    spawns_chapter_megathread: bool        # Whether chapter_drop opens a centralized discussion root thread per eligible active space
    megathread_min_visibility: float       # Minimum project visibility (0.0-1.0) required before spawning a dedicated chapter megathread
    megathread_title_template: str         # e.g., "[Discussion] Chapter {chapter_num}: {title}" or ""
    megathread_reply_share: float          # Fraction (0.0-1.0) of Wave 1 reactions routed as replies into the megathread (when spawned)
    supports_splinter_spaces: bool         # Whether high-friction catalysts can spawn new rows in `spaces`
    splinter_naming_template: str          # Platform-prefixed ID + display template, e.g., "veddit:v/{slug}_{suffix}" or ""
    supports_moderation: bool              # Whether space mods can lock/remove high-friction threads
    mod_trigger_threshold: dict            # e.g., {"min_replies": 5, "min_friction": 0.75} (evaluated in dynamics.py)
    cross_platform_reference_support: bool # Whether Wave 3 posts can quote/reference nodes from other platforms (activated in Phase 2)
    cross_platform_ref_node_type: str | None # Declarative node_type carrying cross-platform quoted_node_id (e.g. "quote", "thread", or None)
    outsider_bleed_rate: float             # Probability of pulling in osmosis/uninformed users (and minor spoiler bleed for behind users)
    attention_window_size: int             # How many recent/sibling nodes a replier sees alongside the mandatory root + ancestor chain
    format_constraints: str                # Abstract structural/length/formatting prompt contract
    culture_physics: str                   # Abstract behavioral norms of this medium (NO cliché examples)
```

### Phase 1 Cartridges
1. **`pwitter.py` (`quote_graph`):** Short-form, fast-paced posts in `pwitter:global`, `allowed_node_types = ["post", "reply", "quote", "fanwork"]`, `titled_node_types = []`, standalone quote-posts (`parent_id = NULL`, `quoted_node_id` set) that pull takes across subcultures, rapid ratio dynamics, `replies_count_mode = "direct"`, `feed_ranking_strategy = "affinity_plus_breach"`, `spawns_chapter_megathread = False`, `megathread_min_visibility = 0.0`, `megathread_reply_share = 0.0`, `supports_reposts = True`, `supports_quotes = True` (tracks explicit `quotes_count` in `metrics_json` to surface authentic quote-to-like ratios), `supports_dislikes = False`, `supports_splinter_spaces = False`, `supports_moderation = False`, `cross_platform_reference_support = True`, `cross_platform_ref_node_type = "quote"` (Wave 3 cross-platform quote routing activated in Phase 2), lower average effort modifier.
2. **`veddit.py` (`nested_tree`):** Titled threads and standalone fanworks (`allowed_node_types = ["thread", "reply", "fanwork"]`, `titled_node_types = ["thread", "fanwork"]`; `cross_platform_reference_support = True`, `cross_platform_ref_node_type = "thread"`, where Phase 2 Wave 3 cross-platform references attach `quoted_node_id` + `quoted_platform_id` onto root `thread` nodes) inside named spaces (`veddit:v/<story_slug>`), `replies_count_mode = "subtree"`, `spawns_chapter_megathread = True`, `megathread_min_visibility = 0.20` (so `obscure` Chapter 1 works organically start with sparse standalone posts before earning a dedicated discussion megathread once visibility builds), `megathread_title_template = "[Discussion] Chapter {chapter_num}: {title}"`, `megathread_reply_share = 0.70` (when a megathread is spawned, funneling most immediate `caught_up` chapter reactions into the pinned discussion thread while leaving ~30% as standalone theory/rant/fanwork threads), `supports_splinter_spaces = True` (`veddit:v/{slug}_{suffix}`), `supports_moderation = True`, nested comment chains, voting polarity (`supports_dislikes = True`, `supports_reposts = False`, `supports_quotes = False`; stores raw `likes` and `dislikes` in `metrics_json` and renders net score `likes - dislikes`, which may be negative), `feed_ranking_strategy = "upvote_plus_controversy"`, higher average effort modifier.

*(Future Cartridges—e.g., real-time multi-message chat rooms, long-form creator videos + comment sections, visual/short-form feeds—plug directly into `platforms/registry.py` with zero changes to `/core`, `/agents`, or SQLite.)*

---

## 7. Simulation & World Clock Pipeline

All simulation activity flows through one unified **Tick Orchestrator** (`backend/core/engine.py`). Every tick writes stage checkpoints (`last_completed_stage`) to `simulation_ticks`. Stage execution MUST be **atomic and idempotent on crash recovery**:
- For every node-generating stage, gather all async agent outputs in memory, compute any in-stage metric pass updates in Python, then insert all nodes (**always inserting root/parent nodes before child replies within the same transaction to satisfy `PRAGMA foreign_keys = ON`**), persist those metric updates, **and** update `simulation_ticks.last_completed_stage` inside **one atomic SQLite transaction**.
- On resume, treat `simulation_ticks.last_completed_stage` as the **sole source of truth** for stage completion (so legitimate 0-row stages—skipped `wave_1a`, unspawned `megathread`, or no-op `mod_action`—are never misclassified as incomplete and re-run). Use `(tick_id, stage)` strictly for defensive cleanup of any orphaned rows belonging to stages strictly *after* `last_completed_stage` (**deleting child nodes `parent_id IS NOT NULL` deepest-first / iteratively before root nodes `parent_id IS NULL`** so `PRAGMA foreign_keys = ON` is never violated).
- Anchor `simulation_ticks.start_sim_day` and final `simulation_ticks.sim_day` once at tick creation (computing any `days_since_last_chapter_override` adjustment onto `simulation_ticks.start_sim_day` without mutating `projects.sim_day` prior to committing `'signals'`), compute and freeze `days_since_last_chapter` (against the *previous* chapter's `published_sim_day`, prior to overwriting `projects.last_chapter_sim_day`) inside `simulation_ticks.metadata_json`, and guard end-of-tick `projects.sim_day` advancement at tick completion with `simulation_ticks.clock_advanced` so a resumed or abandoned tick never double-advances or prematurely jumps the clock.
- Per-agent generation calls use isolated retry/skip error handling—including graceful skipping on provider safety refusals or malformed outputs—so a transient rate limit, refusal, or parse error never corrupts a tick.

### World Clock Rule (`chapter_drop`)
- Optionally accepts `days_since_last_chapter_override` (default `None`): when provided on `chapter_num > 1`, computes `start_sim_day = max(projects.sim_day, projects.last_chapter_sim_day + days_since_last_chapter_override)` onto `simulation_ticks.start_sim_day` (preventing backwards time travel if a `time_skip` already pushed `projects.sim_day` further). `projects.sim_day = start_sim_day` commits **atomically inside stage `'signals'`** alongside inserting the chapter into `chapters` (with `published_sim_day = start_sim_day`) and updating `projects.last_chapter_num` / `last_chapter_sim_day`, so a pre-publication crash leaves `projects.sim_day` untouched while a published chapter accurately establishes `start_sim_day`.
- Otherwise anchors `start_sim_day` and `chapters.published_sim_day` at the project's current `sim_day` (supporting intentional same-day multi-chapter drops when `advance_clock=False` is requested; default `advance_clock=True`).
- Within the tick:
  - When `advance_clock=True` (default), `simulation_ticks.sim_day = start_sim_day + 1` (a realistic 24–36 hour release cycle that also supports exact daily serial cadences via `days_since_last_chapter_override = 1` without clamping), and `content_nodes.sim_day` / `sim_timestamp` progress naturally across Wave 1a/1b (`start_sim_day`, initial hours), Wave 2a/2b (`start_sim_day` into `start_sim_day + 1`), and Wave 3 (`start_sim_day + 1`). `aftermath` stamps `zeitgeist_state.updated_sim_day`, `user_relationships.last_sim_day`, and splinter `spaces.created_sim_day` using `simulation_ticks.sim_day`. Upon tick completion (if `clock_advanced == 0`), `projects.sim_day` advances to `simulation_ticks.sim_day` (`start_sim_day + 1`) and sets `clock_advanced = 1`.
  - When `advance_clock=False` (same-day multi-drop mode), `simulation_ticks.sim_day = start_sim_day`, all Wave 1–3 `content_nodes.sim_day` values remain pinned to `start_sim_day` with compressed intra-day `sim_timestamp` progression anchored immediately **after** the latest existing `sim_timestamp` on `start_sim_day` (preventing chronological interleaving across multiple same-day chapter drops), `projects.sim_day` remains on `start_sim_day`, and `clock_advanced` is set to `1`—ensuring subsequent same-day chapters never land chronologically before a prior chapter's Wave 2/3 nodes.

### A. Story Release Tick (`tick_type = "chapter_drop"`)
1. **Store Raw Text & Extract Signals (`signals.py`; `last_completed_stage = 'signals'`):**
   - Compute and freeze `days_since_last_chapter` (from `start_sim_day - prior_chapter.published_sim_day`, or `0` for Chapter 1) and a compact 1-line deterministic **cadence & author-presence trend** (from the last 3–5 chapters' word-count trajectory, release intervals, and recent `human_author` node count) into `simulation_ticks.metadata_json`.
   - Run 1 lightweight structured LLM call on the new chapter (including `projects.fandom_context` if `work_type == 'fanfiction'`) to extract abstract **Story Signals** (tone maturity, hook categories, volatility/controversy potential, pacing tempo) and compute a **Drift Score** against `projects.historical_signals_json` (smooth continuation vs. sharp pivot; for Chapter 1 where `historical_signals_json` is empty, initialize baseline `drift_score = 0.0`).
   - Atomically persist full verbatim `raw_text`, computed `word_count`, and extracted `signals_json` to `chapters` (`published_sim_day = start_sim_day`), update `projects.sim_day = start_sim_day`, `projects.last_chapter_num`, `projects.last_chapter_sim_day = start_sim_day`, and `projects.historical_signals_json`, and set `last_completed_stage = 'signals'`.
2. **Update Dynamics, Manage Cast Cap, Churn Reading States & Spawn Cohort (`dynamics.py` + `spawner.py`; `last_completed_stage = 'spawn'`):**
   - Compute deterministic/stochastic updates to `visibility`, `stickiness`, `volatility`, `mood_inertia`, silent-majority chapter metrics (which may intentionally diverge from vocal sentiment), and roll for optional Catalyst Events.
   - **Active Cast Soft Budget, Platform Siloing, Diversity Guardrails & Dormant Re-Awakening:** Maintain a healthy non-dormant `sim` cast cap (e.g., 30–70 active regulars, independent of `active_reader_est` which represents the wider silent readership). Spawn new users (if influx > 0) weighted by **current Story Signals** (plus `fandom_context` if fanfiction) + ~15% wildcard diversity, assigning ~70–80% as single-platform locals and ~20–30% as multi-platform bridge users in `active_platforms_json` (seeding `active_spaces_json` from the default spaces of their assigned platform(s) so rival site cultures genuinely diverge). Pass existing active `handle`s and a compact sample of existing `style_fingerprint`s into `spawner.py` with orthogonal mechanical axes (casing, punctuation density, sentence rhythm/fragmentation, paragraphing), asymmetric interpretive priors / blind spots in `identity_anchor` / `current_lenses`, and abstract handle-structure diversity constraints to prevent handle/voice homogenization across dozens of ticks; allow ~15–20% of spawned users to carry an abstract recurring output habit (e.g., visual fanwork concepts, long-form structural breakdowns, transformative riffs) that gently biases their `wave_action_weights`. Rotate low-activity/churned `sim` users to `is_dormant = 1` (strictly filtering to `account_role == 'sim'`, never touching `human_author`, `human_burner`, or `system` accounts; if a user holding space moderation status rotates to `is_dormant = 1`, clear their `is_mod_spaces_json` so moderation assignment immediately promotes an active replacement) so recurring regulars form genuine ties while fresh voices still enter. Additionally, roll a small probabilistic **dormant re-awakening** (`is_dormant = 1 -> 0`, boosted during high-`volatility` drops, Catalyst spikes, or post-hiatus chapter returns) so inactive earlier readers can organically resurface with intact tenure and `personal_history`.
   - **Visibility-Scaled Per-Tick Participation Budget:** Scale the actual number of participating Wave 1–3 agents directly from `visibility`, `volatility`, and current active cast size—allowing genuinely sparse, quiet ticks (e.g., 1–5 total posts/replies across platforms) for `obscure` beginnings or quiet slumps rather than forcing large crowds onto low-visibility works.
   - *(Phase 2 — Moderation Assignment):* On platforms with `supports_moderation == True`, ensure each active row in `spaces` has 1–2 early/high-reputation **non-dormant (`is_dormant == 0`)** `sim` users (from that space's `active_spaces_json`) assigned in `is_mod_spaces_json` (replacing any mod who rotated dormant). *(In Phase 1, `'system'` authors automated megathreads and `is_mod_spaces_json` remains inactive.)*
   - **Probabilistic `reading_state` Lifecycle & Checkpoint-Bucketed Catch-Up:**
     - Run lightweight bidirectional stochastic `reading_state` transitions across active existing `sim` users driven by `drift_score`, `stickiness`, `volatility`, `days_since_last_chapter`, and `activity_drive`:
       - **Fall-off / Churn:** Some `caught_up` users naturally fall `behind` (retaining `last_chapter_read = N - 1`) or switch to `dropped_lurking` (retaining their `last_chapter_read >= 1`, especially after high-drift pivots or long hiatuses).
       - **Onboarding:** A small trickle of `osmosis_only` users begin reading (`status -> "behind"`, advancing onto checkpoint `K` when `N > 1`, or `caught_up` on `N == 1`).
       - **Binge Catch-Up & Comebacks (Prevents One-Way Veteran Decay):** A probabilistic subset of `behind` users binge-catch all the way up (`status -> "caught_up"`, `last_chapter_read = N`, weighted by `stickiness`, `activity_drive`, and proximity `N - last_chapter_read`), and during high-`volatility` chapters or Catalyst spikes, a small subset of `dropped_lurking` users may return (`status -> "behind"` at checkpoint `K` when `N > 1` or `"caught_up"` at `N`).
     - Deterministically update `last_chapter_read = N` for every existing `sim` user who remains or transitions to `status == "caught_up"` on Chapter `N` so their `reading_state` never desyncs behind `N`.
     - Strictly when `N > 1`, select at most **1 shared checkpoint chapter `K` (`1 <= K < N`)** for this tick and advance a subset of remaining `"behind"` users whose `last_chapter_read <= K` *forward* onto `K` (never backwards, and never exposing chapters `> last_chapter_read`) so verbatim prefixes can be shared efficiently without cache-busting per user. (When `N == 1`, checkpoint `K` is `None`.)
     - Initialize `reading_state` deterministically for newly spawned users in this tick: on Chapter 1, primarily `caught_up` (`last_chapter_read = 1`) with a small `osmosis_only` (`last_chapter_read = 0`) trickle; on Chapter `N > 1`, a weighted mix of `caught_up` (`last_chapter_read = N`), `behind` (`last_chapter_read = K` if checkpoint `K` is active, else `1..N-1`), and `osmosis_only` (`last_chapter_read = 0`).
3. **Warm the Verbatim Story Cache (`llm_router.py`):**
   - Assemble the full raw verbatim story up to Chapter `N`, retaining any `<AUTHOR_NOTE>` verbatim inside **every** historical chapter that included one (as well as the newly released chapter), and prepending `<CANON_FANDOM_CONTEXT>` whenever `work_type == 'fanfiction'` and `fandom_context` is non-empty:
     ```xml
     <CANON_FANDOM_CONTEXT>
       ...optional fandom_context if work_type == 'fanfiction'...
     </CANON_FANDOM_CONTEXT>
     <PREVIOUSLY_PUBLISHED_CHAPTERS>
       <CHAPTER num="1">
         ...verbatim...
         <AUTHOR_NOTE>...optional verbatim author_note if present...</AUTHOR_NOTE>
       </CHAPTER>
       ...
       <CHAPTER num="N-1">
         ...verbatim...
         <AUTHOR_NOTE>...optional verbatim author_note if present...</AUTHOR_NOTE>
       </CHAPTER>
     </PREVIOUSLY_PUBLISHED_CHAPTERS>
     <NEWLY_RELEASED_CHAPTER num="N">
       ...verbatim...
       <AUTHOR_NOTE>...optional verbatim author_note if present...</AUTHOR_NOTE>
     </NEWLY_RELEASED_CHAPTER>
     ```
   - **Min-Threshold Fallback, Cache Lifecycle (TTL/Eviction), Checkpoint & Call-Budget Guardrails, Context-Limit Telemetry:**
     - If total verbatim tokens meet or exceed the configured `CACHE_STORY_MODEL`'s minimum explicit cache threshold, create **one** explicit API Context Cache (`story_cache_id`) with a short TTL (e.g., 15–30 minutes). If below the threshold (e.g., short Chapter 1), seamlessly pass the exact same verbatim XML prefix uncached/implicitly-cached without error.
     - Explicitly delete/evict `story_cache_id` (and any ephemeral checkpoint caches) in a `finally` cleanup block upon tick completion to avoid lingering hourly cache-storage fees; any later `human_intervention` or `time_skip` requiring verbatim canon lazily re-warms a short-TTL cache on demand.
     - **Long-Story `behind` Checkpoint Cost Guardrail:** Once `tokens(chapters[:K])` meets or exceeds the explicit cache threshold, cap verbatim `behind` reads to **at most 1 active shared checkpoint bucket `K` per tick** and require **`>= 2` participating `behind` users at `last_chapter_read == K`** to warm that ephemeral checkpoint cache (avoiding separate uncached 100k+ token passes for isolated single users; if only 1 participating `behind` user lands at `K` above the cache threshold, that user participates strictly story-detached or remains silent for that tick).
     - **Per-Tick Cached-Call Cost Guardrail:** Enforce a configurable `MAX_CACHED_CALLS_PER_TICK` cap in `engine.py`/`llm_router.py` so high-visibility late-story chapters never trigger runaway cached-token spend; if a tick approaches the cap during Wave 2, overflow low-attention peer replies gracefully route story-detached to `DISCOURSE_MODEL`.
     - Track total verbatim token count against `CACHE_STORY_MODEL`'s hard context limit and log clear telemetry warnings in `simulation_ticks.metadata_json` if approaching capacity—**never** silently summarize or drop chapters.
4. **Wave 1 — Staggered Initial Reactions (Verbatim Story Attached; `sim_timestamp` = initial hours on `start_sim_day`):**
   - **Chapter Megathread Seeding (Cartridge- & Visibility-Driven; `stage = 'megathread'`):** For every active platform where `spawns_chapter_megathread == True` AND `project.visibility >= megathread_min_visibility`, deterministically insert one root `thread` node (`payload_json.is_megathread = true`) in **each active space** in `spaces` that has active participants in `active_spaces_json` (the default space in Phase 1; default + active splinter spaces in Phase 2) using `megathread_title_template`, authored by the project's `'system'` utility user (Phase 1) or an active non-dormant assigned space mod in `is_mod_spaces_json` when present, falling back to `'system'` if none is active (Phase 2).
   - Select active `sim` cohort across platforms and spaces (respecting `active_spaces_json` and bounded by the visibility-scaled participation budget), scaling the newcomer/drive-by share loosely with `visibility` (e.g., ~10–15% drive-bys at `obscure` for a tight-knit regular feel, ~20–30% at mid-scale, up to ~35–40% at `breakout` for a noisier crowd).
   - Surface compact **Release Metadata** via `broker.py`: frozen `days_since_last_chapter` (explicitly noting same-day multi-chapter releases when `days_since_last_chapter == 0` and `chapter_num > 1`), relative chapter `word_count` delta vs. rolling average, the 1-line multi-chapter cadence & author-presence trend from `simulation_ticks.metadata_json`, and whether an Author's Note was attached.
   - **Hard Knowledge Wall Enforcement per `reading_state`:**
     - `caught_up`: Attach `story_cache_id` (or full verbatim prefix through Chapter `N`). *(Optional Anti-Encyclopedic Skim Slice: When `N > 1`, a small fraction of low-`attention` (`< 0.30`) `caught_up` users across `wave_1b` and `wave_2a` may receive verbatim `<NEWLY_RELEASED_CHAPTER>` alone without `<PREVIOUSLY_PUBLISHED_CHAPTERS>` so casual readers organically forget or misremember minor earlier-chapter details instead of leaking encyclopedic recall.)*
     - `behind`: **Strictly** only users whose `last_chapter_read == K` (when `N > 1` and the Step 3 checkpoint guardrail is satisfied) receive exact verbatim `chapters[:K]` (`1 <= K < N`), never Chapter `N`. `behind` users with `last_chapter_read != K` (including `0`) or excluded by the single-user large-cache guardrail MUST NEVER receive `chapters[:K]` (they either remain silent this tick or participate strictly story-detached in general/meta threads).
     - `dropped_lurking`: Receive **no** new chapter text (story-detached, relying strictly on `personal_history`, cross-tick self-memory, `zeitgeist_state`, and visible peer discourse; eligible for `DISCOURSE_MODEL` routing).
     - `osmosis_only`: Receive **no** chapter text (story-detached; eligible for `DISCOURSE_MODEL` routing).
   - **Knowledge-Wall-Safe Megathread Routing:** On platforms where a chapter megathread was spawned in the user's target space in this tick, route `megathread_reply_share` of **`caught_up`** Wave 1 participants in that space to post top-level `reply` nodes into that space's megathread, and the remaining `1 - megathread_reply_share` to post standalone root `thread` or `fanwork` nodes (according to `wave_action_weights`, respecting `titled_node_types`). Non-`caught_up` Wave 1 participants (`behind`, `dropped_lurking`, `osmosis_only`) MUST NOT be routed into Chapter `N`'s megathread (they post standalone/meta nodes only). When no megathread was spawned, participants post standalone nodes per `wave_action_weights`.
   - Every generated node emits 1–3 emergent lowercase topic tags in `payload_json.tags` (in addition to `body`, optional `title` per `titled_node_types`, and optional `media_desc` for `fanwork`).
   - **Staggered Sub-Waves (Prevents Parallel Clone Takes):**
     - **Stage `wave_1a` (~25–30% fast/eager readers; skipped cleanly as a no-op stage if visibility-scaled Wave 1 count <= 2):** Run parallel async single-agent calls hitting the shared warm cache (with per-agent `temperature` jitter weighted by `irony_shield`/low `effort` and Python-rolled length bands) to generate initial independent reactions, then commit atomically.
     - **Stage `wave_1b` (remaining Wave 1 cohort):** Run parallel async single-agent calls hitting the same warm cache:
       - Pass a compact snippet of `wave_1a` standalone posts/titles **and** `wave_1a` top-level megathread replies **strictly to `caught_up` Wave 1b participants**—plus a tiny 3–5 item list of overused opening phrases observed in `wave_1a` as a soft anti-repetition hint—so agents naturally branch onto under-discussed moments, join the megathread without duplicating existing top-level comments, post early `fanwork` nodes, or contrast with initial takes.
       - Non-`caught_up` Wave 1b participants (`behind`, `dropped_lurking`, `osmosis_only`) MUST NOT receive Chapter `N` `wave_1a` snippets (preserving hard knowledge walls until controlled `outsider_bleed_rate` exposure in Wave 2).
     - Run **Metric Pass 1 (`dynamics.py`)** on all Wave 1 (`megathread`, `wave_1a`, `wave_1b`) nodes—assigning modest initial baseline `views`/`likes`/`dislikes` from `visibility`, `author_reputation`, and cartridge multipliers (avoiding arbitrary pre-discourse virality)—and commit Wave 1b nodes, Pass 1 metrics, and `last_completed_stage = 'wave_1b'` **atomically in one SQLite transaction**.
     - *(Optional multi-user batching is available only as an explicit low-budget setting for minor background filler.)*
5. **Wave 2 — Peer-to-Peer Discourse & Ping-Pong Replies (`sim_timestamp` = later `start_sim_day` into `start_sim_day + 1`, or intra-day if `advance_clock=False`):**
   - **Canon-Safe Cache Attachment Rule (Prevents Chapter Amnesia & Book-Club Gravity):**
     - `caught_up` users replying to chapter-reactive threads **retain `story_cache_id` attached** (routing strictly to `CACHE_STORY_MODEL`, bounded by `MAX_CACHED_CALLS_PER_TICK`), while prompt framing places the target post/thread at the end and instructs the agent to respond *strictly to the peer's claim/tone rather than re-summarizing or reviewing the chapter*.
     - Story text is **detached** (and calls may route to `DISCOURSE_MODEL`) for `osmosis_only` users, `dropped_lurking` users, pure interpersonal/off-topic arguments, `MAX_CACHED_CALLS_PER_TICK` overflow, a small fraction of low-attention/skimming hot-take replies where imperfect recall is authentic, **and a configurable slice (~30–40% baseline, scaling slightly higher when verbatim story token count grows very large to counter long-prefix prose gravity) of Wave 2b replies inside already high-friction or personal sub-chains** so peer arguments can authentically spiral away from the prose into pure interpersonal community banter/drama.
     - `behind` users never receive Chapter `N` text; their feed prioritizes threads from their own reading checkpoint or general/meta discourse, with a small cartridge-weighted probability (`outsider_bleed_rate`) of encountering a `caught_up` Wave 1 node in their feed (enabling realistic organic spoiler-bleed reactions without ever leaking verbatim unread text).
   - **Mandatory Thread Context Rule (`broker.py`):** Whenever generating a reply to a nested node, `broker.py` MUST always include the **root node** and the **full ancestor chain from root down to the target parent**, alongside up to `PlatformCartridge.attention_window_size` recent/sibling replies, while masking any `status == 'removed'` bodies (including quoted previews).
   - **Stage `wave_2a` — Initial Peer Replies, Quotes & Fanwork Reactions:**
     - **Cartridge-Driven Feed Routing (`broker.py`):** Select eligible Wave 1 nodes within the user's `active_spaces_json` (plus high-engagement prior-tick `fanwork` nodes where relevant, **and** eligible prior-tick threads from chapters `<= last_chapter_read` or general/meta threads when building candidate feeds for `behind` users)—strictly requiring **both** `target_node.status == 'active'` AND `root_node.status == 'active'` for replies, and `quoted_node.status != 'removed'` for quotes—using `PlatformCartridge.feed_ranking_strategy`:
       - `"affinity_plus_breach"`: Prioritizes high-reputation posts + emergent topic-tag overlap (using deterministic normalized stopword-stripped keyword/token & substring matching between candidate `payload_json.tags` and the user's `current_lenses` prose + recent own `payload_json.tags`, enabling organic sub-fandom echo chambers reliably from Chapter 1) + positive-affinity ties from `user_relationships` (degrading gracefully in Phase 1 when `user_relationships` is empty) + a small probability of high-friction "containment breach" posts from contrasting clusters/stances.
       - `"upvote_plus_controversy"`: Prioritizes top-engaged threads (including the space's chapter megathread) in the user's active space, biasing high-`friction` users toward high-reply/controversial threads.
     - Inject cross-tick + intra-tick self-memory, `spaces.local_culture_note`, tenure framing, `zeitgeist_state` (including SQLite-hydrated `iconic_moments` & `active_predictions`, filtered for `behind` users per Section 5 Layer 3), Python-rolled length bands, Momentary Focus/Mask-Slip rolls, a tiny 3–5 item rolling opener anti-repetition hint, and (in Phase 2) Top-6 relevant personal ties and `fandom_eras`.
     - Generate `reply`, `quote`, and occasional `fanwork` nodes according to `PlatformCartridge.wave_action_weights` and `titled_node_types`, then commit atomically (`last_completed_stage = 'wave_2a'`).
   - **Stage `wave_2b` — Targeted Follow-Ups & Bystander Pile-Ons (Thread Depth & Ping-Pong):**
     - Split a bounded slot budget between:
       1. **Returning participants:** Wave 1 OPs and Wave 2a users who received direct replies or quotes inside active unlocked threads—prioritizing high-`friction`, high-`stubbornness`, or heavily-replied nodes—responding back with full intra-tick self-memory and root+ancestor branch context.
       2. **Fresh bystanders:** Other active `sim` users piling onto or jumping into the highest-friction Wave 2a replies or standalone quotes (preventing every Wave 2b exchange from looking strictly like OP-vs-commenter).
     - Commit Wave 2b nodes and `last_completed_stage = 'wave_2b'` atomically in one SQLite transaction.
   - **Moderation Check & Metric Pass 2 (`stage = 'mod_action'` — ALWAYS Executes in Phase 1 & Phase 2):**
     - (Phase 2, Cartridge-Gated; clean no-op in Phase 1 or when `supports_moderation == False`): On platforms where `supports_moderation == True`, `dynamics.py` computes a deterministic thread `friction` score (weighted combination of participating agents' `temperament.friction`, negative `user_relationships.affinity` pairs in the thread, and reply/quote-to-like ratio). If an active thread exceeds `mod_trigger_threshold`, a space moderator (`is_mod_spaces_json`) may insert a `mod_notice` (prior to locking, exempt from the `'locked'` reply guard) and update either the **root node (`id == root_id`)** to `status = 'locked'` (root-only; remains readable/quotable, blocks new replies to itself and all descendants) or any offending target/root node to `status = 'removed'` (cannot be newly quoted; body, quoted previews, and hydrated receipts masked by `broker.py` and UI).
     - Run **Metric Pass 2 (`dynamics.py`)** unconditionally: Recalculate `views`, `likes`, `dislikes`, `reposts`, `quotes_count` (where target platform `supports_quotes == True`), and `replies_count` (per `PlatformCartridge.replies_count_mode`) across Wave 1–2 nodes using *actual Wave 2a/2b reply/quote volume and discourse friction*—so real pile-ons organically produce authentic ratios and breakout posts. Commit any `mod_action` nodes/status changes, Pass 2 metrics, and `last_completed_stage = 'mod_action'` atomically in one SQLite transaction.
6. **Wave 3 — Community Meta, Cross-Platform Drift & Deterministic Reputation Update (Story Cache Detached; `sim_timestamp` = `start_sim_day + 1`, or intra-day if `advance_clock=False`):**
   - Feed only a small sample of top/ratioed/locked Wave 1–2 posts + `platform_splits` from `zeitgeist_state` + `spaces.local_culture_note` (eligible for `DISCOURSE_MODEL` routing).
   - Where `cross_platform_reference_support == True` (activated in Phase 2), Wave 3 nodes may reference/quote high-visibility or locked nodes (`status != 'removed'`) from another platform using the target cartridge's declarative `cross_platform_ref_node_type` (attaching `quoted_node_id` + `quoted_platform_id`) to drive authentic cross-site discourse without platform conditionals in `/core` or `/agents`.
   - Agents generate meta-commentary, standalone unlinked indirect reactions to active Wave 1–2 discourse (`quoted_node_id = NULL`, reacting to wider community takes without directly replying or quoting), cross-platform critiques, fanwork concepts (`node_type = "fanwork"` with text-described `media_desc`), or off-topic community chatter.
   - Apply final Pass 2 metric scaling to Wave 3 nodes (and increment engagement, plus `quotes_count` strictly when the **target** node's platform has `metric_capabilities.supports_quotes == True`, on any quoted Wave 1–2 targets), committing Wave 3 nodes, Pass 2 metrics, and `last_completed_stage = 'wave_3'` atomically in one SQLite transaction.
   - **Deterministic Reputation & Micro-Celebrity Update (`last_completed_stage = 'reputation'`):** In Python (`dynamics.py`), apply slight per-tick decay to all `sim` users' `reputation_score`, increment scores based on finalized Pass 2 engagement across Waves 1–3 (**strictly excluding `payload_json.is_megathread == true` and `node_type == 'mod_notice'` nodes** so space mods do not artificially dominate reputation from pinned system/mod threads), and (Phase 2) refresh the top 3–5 `sim` accounts as `known_figures` input for Aftermath.
7. **Dual Parallel Batched Aftermath (`aftermath.py` — 2 Focused Structured JSON Calls; `last_completed_stage = 'aftermath'`):**
   - **Multi-Tick Sweep & Pre-Call Deterministic Updates:** Ingests a compact digest of notable threads, verbatim snippets of top-engaged nodes (to prevent academic homogenization over long runs), real ratios, moderation actions, and engagement spikes from the current tick **plus** any prior completed ticks for this project where `metadata_json.aftermath_pending == true` (e.g., coalesced `human_intervention` bursts). Prior to Call A, Python **deterministically increments `age_ticks`** on every existing `{ id, phrase, origin_chapter, age_ticks }` entry in `zeitgeist_state.active_memes_with_age` and flags high-age items as oversaturated/stale (ripe for ironic backlash or retirement). All Aftermath timestamps (`zeitgeist_state.updated_sim_day`, `user_relationships.last_sim_day`, and any splinter `spaces.created_sim_day`) use `simulation_ticks.sim_day`. Upon committing `'aftermath'`, atomically clears `aftermath_pending = false` on all swept ticks.
   - Runs **two parallel structured JSON calls** to prevent schema overload:
     - **Call A (Macro Cultural Aftermath):**
       - Updates global `zeitgeist_state` (capped at ~450–600 words with strict per-field slot limits; updates `active_memes_with_age` via structured **deltas**—`retire_ids: [...]` and `new_memes: [{ phrase, origin_chapter }]` quoting exact raw emergent nicknames/phrases verbatim from node snippets rather than paraphrasing them into dry sociological prose—so Python retains sole deterministic ownership of existing IDs, verbatim phrases, `origin_chapter`, and `age_ticks`; updates `fanon_myths`, `author_perception`, `platform_splits`, and `(Phase 2; stays [] in Phase 1)` `known_figures`).
       - Maintains two separate capped receipt pools inside `zeitgeist_state`: `iconic_moments` (~6–8 hall-of-fame/infamy posts) and `active_predictions` (~6–8 unresolved bold claims/bets kept alive across long arcs until canon confirms or debunks them, enabling authentic long-term vindication/receipts via SQLite `node_id` hydration). **Hard Code Validation:** Python verifies every emitted `node_id` exists in `content_nodes` for this `project_id` and drops any invalid/hallucinated entry prior to commit.
       - Updates `spaces.local_culture_note` (~60–100 words each) for active spaces.
       - (Phase 2) Optionally spawns a new platform-prefixed splinter space row in `spaces` on platforms where `supports_splinter_spaces == True` using `splinter_naming_template` (with normalized, deduplicated `{suffix}`) if sustained high friction or mod backlash occurred. Whenever Call A spawns a new splinter space, Python deterministically seeds initial membership by appending that new `space_id` to `active_spaces_json` for a small friction/catalyst-weighted subset of involved `sim` users on that platform immediately after Call A returns (before committing `'aftermath'`), avoiding any parallel dependency with Call B.
       - (Phase 2) Optionally closes an Era and appends a 1–2 sentence tombstone to `fandom_eras` if a major phase transition occurred.
     - **Call B (Micro User & Relationship Aftermath):**
       - Updates ~6–12 impacted/participating `sim` users (full `personal_history` + `current_lenses` mutations + optional *proposed* `reading_state` intent changes for heavily impacted users, plus lightweight `current_lenses` drift rotating across active regulars with the stalest updates so the wider cast organically evolves across long arcs rather than freezing; strictly validating that every mutated `user_id` exists in this `project_id` with `account_role == 'sim'`).
       - **Hard Knowledge-Wall Clamping (Invariant #2):** Python strictly validates and clamps any Call B-proposed `reading_state` change—never allowing Call B to increase `last_chapter_read` or set invalid bounds, permitting only safe intent transitions (`caught_up -> dropped_lurking` preserving `last_chapter_read = N` within `1..N`; `behind -> dropped_lurking` only when `last_chapter_read >= 1`, clamping `behind (0)` to `osmosis_only`; or `osmosis_only -> behind` at `last_chapter_read = 0` so the next checkpoint handles reading cleanly).
       - (Phase 2) Updates `active_spaces_json` when users voluntarily migrate to or join *existing* splinter spaces (initial founding migration for a space spawned during the current tick is handled deterministically in Python after Call A returns).
       - (Phase 2) Creates/updates sparse `user_relationships` (pruning beyond Top 6 per `user_a_id`; Python strictly validates both IDs exist in `project_id`, `user_a_id != user_b_id`, `user_a_id` has `account_role == 'sim'`, and `user_b_id` may be `'sim'`, `'human_author'`, or `'human_burner'`).

### B. "Pass Time" / Long-Tail & Hiatus Tick (`tick_type = "time_skip"`)
- Triggered manually by the user (`+1 Day`, `+1 Week`, `+1 Month`). At tick creation, anchors `simulation_ticks.start_sim_day = projects.sim_day` and target `simulation_ticks.sim_day = projects.sim_day + delta_days` (`clock_advanced = 0`), advancing `projects.sim_day` symmetrically upon tick completion (guarded by `clock_advanced == 0`) so an abandoned failed tick never leaves the clock jumped.
- **Stage `time_skip_decay`:** Computes time decay against `simulation_ticks.sim_day` for `visibility` and `reputation_score`, runs probabilistic `reading_state` hiatus drift (plus small dormant re-awakening and binge-catchup rolls on Catalysts), and computes `days_since_last_chapter` + cadence trend.
- **Stage `time_skip_wave`:** Runs an ambient mini-wave (scaled by `visibility` using `PlatformCartridge.wave_action_weights["time_skip_wave"]`; no new chapter required; bounded by `MAX_CACHED_CALLS_PER_TICK`, cleaning up all ephemeral caches in `finally`):
  - **Lazy Cache Policy for `time_skip_wave`:**
    - For `behind` users: lazily re-warms at most 1 short-TTL checkpoint cache `K` (`chapters[:K]`) only when `N > 1` and `>= 2` participating `behind` users at `last_chapter_read == K` need it above the cache threshold (strictly enforcing the `behind` knowledge wall).
    - For `caught_up` users (including latecomers who just binge-caught up to `N` in `time_skip_decay`): lazily re-warms `story_cache_id` (`chapters[:N]`) only when `>= 2` participating `caught_up` users require canon context above the explicit cache threshold (or passes verbatim prefix when below threshold); otherwise runs them strictly story-detached on hiatus/meta/fanwork banter (preventing expensive isolated uncached calls or canon hallucination during hiatus theorycrafting).
  - Latecomers/behind readers at `last_chapter_read == K` discover or advance through earlier raw chapters (`chapters[:K]`, strictly enforcing the `behind` knowledge wall).
  - Surfaces recent high-engagement `fanwork` nodes or dormant threads for delayed replies.
  - Stochastic Catalyst check (dormant threads revived, delayed discovery spikes, splinter-space formation under high frustration, or hiatus-driven cultural drift).
  - Computes metrics and commits atomically (`last_completed_stage = 'time_skip_wave'`).
- **Stage `aftermath`:** Runs Dual Batched Aftermath (sweeping the current tick plus any prior `aftermath_pending == true` ticks) to evolve the Zeitgeist and local space cultures during silence, then advances `projects.sim_day = simulation_ticks.sim_day` (`clock_advanced = 1`) on completion.

### C. Human Participation Tick (`tick_type = "human_intervention"`)
- Keeps `projects.sim_day` unchanged (`simulation_ticks.start_sim_day = simulation_ticks.sim_day = projects.sim_day`, `clock_advanced = 1`), advancing only intra-day `sim_timestamp` (anchored after the latest existing `sim_timestamp` on `sim_day`).
- The writer can post or reply inside any active platform/thread (`target_node.status == 'active'` and `root_node.status == 'active'`; or quote any node with `status != 'removed'`) using a standard structural `node_type` **validated against the target cartridge's `allowed_node_types`** (or `'author_post'` for standalone official announcements—the sole exception validated outside `PlatformCartridge.allowed_node_types`, accepting/requiring `payload_json.title` iff `PlatformCartridge.titled_node_types` is non-empty) as either:
  - **`human_author` (Official Account):** Committed atomically in stage `'human_post'` (including baseline metrics and updating `replies_count`, plus `quotes_count` when the target platform has `supports_quotes == True`, on any replied-to or quoted target; `last_completed_stage = 'human_post'`). Triggers stage `'reactive_wave'`—an immediate, fast targeted reactive micro-wave (using `PlatformCartridge.wave_action_weights["reactive_wave"]`) from nearby/active users (lazily re-warming `story_cache_id` with a short TTL if canon context is needed, then cleaning up), computes metrics for the human post (with author-clout scaling) and reactive nodes, updates `replies_count` / target-gated `quotes_count` on affected targets, commits atomically (`last_completed_stage = 'reactive_wave'`), and explicitly informs `author_perception`.
  - **`human_burner` (Incognito Account):** Treated identically to any normal user by `broker.py` and `dynamics.py` (no special author flag or clout multiplier leaked to agents), committing metrics and target count updates identically across `'human_post'` -> `'reactive_wave'`.
- **Aftermath Throttling:** Rapid consecutive human posts run `'human_post'` -> `'reactive_wave'` immediately and mark the tick `status = 'completed'` with `metadata_json.aftermath_pending = true` so ticks never hang in `'running'`. Full `aftermath.py` consolidation is coalesced—triggered automatically every N human interventions (running `'aftermath'` at the end of that Nth `human_intervention` tick), on the next `chapter_drop` / `time_skip`, or via an explicit "Consolidate" action (which executes the `'aftermath'` stage directly on the latest `aftermath_pending == true` `human_intervention` tick, advancing its `last_completed_stage` from `'reactive_wave'` to `'aftermath'` without introducing a separate `tick_type`), sweeping all `aftermath_pending == true` ticks and clearing their flags atomically to keep live conversation snappy and token-efficient.

---

## 8. Soft Dynamics & Anti-Positivity Design

### Soft Engagement Physics (`core/dynamics.py`)
- **No LLM-Invented Numbers (Two-Pass Python Physics):** All node metrics (`likes`, `dislikes`, `views`, `reposts`, `quotes_count`, `replies_count`), thread friction scores, reputation scores, and reader counts are computed strictly in Python using `PlatformCartridge.metric_capabilities`, `PlatformCartridge.replies_count_mode`, `visibility`, `volatility`, `author_reputation`, heavy-tailed variance, and **actual Wave 2–3 peer interaction counts** (so ratios, mod triggers, and virality reflect real discourse friction rather than arbitrary pre-discourse RNG).
- **Vocal vs. Silent Divergence:** Chapter `metrics_json` derives from broad `stickiness` + `visibility` + drift smoothness, allowing vocal comment sections to be polarized even when silent chapter metrics rise (and vice versa).
- **Scale Presets as Priors, Not Ceilings:** `obscure` / `niche` / `mid` / `breakout` set only initial `visibility` and baseline discovery probability (which also naturally scales early post volume, newcomer/drive-by mix, and megathread eligibility). Unlikely Catalyst spikes can still temporarily elevate a niche work, and decay can still pull down a large one.

### Breaking Positivity, Soft Refusals & Assistant Bias (`agents/llm_router.py` & `agents/broker.py`)
- **Multi-Model Routing (with Strict Cache Routing Invariant):** Allow configuring separate model IDs in `.env`/settings for:
  - `CACHE_STORY_MODEL` (large context + explicit caching, e.g., Gemini Flash/Pro)
  - `DISCOURSE_MODEL` (optional less-sanitized / higher-variance model via OpenRouter or local endpoint for story-detached discourse: Wave 3 meta/drama, `osmosis_only` / `dropped_lurking` users, pure interpersonal arguments, detached Wave 2b high-friction sub-chains, `MAX_CACHED_CALLS_PER_TICK` overflow, or deliberately low-attention skimming replies)
  - `STRUCTURED_JSON_MODEL` (fast reliable JSON model for Signals & Dual Aftermath)
  - **Hard Routing Rule:** Any call that attaches `story_cache_id` (or an ephemeral checkpoint cache) **always** routes to `CACHE_STORY_MODEL` so provider cache handles never mismatch. Because `caught_up` Wave 1–2 replies remain on `CACHE_STORY_MODEL`, anti-politeness and voice diversity in Waves 1–2 MUST be reinforced through per-agent `temperature` jitter (e.g., `0.75–1.05` weighted by `irony_shield`/low `effort`), orthogonal `style_fingerprint` mechanics, asymmetric interpretive priors in `identity_anchor`/`current_lenses`, Python-rolled length bands, rolling current-tick opener anti-repetition hints, Momentary Focus rolls, and strict structural prompt constraints rather than relying on `DISCOURSE_MODEL` alone.
- **Mature/Dark Fiction & Soft-Refusal Guardrails:**
  - `llm_router.py` exposes configurable provider safety thresholds (defaulting to the most permissive creative-analysis settings allowed by the configured BYOK provider) so dark, violent, horror, or morally ambiguous fiction does not trigger spurious safety blocks.
  - `broker.py` frames cached story text explicitly as serialized fiction consumed by willing readers of the work, suppressing out-of-character safety lectures or preachy disclaimers while still permitting authentic *in-character* disagreement when temperament or lenses warrant it.
- **Abstract Anti-Assistant & Structural Realism Rules (Zero Example Anchoring):**
  - Explicitly instruct agents that they are *not* helpful AI assistants, literary editors, or supportive critique partners.
  - Enforce natural structural imperfections without seeding clichés:
    - Agents must honor their Python-rolled length band (`fragment` / `brief` / `standard` / `deep`), permitting ultra-short 1-line reactions and dunking without padding.
    - Agents do **not** need to address every point in a post they reply to, and may fixate on a single passing phrase or mundane surface detail rather than performing deep literary analysis.
    - When reacting to verbatim chapter text, agents may occasionally quote a single short verbatim line or phrase from the prose with minimal reaction rather than writing an overview, and lower-`attention` users should anchor on surface impressions or community `fanon_myths` rather than exhaustive recall.
    - Discourage repetitive formulaic conversational filler openers and tidy thesis-body-conclusion mini-essays unless rolled into the `deep` length band (`effort > 0.8`).
    - Permit fragmented syntax, run-on phrasing, and casual imperfection when effective `effort < 0.35`.
    - Allow casual indifference, unpersuaded stubbornness, and imperfect recall consistent with `style_fingerprint`, `temperament`, and `reading_state`.

---

## 9. Phased Build Plan (Strict Execution Order)

**Do NOT build Phase 2 or Phase 3 features until Phase 1 is verified working and authentic.**

### Phase 1 — Stable Foundation (MVP)
- [ ] **Scaffold** the exact 4-folder structure (`core/`, `agents/`, `platforms/`, `frontend/`) and SQLite schema (all 9 tables in dependency order + indexes created cleanly on startup with `PRAGMA foreign_keys = ON`, including the composite `(project_id, space_id)` FK on `content_nodes`, strict Pydantic v2 models in `core/models.py` for all JSON columns, seeding default platform-prefixed `spaces` with normalized `{slug}`, the project's `'system'` utility user, the `'human_author'` account, and an initial empty valid JSON row in `zeitgeist_state`).
- [ ] **LLM Router & Verbatim Cache Manager:** Implement provider adapter with explicit context caching (short TTL + explicit cleanup/eviction on tick completion + lazy re-warm support + capped 1-bucket ephemeral checkpoint cache guardrail requiring `>= 2` participating `behind` users at `K` above the cache threshold + configurable `MAX_CACHED_CALLS_PER_TICK` cost guardrail), historical + current `<AUTHOR_NOTE>` preservation in the verbatim XML payload, automatic min-token threshold fallback to verbatim prefix prompting, configurable permissive safety thresholds for fictional prose, per-agent `temperature` jitter, context-limit warning telemetry, graceful refusal/error isolation per agent, hard `story_cache_id -> CACHE_STORY_MODEL` routing, and token/cost usage logging per tick.
- [ ] **Core Loop (`chapter_drop`) with Atomic Stage-Idempotent Checkpointing:**
  - Project creation (Original vs. Fanfiction with `fandom_context` injection, Scale preset).
  - Full verbatim chapter upload (with `word_count`, optional `days_since_last_chapter_override` using `max(projects.sim_day, last_chapter_sim_day + override)` committed atomically to `projects.sim_day` inside stage `'signals'`, `+1` day default wave span supporting exact daily cadences, `advance_clock=False` same-day compressed-timestamp mode anchored after the latest existing `sim_timestamp` on `start_sim_day`, frozen `days_since_last_chapter` + deterministic multi-chapter cadence & author-presence trend in `simulation_ticks.metadata_json`, and optional Author's Note).
  - `signals.py` (with Chapter 1 `drift_score = 0.0` baseline) + `dynamics.py` (Two-Pass metrics including target-gated `quotes_count` committed atomically inside `wave_1b`, unified `mod_action`, and `wave_3` transactions with cartridge `replies_count_mode` + deterministic post-Wave-3 `reputation_score` updates excluding `is_megathread` and `mod_notice` nodes + visibility-scaled per-tick participation budgets and newcomer/drive-by ratios + bidirectional probabilistic `reading_state` lifecycle including fall-off, onboarding, `behind -> caught_up` binge catch-ups, Catalyst/high-volatility `dropped_lurking` comebacks, deterministic `caught_up` `last_chapter_read = N` advancement, newcomer spawn `reading_state` initialization, `behind` allowing `0..N-1`, `dropped_lurking` allowing `1..N`, and `N > 1`-guarded strict `last_chapter_read == K` checkpoint wall + Active Cast Soft Budget + dormant re-awakening rolls, strictly guarding `account_role == 'sim'`) + `spawner.py` (3-Layer Soul users with orthogonal-axis `style_fingerprint`, asymmetric interpretive priors/blind spots, ~70–80% single-platform vs. ~20–30% bridge `active_platforms_json` distribution, `active_spaces_json`, ~15–20% abstract output-habit diversity, and existing-handle/style diversity guardrails).
  - `pwitter.py` and `veddit.py` Cartridges implementing the full declarative `PlatformCartridge` protocol (including platform-prefixed `default_spaces`, explicit autonomous/human `allowed_node_types`, `titled_node_types = ["thread", "fanwork"]` on Veddit / `[]` on Pwitter, full `wave_action_weights` including `time_skip_wave` & `reactive_wave`, `supports_quotes`, `replies_count_mode`, `spawns_chapter_megathread`, `megathread_min_visibility`, `megathread_reply_share`, `cross_platform_reference_support = True` gated to Phase 2, and `cross_platform_ref_node_type = "quote"` / `"thread"`).
  - Canonical Waves `1a`, `1b`, `2a`, `2b`, `mod_action` (moderation no-op + Metric Pass 2), and `3` with atomic per-stage SQLite commits (`last_completed_stage` as sole source of truth for resume, `(tick_id, stage)` strictly for defensive cleanup of post-checkpoint orphans deleting children before roots under `PRAGMA foreign_keys = ON`, `clock_advanced` idempotency, inserting root/parent nodes before child replies): parallel async single-agent default, visibility-gated chapter megathread seeding (authored by `'system'` in Phase 1) & `caught_up`-only routing, emergent `payload_json.tags` emission, Wave 1a→1b staggering (`caught_up`-only `wave_1a`/megathread snippets + rolling opener anti-repetition hints + optional low-`attention` `< 0.30` single-chapter verbatim skim slice across `wave_1b`/`wave_2a`), strict `caught_up` / `behind` (`last_chapter_read == K`) / `dropped_lurking` / `osmosis_only` knowledge walls, canon-safe Wave 2 cache attachment (with configurable ~30–40% Wave 2b detachment for high-friction/personal sub-chains scaling upward as story token length grows), cartridge feed routing (with normalized token/substring tag-vs-lens matching for sub-fandom clustering in `affinity_plus_breach`, prior-tick checkpoint/meta threads in Wave 2a for `behind` users, and graceful fallback on empty `user_relationships`), Wave 2b returning participants + bystander pile-ons, Wave 3 meta/fanwork/standalone unlinked discourse reactions, mandatory root+ancestor thread context, root-only `'locked'` & reply/quote status guards + `removed` body/quoted-preview/receipt masking, cross-tick + intra-tick personal self-memory (excluding `is_megathread` and `mod_notice`), `joined_chapter` / `joined_sim_day` tenure framing, direct `zeitgeist_state` injection (with SQLite-hydrated `iconic_moments` & `active_predictions` snippets, filtered to `chapter_num <= last_chapter_read` for `behind` users), Python-rolled length bands + Momentary Focus + Mask-Slip rolls, and realistic wave timestamp progression.
  - Dual parallel batched `aftermath.py` (with multi-tick `aftermath_pending` sweep support, `simulation_ticks.sim_day` timestamp alignment, deterministic Python ID/`age_ticks` ownership via Call A `retire_ids`/`new_memes` deltas on `active_memes_with_age`, strict Python validation of all emitted `node_id` / `user_id` references, and strict Python validation/clamping of Call B-proposed `reading_state` transitions including `dropped_lurking` `1..N` and `behind(0)` clamping) updating `zeitgeist_state` (~450–600 words with aging memes preserving exact verbatim nicknames/phrasing from node snippets + separate `iconic_moments` and `active_predictions` receipt pools; `known_figures` remains `[]` in Phase 1), `spaces.local_culture_note`, and ~6–12 impacted/participating `sim` users (plus rotating lightweight `current_lenses` drift on stalest active regulars).
- [ ] **Minimal Thin UI:**
  - Project/Chapter sidebar + World Clock display + simple token/metrics telemetry panel.
  - Clean tabbed feed switcher (`PwitterView` and `VedditView`) rendering `content_nodes` with chapter megathreads, nested replies, standalone quote-posts (with `quotes_count` / ratios), Veddit net score (`likes - dislikes`), node status badges/masking (`locked`/`removed` including quoted previews), and realistic two-pass metrics.

### Phase 2 — Deep Community, Time & Interactivity
- [ ] **"Pass Time" Controls:** `+1 Day`, `+1 Week`, `+1 Month` ambient ticks (`time_skip_decay` -> `time_skip_wave` -> `aftermath`, committing `projects.sim_day` symmetrically on completion via `clock_advanced`; strict checkpoint-bucketed latecomer binging of raw older chapters + lazy `>= 2`-user-gated `story_cache_id` re-warming or story-detached fallback for `caught_up` hiatus participants, decay, hiatus `reading_state` drift, dormant re-awakening & binge-catchup rolls on Catalysts, delayed replies to prior-tick fanworks/threads, random catalysts).
- [ ] **Human Participation:** Official Author Account (`human_author`) + Secret Burner Account (`human_burner`) composer directly inside `PwitterView` and `VedditView` (using standard structural `node_type`s validated against `PlatformCartridge.allowed_node_types` and identified by `account_role`, with `author_post` as the sole exception outside `allowed_node_types` inheriting title rules from `titled_node_types`, leaving `projects.sim_day` unchanged with `clock_advanced = 1`), executing split `'human_post'` -> `'reactive_wave'` stages (with lazy short-TTL cache re-warming, in-stage metric computation, target `replies_count` / target-gated `quotes_count` updates, and author-clout scaling for `human_author` only) and throttled/coalesced Aftermath (`status = 'completed'`, `metadata_json.aftermath_pending = true`, swept and cleared automatically or via an explicit Consolidate action executing `'aftermath'` directly on the latest pending `human_intervention` tick).
- [ ] **Full Memory, Moderation & History Mechanics:** Sparse Top-6 `user_relationships` persistence & injection in `broker.py` (supporting `sim` → `sim`/`human_author`/`human_burner` ties with `user_a_id != user_b_id` enforcement), automatic `known_figures` micro-celebrity promotion, `fandom_eras` auto-archiving & lived-vs-secondhand era injection (filtered for `behind` users), cartridge-gated space moderation inside `'mod_action'` (assigning non-dormant `is_mod_spaces_json` regulars for megathread authorship & moderation, stripping mod status and promoting an active replacement if a mod rotates dormant, falling back to `'system'` if none is active, while continuing to exclude `is_megathread` and `mod_notice` from reputation & self-memory, deterministic thread friction scoring in `dynamics.py`, pre-lock `mod_notice`, root-only `'locked'` and node-level `'removed'` enforcement), dynamic platform-prefixed splinter-space spawning into `spaces` (`splinter_naming_template` with normalized/deduplicated `{suffix}`) with rival chapter megathreads per eligible active space, deterministic Python initial founder migration after Call A + Call B ongoing migration across existing splinter spaces via `active_spaces_json`, and cross-platform Wave 3 references using `PlatformCartridge.cross_platform_ref_node_type` (with target-platform-gated `quotes_count`).
- [ ] **Multi-Model Routing UI:** Per-role model selection (Cached Story vs. Story-Detached High-Friction Discourse vs. Structured Aftermath) + BYOK settings & `MAX_CACHED_CALLS_PER_TICK` panel.

### Phase 3 — Ecosystem Expansion
- [ ] **Additional Platform Cartridges:** Plug in chat-stream (`fiscord.py`), long-form video + comment section (`vidtube.py`), and short-form visual/high-outsider-bleed (`fiktak.py`, `instafam.py`) cartridges + corresponding thin UI views.
- [ ] **Optional Media Generation:** Toggleable image generation pipeline consuming `payload_json.media_desc` on `node_type = "fanwork"` nodes.
- [ ] **World Export / Import:** Single-file `.db` export/snapshot & replay timeline viewer showing how `fandom_eras`, `spaces`, and `zeitgeist_state` evolved across chapters.