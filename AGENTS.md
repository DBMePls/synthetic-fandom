Read ARCHITECTURE.md before making any edits.
- Only build what is explicitly requested in the current milestone (stay strictly inside Phase 1 until told otherwise).
- Never put platform-specific conditionals ("pwitter", "veddit") inside backend/core/ or backend/agents/.
- Never hardcode fandom memes, character tropes, slang, or example jokes in code or prompts.
- Write pytest tests for every milestone and run them before finishing.
- Git workflow: Always develop and commit strictly on the `dev` branch (verify `git branch --show-current` first). Never commit directly to `main` unless explicitly asked to cut a release.
- Changelog hygiene: Keep `CHANGELOG.md` under `## [Unreleased]` updated with short, plain, human-sounding bullet points whenever notable features or fixes land (no AI-slop buzzwords or emoji walls).
- Cutting a release (`vX.Y.Z`): Move `## [Unreleased]` items into `## [vX.Y.Z] - YYYY-MM-DD`, leave a fresh empty `## [Unreleased]` header at the top, verify `.venv/bin/pytest -v` and the frontend build pass, and provide the clean merge/tag commands (or run them when explicitly approved). Only merge `dev` into `main` and push a `vX.Y.Z` tag when explicitly instructed to publish a new release.
