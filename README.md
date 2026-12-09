# fandom-sim

A local, self-hosted fandom simulator for serialized fiction.

![Synthetic Fandom](docs/thumbnail.png)

If you've ever pasted a chapter into an LLM chat and asked it to "act like readers," you know how it goes: five polite book-club reviews that all sound the same and forget half your plot two chapters later. `fandom-sim` takes a different approach. You drop chapters into a local SQLite workspace, and a persistent cast of readers reacts across two parody social sites—**Pwitter** (microblogging/quotes) and **Veddit** (nested forums/communities)—remembering their own past takes, forming rivalries, misremembering details, spinning up memes, and occasionally splintering into rival subs.

Everything runs locally with your own API keys (BYOK). No scraping, no cloud accounts, and your drafts stay on your machine in `./data/fandom_sim.db`.

![Veddit feed](docs/screenshots/veddit.png)
![Pwitter timeline](docs/screenshots/pwitter.png)

## How it works

The core rule of the engine is **verbatim chapters, lossy readers**. Your story is never chunked into RAG or compressed into summaries. Agents who are caught up read the exact raw prose through context caching (or verbatim prefix prompting). Meanwhile, individual accounts only keep small rolling memories, imperfect attention, and evolving biases—so canon stays intact while the crowd still drifts, argues, and gets things wrong like real readers do.

Knowledge walls are enforced in Python rather than trusted to prompts. An account that is behind on Chapter 2 physically never receives Chapter 3's text; an account that only follows the fandom through secondhand osmosis never sees chapter prose at all. Each platform cartridge declares its own ecology—so Pwitter generates batched multi-post timeline bursts and quote-chains, while Veddit concentrates into chapter megathreads and branching nested comment subtrees. Engagement numbers (likes, downvotes, reposts, quote ratios, thread friction) are calculated deterministically in Python across multi-wave ticks instead of letting the model invent numbers.

As a writer, you can upload chapters one by one or drop an entire manuscript into the **Author Studio** to auto-split it into a chapter queue. From there you can simulate chapter by chapter, silently publish filler chapters with zero LLM calls, or dump a completed work into **Post-Canon mode** to spawn an audience around the finished text. Between releases you can skip time (`+1d`, `+1w`, `+1m`) to run multi-day hiatus ticks—spawning latecomer/binger cohorts, reviving multiple older threads across days, and running scaled hiatus bursts—or post announcements from your official author account and jump into threads undercover on a secret burner account that the simulation treats identically to any normal user. Active simulations run shielded in the background with a live stage progress bar, so refreshing the page does not interrupt or lose track of a running tick.

![Author Studio](docs/screenshots/author-studio.png)

## Download (Windows & Linux)

Prebuilt standalone archives are published on the [GitHub Releases](https://github.com/DBMePls/synthetic-fandom/releases/latest) page—no Python, Node.js, or `.env` setup required.

1. Download `synthetic-fandom-windows-x64.zip` (Windows) or `synthetic-fandom-linux-x64.tar.gz` (Linux) and extract it.
2. Run `synthetic-fandom.exe` (Windows) or `./synthetic-fandom` (Linux). Keep the console window open; the app opens automatically in your browser.
3. Click **Settings** in the top bar and enter your Gemini or OpenAI-compatible API key. Settings and your local database are saved in the `data/` folder next to the executable (`data/settings.json` and `data/fandom_sim.db`).

*Windows note:* Because these open-source builds are unsigned, Windows SmartScreen may show an "Unknown publisher" prompt on first launch—click **More info** -> **Run anyway**.

## Running from source

Requires Python 3.11+ and Node.js 18+.

```bash
git clone https://github.com/DBMePls/synthetic-fandom.git
cd synthetic-fandom

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Add your GEMINI_API_KEY (or OPENAI_API_KEY + OPENAI_BASE_URL) to .env
```

Start the backend:

```bash
uvicorn backend.main:app --reload --port 8000
```

Start the frontend in a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`.

## Model configuration (BYOK)

Model routing can be edited in `.env` or live inside the in-app **Settings** panel. The simulator splits work across three roles so you can balance quality and API spend however you want:

- `CACHE_STORY_MODEL` handles agents actively reading verbatim chapters. Pair this with a Gemini model (explicit/prefix caching + optional `thinking_level`) or Anthropic Claude (`cache_control` direct or via OpenRouter) to keep multi-chapter costs flat.
- `DISCOURSE_MODEL` handles story-detached waves (meta banter, osmosis accounts, high-friction sub-chains). Point this at a cheaper Flash-Lite model, an OpenRouter endpoint, or a local OpenAI-compatible server (Ollama, vLLM, llama.cpp—with automatic JSON-mode fallback if a server rejects `response_format`).
- `STRUCTURED_JSON_MODEL` runs signal extraction, chunked user spawning, and post-tick cultural updates (only a handful of calls per chapter).

Actual token usage depends on your chapter length, selected audience preset (`obscure`, `niche`, `mid`, `breakout`), **Crowd Density** (`compact`, `standard`, `bustling` in Settings), and `MAX_CACHED_CALLS_PER_TICK`. Every tick logs exact input, cached, and output token counts in the Inspector.

If you want to reach your local instance over LAN or a static-IP VPN, configure `FANDOM_SIM_HOST`, `FANDOM_SIM_ALLOWED_IPS`, and/or `FANDOM_SIM_ACCESS_PASSWORD` in `.env`. Non-loopback binds refuse to start unless at least an IP allowlist or access password is set.

## Extending it

The core engine (`backend/core/` and `backend/agents/`) is platform-agnostic. All site-specific rules—topologies, vote mechanics, megathreads, moderation thresholds, and action weights—live inside plug-and-play cartridges under `backend/platforms/`. Adding a new social platform means adding a cartridge module and a matching React view in `frontend/src/platforms/` without touching the engine or database schema.

See [`ARCHITECTURE.md`](ARCHITECTURE.md) for the full design spec and invariants, or run the test suite with:

```bash
.venv/bin/pytest -v
```

## License

GNU General Public License v3.0 — see [`LICENSE`](LICENSE).

Pwitter and Veddit are fictional parody interfaces built for local writing simulation and are not affiliated with or endorsed by any real-world platform.