from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.agents.llm_router import LLMRouter, TickUsageTracker
from backend.core.models import Chapter, HistoricalSignals, StorySignals, WorkType


class _RawStorySignals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tone_maturity: float = Field(default=0.5, ge=0.0, le=1.0)
    volatility_potential: float = Field(default=0.3, ge=0.0, le=1.0)
    pacing_tempo: float = Field(default=0.5, ge=0.0, le=1.0)
    hook_categories: list[str] = Field(default_factory=list, max_length=6)
    demographic_attractors: dict[str, float] = Field(default_factory=dict)

    @field_validator("hook_categories")
    @classmethod
    def _clean_hooks(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for raw in value:
            cleaned = raw.strip().lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                out.append(cleaned)
        return out[:6]

    @field_validator("demographic_attractors")
    @classmethod
    def _clean_attractors(cls, value: dict[str, float]) -> dict[str, float]:
        cleaned: dict[str, float] = {}
        for k, v in value.items():
            key = k.strip().lower()
            if key:
                cleaned[key] = round(max(0.0, min(1.0, float(v))), 4)
        return cleaned


def build_cadence_trend(
    recent_chapters: Sequence[Chapter],
    *,
    current_word_count: int,
    days_since_last_chapter: int,
    recent_human_author_posts: int = 0,
) -> str:
    """Build a compact 1-line deterministic cadence, length & author-presence trend."""
    prior = sorted(recent_chapters, key=lambda c: c.chapter_num)[-5:]

    if not prior:
        cadence_part = "initial release"
        length_part = f"first chapter ({current_word_count} words)"
    else:
        avg_words = sum(c.word_count for c in prior) / len(prior)
        delta_pct = round((current_word_count - avg_words) / max(1.0, avg_words) * 100)
        if abs(delta_pct) <= 12:
            length_part = "steady length"
        elif delta_pct > 12:
            length_part = f"longer (+{delta_pct}%)"
        else:
            length_part = f"shorter ({delta_pct}%)"

        if days_since_last_chapter == 0:
            cadence_part = "same-day multi-chapter drop"
        elif days_since_last_chapter >= 14:
            cadence_part = f"post-hiatus return ({days_since_last_chapter}d gap)"
        elif days_since_last_chapter == 1:
            cadence_part = "daily cadence"
        else:
            gaps = [
                max(0, prior[i].published_sim_day - prior[i - 1].published_sim_day)
                for i in range(1, len(prior))
            ]
            if gaps:
                mean_gap = sum(gaps) / len(gaps)
                if days_since_last_chapter < mean_gap * 0.75:
                    cadence_part = f"accelerating ({days_since_last_chapter}d gap)"
                elif days_since_last_chapter > mean_gap * 1.35:
                    cadence_part = f"slowing ({days_since_last_chapter}d gap)"
                else:
                    cadence_part = f"steady cadence ({days_since_last_chapter}d gap)"
            else:
                cadence_part = f"regular release ({days_since_last_chapter}d gap)"

    if recent_human_author_posts <= 0:
        author_part = "silent author"
    elif recent_human_author_posts <= 2:
        author_part = f"occasional author presence ({recent_human_author_posts} recent)"
    else:
        author_part = f"active author presence ({recent_human_author_posts} recent)"

    return f"Cadence: {cadence_part}; length: {length_part}; {author_part}."


def compute_drift_score(
    new_signals: StorySignals, historical: HistoricalSignals
) -> float:
    """Compute smooth-vs-whiplash drift score in [0.0, 1.0]; 0.0 on Chapter 1."""
    if historical.chapters_seen == 0:
        return 0.0

    scalar_delta = (
        abs(new_signals.tone_maturity - historical.tone_maturity)
        + abs(new_signals.volatility_potential - historical.volatility_potential)
        + abs(new_signals.pacing_tempo - historical.pacing_tempo)
    ) / 3.0

    new_hooks = {h.strip().lower() for h in new_signals.hook_categories if h.strip()}
    hist_hooks = {
        k.strip().lower()
        for k, w in historical.hook_weights.items()
        if k.strip() and w >= 0.15
    }
    if not new_hooks and not hist_hooks:
        hook_dist = 0.0
    else:
        union = new_hooks | hist_hooks
        hook_dist = 1.0 - (len(new_hooks & hist_hooks) / len(union))

    new_attr = {k.strip().lower(): v for k, v in new_signals.demographic_attractors.items() if k.strip()}
    hist_attr = {k.strip().lower(): v for k, v in historical.demographic_attractors.items() if k.strip()}
    all_keys = set(new_attr.keys()) | set(hist_attr.keys())
    if not all_keys:
        attr_dist = 0.0
    else:
        attr_dist = sum(
            abs(new_attr.get(k, 0.0) - hist_attr.get(k, 0.0)) for k in all_keys
        ) / len(all_keys)

    drift = 0.45 * scalar_delta + 0.30 * hook_dist + 0.25 * attr_dist
    return round(max(0.0, min(1.0, drift)), 4)


def update_historical_signals(
    historical: HistoricalSignals,
    new_signals: StorySignals,
    *,
    alpha: float = 0.35,
) -> HistoricalSignals:
    """Update rolling baseline of story demographic attractors and signals."""
    norm_hooks = {h.strip().lower() for h in new_signals.hook_categories if h.strip()}
    norm_attr = {
        k.strip().lower(): round(max(0.0, min(1.0, float(v))), 4)
        for k, v in new_signals.demographic_attractors.items()
        if k.strip()
    }

    if historical.chapters_seen == 0:
        return HistoricalSignals(
            chapters_seen=1,
            tone_maturity=round(new_signals.tone_maturity, 4),
            volatility_potential=round(new_signals.volatility_potential, 4),
            pacing_tempo=round(new_signals.pacing_tempo, 4),
            hook_weights={h: 1.0 for h in sorted(norm_hooks)},
            demographic_attractors=norm_attr,
        )

    keep = 1.0 - alpha
    updated_hooks: dict[str, float] = {}
    for key in set(historical.hook_weights.keys()) | norm_hooks:
        prev_w = historical.hook_weights.get(key, 0.0)
        cur_w = 1.0 if key in norm_hooks else 0.0
        blended = round(keep * prev_w + alpha * cur_w, 4)
        if blended >= 0.05:
            updated_hooks[key] = blended

    updated_attr: dict[str, float] = {}
    for key in set(historical.demographic_attractors.keys()) | set(norm_attr.keys()):
        prev_v = historical.demographic_attractors.get(key, 0.0)
        cur_v = norm_attr.get(key, 0.0)
        blended = round(keep * prev_v + alpha * cur_v, 4)
        if blended >= 0.05:
            updated_attr[key] = blended

    return HistoricalSignals(
        chapters_seen=historical.chapters_seen + 1,
        tone_maturity=round(keep * historical.tone_maturity + alpha * new_signals.tone_maturity, 4),
        volatility_potential=round(
            keep * historical.volatility_potential + alpha * new_signals.volatility_potential, 4
        ),
        pacing_tempo=round(keep * historical.pacing_tempo + alpha * new_signals.pacing_tempo, 4),
        hook_weights=updated_hooks,
        demographic_attractors=updated_attr,
    )


async def extract_chapter_signals(
    router: LLMRouter,
    *,
    chapter_num: int,
    title: str,
    raw_text: str,
    author_note: str = "",
    work_type: WorkType = "original",
    fandom_context: str = "",
    historical: HistoricalSignals,
    tracker: TickUsageTracker | None = None,
) -> tuple[StorySignals, HistoricalSignals]:
    """Run 1 lightweight structured LLM call to extract abstract StorySignals and drift."""
    parts: list[str] = [
        "Extract abstract narrative and audience-attractor signals from the chapter below.",
        "Return strict JSON with:",
        "- tone_maturity (0.0 to 1.0)",
        "- volatility_potential (0.0 to 1.0: potential for divided reader reactions or debate)",
        "- pacing_tempo (0.0 to 1.0: slow/deliberate to rapid/escalating)",
        "- hook_categories (up to 6 concise lowercase abstract thematic or structural descriptors)",
        "- demographic_attractors (mapping of concise lowercase reader-interest descriptors to 0.0-1.0 weights)",
        "Base all values strictly on the submitted text.",
    ]
    if work_type == "fanfiction" and fandom_context.strip():
        parts.append(f"<CANON_FANDOM_CONTEXT>\n{fandom_context}\n</CANON_FANDOM_CONTEXT>")
    parts.append(f'<CHAPTER num="{chapter_num}" title="{title}">\n{raw_text}\n</CHAPTER>')
    if author_note.strip():
        parts.append(f"<AUTHOR_NOTE>\n{author_note}\n</AUTHOR_NOTE>")

    prompt = "\n\n".join(parts)
    result = await router.generate_structured(
        prompt,
        response_model=_RawStorySignals,
        role="structured_json",
        temperature=0.2,
        tracker=tracker,
    )

    if result.ok and result.parsed is not None:
        raw = result.parsed
        provisional = StorySignals(
            tone_maturity=raw.tone_maturity,
            volatility_potential=raw.volatility_potential,
            pacing_tempo=raw.pacing_tempo,
            hook_categories=raw.hook_categories,
            demographic_attractors=raw.demographic_attractors,
            drift_score=0.0,
        )
        drift = compute_drift_score(provisional, historical)
        final_signals = provisional.model_copy(update={"drift_score": drift})
    else:
        if tracker is not None:
            tracker.record_warning(
                f"Signal extraction fell back to baseline ({result.skip_reason or 'error'})."
            )
        final_signals = StorySignals(
            tone_maturity=historical.tone_maturity,
            volatility_potential=historical.volatility_potential,
            pacing_tempo=historical.pacing_tempo,
            hook_categories=[],
            demographic_attractors={},
            drift_score=0.0,
        )

    updated_hist = update_historical_signals(historical, final_signals)
    return final_signals, updated_hist
