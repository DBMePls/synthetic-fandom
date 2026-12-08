# Changelog

## [Unreleased]

## [v1.0.0]

Initial standalone release of Synthetic Fandom.

- **Interactive parody feeds:** Browse and interact with **Pwitter** (microblogging, replies, quotes, likes/reposts, user profiles) and **Veddit** (nested collapsible comment threads, upvotes/downvotes, score-threshold collapsing, splinter communities).
- **Verbatim story engine & knowledge walls:** Uses provider context caching (with verbatim prefix fallback, zero RAG, and zero story summarization) paired with Python-enforced asymmetric knowledge walls (`caught_up`, `behind`, `dropped_lurking`, `osmosis_only`) and deterministic multi-wave engagement metrics.
- **Author Studio:** Bulk manuscript splitting into a chapter draft queue, **Silent Publish** (add canon with zero LLM ticks), **Post-Canon** batch publishing, and safe chapter editing or rewinding.
- **Pass Time & human accounts:** Run multi-day hiatus ticks with audience decay and latecomer binging, post announcements from the **Official Author** account, or participate anonymously through strictly isolated **Secret Burner** accounts.
- **Emergent community state:** Tracks aging recurring phrases/memes, fanon myths, micro-celebrities, splinter communities, moderation actions, directed peer relationships, and closed fandom eras in local SQLite storage.
- **Standalone portable builds:** Prebuilt Windows (`synthetic-fandom-windows-x64.zip`) and Linux (`synthetic-fandom-linux-x64.tar.gz`) archives with one-click browser launch and persistent local settings (`data/settings.json`).
