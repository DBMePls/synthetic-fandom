from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Domain Literals & Canonical Pipeline Sequences
# ---------------------------------------------------------------------------

WorkType = Literal["original", "fanfiction"]
ScalePreset = Literal["obscure", "niche", "mid", "breakout"]
AccountRole = Literal["sim", "human_author", "human_burner", "system"]
ReadingStatus = Literal["caught_up", "behind", "dropped_lurking", "osmosis_only"]
TickType = Literal["chapter_drop", "time_skip", "human_intervention"]
TickStatus = Literal["running", "completed", "failed"]
NodeType = Literal[
    "post",
    "thread",
    "reply",
    "quote",
    "chat_msg",
    "fanwork",
    "author_post",
    "mod_notice",
]
NodeStatus = Literal["active", "locked", "removed"]
PlatformTopology = Literal["quote_graph", "nested_tree", "flat_stream", "media_comments"]
RepliesCountMode = Literal["direct", "subtree"]
FeedRankingStrategy = Literal[
    "affinity_plus_breach",
    "upvote_plus_controversy",
    "chronological",
]
LengthBand = Literal["fragment", "brief", "standard", "deep"]
BatchBurstMode = Literal["timeline_burst", "nested_subtree", "flat_replies"]

CANONICAL_STAGES: dict[TickType, tuple[str, ...]] = {
    "chapter_drop": (
        "signals",
        "spawn",
        "megathread",
        "wave_1a",
        "wave_1b",
        "wave_2a",
        "wave_2b",
        "mod_action",
        "wave_3",
        "reputation",
        "aftermath",
    ),
    "time_skip": (
        "time_skip_decay",
        "time_skip_wave",
        "aftermath",
    ),
    "human_intervention": (
        "human_post",
        "reactive_wave",
        "aftermath",
    ),
}

CANONICAL_WAVE_KEYS: tuple[str, ...] = (
    "wave_1a",
    "wave_1b",
    "wave_2a",
    "wave_2b",
    "wave_3",
    "time_skip_wave",
    "reactive_wave",
)

ROOT_AND_QUOTE_NODE_TYPES: frozenset[str] = frozenset(
    {"post", "thread", "fanwork", "author_post", "quote"}
)


# ---------------------------------------------------------------------------
# Strict JSON Column Models
# ---------------------------------------------------------------------------


class ProjectDynamics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    visibility: float = Field(default=0.08, ge=0.0, le=1.0)
    stickiness: float = Field(default=0.5, ge=0.0, le=1.0)
    volatility: float = Field(default=0.2, ge=0.0, le=1.0)
    mood_inertia: float = Field(default=0.5, ge=0.0, le=1.0)
    active_reader_est: int = Field(default=0, ge=0)


_SCALE_PRESET_PRIORS: dict[ScalePreset, tuple[float, int]] = {
    "obscure": (0.08, 25),
    "niche": (0.22, 150),
    "mid": (0.45, 1200),
    "breakout": (0.72, 8000),
}


def default_dynamics_for_scale(scale_preset: ScalePreset) -> ProjectDynamics:
    visibility, active_reader_est = _SCALE_PRESET_PRIORS[scale_preset]
    return ProjectDynamics(
        visibility=visibility,
        stickiness=0.5,
        volatility=0.2,
        mood_inertia=0.5,
        active_reader_est=active_reader_est,
    )


class StorySignals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tone_maturity: float = Field(default=0.5, ge=0.0, le=1.0)
    volatility_potential: float = Field(default=0.3, ge=0.0, le=1.0)
    pacing_tempo: float = Field(default=0.5, ge=0.0, le=1.0)
    hook_categories: list[str] = Field(default_factory=list)
    demographic_attractors: dict[str, float] = Field(default_factory=dict)
    focal_anchors: list[str] = Field(default_factory=list)
    drift_score: float = Field(default=0.0, ge=0.0, le=1.0)


class HistoricalSignals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chapters_seen: int = Field(default=0, ge=0)
    tone_maturity: float = Field(default=0.5, ge=0.0, le=1.0)
    volatility_potential: float = Field(default=0.3, ge=0.0, le=1.0)
    pacing_tempo: float = Field(default=0.5, ge=0.0, le=1.0)
    hook_weights: dict[str, float] = Field(default_factory=dict)
    demographic_attractors: dict[str, float] = Field(default_factory=dict)


class ChapterMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    views: int = Field(default=0, ge=0)
    likes: int = Field(default=0, ge=0)
    bookmarks: int = Field(default=0, ge=0)
    drop_offs: int = Field(default=0, ge=0)


class UserTemperament(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stubbornness: float = Field(default=0.5, ge=0.0, le=1.0)
    friction: float = Field(default=0.5, ge=0.0, le=1.0)
    irony_shield: float = Field(default=0.5, ge=0.0, le=1.0)
    effort: float = Field(default=0.5, ge=0.0, le=1.0)


class ReadingState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ReadingStatus
    last_chapter_read: int = Field(default=0, ge=0)
    attention: float = Field(default=0.5, ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _validate_status_bounds(self) -> ReadingState:
        if self.status == "osmosis_only" and self.last_chapter_read != 0:
            raise ValueError("osmosis_only users must have last_chapter_read == 0")
        if self.status == "dropped_lurking" and self.last_chapter_read < 1:
            raise ValueError("dropped_lurking users must have last_chapter_read >= 1")
        if self.status == "caught_up" and self.last_chapter_read < 1:
            raise ValueError("caught_up users must have last_chapter_read >= 1")
        return self

    def validate_against_chapter(self, current_chapter_num: int) -> None:
        if current_chapter_num < 1:
            if self.status in ("caught_up", "dropped_lurking") or self.last_chapter_read > 0:
                raise ValueError(
                    f"Cannot have status={self.status!r} with last_chapter_read={self.last_chapter_read} "
                    f"before Chapter 1"
                )
            return

        if self.status == "caught_up" and self.last_chapter_read != current_chapter_num:
            raise ValueError(
                f"caught_up user must have last_chapter_read == {current_chapter_num}, "
                f"got {self.last_chapter_read}"
            )
        if self.status == "behind":
            max_behind = current_chapter_num - 1
            if not (0 <= self.last_chapter_read <= max_behind):
                raise ValueError(
                    f"behind user must have 0 <= last_chapter_read <= {max_behind}, "
                    f"got {self.last_chapter_read}"
                )
        if self.status == "dropped_lurking":
            if not (1 <= self.last_chapter_read <= current_chapter_num):
                raise ValueError(
                    f"dropped_lurking user must have 1 <= last_chapter_read <= {current_chapter_num}, "
                    f"got {self.last_chapter_read}"
                )
        if self.status == "osmosis_only" and self.last_chapter_read != 0:
            raise ValueError("osmosis_only user must have last_chapter_read == 0")


class TickMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days_since_last_chapter: int = Field(default=0, ge=0)
    cadence_trend: str = ""
    catalysts: list[str] = Field(default_factory=list)
    drift_score: float = Field(default=0.0, ge=0.0, le=1.0)
    token_usage: dict[str, int] = Field(default_factory=dict)
    cache_stats: dict[str, Any] = Field(default_factory=dict)
    aftermath_pending: bool = False
    advance_clock: bool = True
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class ContentNodePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    body: str
    media_desc: str | None = None
    tags: list[str] = Field(default_factory=list)
    quoted_node_id: str | None = None
    quoted_platform_id: str | None = None
    is_megathread: bool = False

    @field_validator("tags")
    @classmethod
    def _normalize_tags(cls, value: list[str]) -> list[str]:
        seen: set[str] = set()
        normalized: list[str] = []
        for raw in value:
            cleaned = raw.strip().lower()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                normalized.append(cleaned)
        return normalized


class ContentNodeMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    likes: int = Field(default=0, ge=0)
    dislikes: int | None = Field(default=None, ge=0)
    reposts: int | None = Field(default=None, ge=0)
    quotes_count: int | None = Field(default=None, ge=0)
    views: int = Field(default=0, ge=0)
    replies_count: int = Field(default=0, ge=0)


class MemeEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    phrase: str
    origin_chapter: int = Field(ge=1)
    age_ticks: int = Field(default=0, ge=0)


class ReceiptRef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: str
    author_handle: str
    chapter_num: int = Field(ge=0)
    note: str


class KnownFigure(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str
    handle: str
    note: str = ""


class ZeitgeistState(BaseModel):
    model_config = ConfigDict(extra="forbid")

    demographic_balance: str = ""
    dominant_vibe: str = ""
    active_memes_with_age: list[MemeEntry] = Field(default_factory=list)
    fault_lines: list[str] = Field(default_factory=list)
    fanon_myths: list[str] = Field(default_factory=list)
    author_perception: str = ""
    known_figures: list[KnownFigure] = Field(default_factory=list)
    platform_splits: dict[str, str] = Field(default_factory=dict)
    iconic_moments: list[ReceiptRef] = Field(default_factory=list)
    active_predictions: list[ReceiptRef] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Row-Level Domain Models (1:1 with SQLite Tables)
# ---------------------------------------------------------------------------


class Project(BaseModel):
    id: str
    title: str
    work_type: WorkType
    fandom_context: str = ""
    scale_preset: ScalePreset
    sim_day: int = Field(default=0, ge=0)
    last_chapter_num: int = Field(default=0, ge=0)
    last_chapter_sim_day: int = Field(default=0, ge=0)
    dynamics: ProjectDynamics
    historical_signals: HistoricalSignals = Field(default_factory=HistoricalSignals)
    created_at: str | None = None


class Chapter(BaseModel):
    id: str
    project_id: str
    chapter_num: int = Field(ge=1)
    title: str
    raw_text: str
    word_count: int = Field(ge=0)
    author_note: str = ""
    signals: StorySignals = Field(default_factory=StorySignals)
    metrics: ChapterMetrics = Field(default_factory=ChapterMetrics)
    published_sim_day: int = Field(ge=0)


class ChapterDraft(BaseModel):
    id: str
    project_id: str
    order_index: int = Field(ge=0)
    title: str
    raw_text: str
    word_count: int = Field(ge=0)
    author_note: str = ""
    created_at: str | None = None


class Space(BaseModel):
    project_id: str
    space_id: str
    platform_id: str
    display_name: str
    is_default: bool = True
    is_active: bool = True
    created_sim_day: int = Field(default=0, ge=0)
    founding_context: str = ""
    local_culture_note: str = ""

    @model_validator(mode="after")
    def _validate_space_prefix(self) -> Space:
        expected_prefix = f"{self.platform_id}:"
        if not self.space_id.startswith(expected_prefix):
            raise ValueError(
                f"space_id {self.space_id!r} must be prefixed with {expected_prefix!r}"
            )
        return self


class User(BaseModel):
    id: str
    project_id: str
    handle: str
    display_name: str
    account_role: AccountRole = "sim"
    joined_chapter: int = Field(default=0, ge=0)
    joined_sim_day: int = Field(default=0, ge=0)
    is_dormant: bool = False
    is_mod_spaces: list[str] = Field(default_factory=list)
    reputation_score: float = 0.0
    activity_drive: float = Field(default=0.5, ge=0.0, le=1.0)
    identity_anchor: str = ""
    style_fingerprint: str = ""
    temperament: UserTemperament | None = None
    reading_state: ReadingState | None = None
    current_lenses: list[str] = Field(default_factory=list, max_length=3)
    personal_history: list[str] = Field(default_factory=list, max_length=4)
    active_platforms: list[str] = Field(default_factory=list)
    active_spaces: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_role_fields(self) -> User:
        if self.account_role == "sim":
            if self.temperament is None:
                raise ValueError("sim users must define temperament")
            if self.reading_state is None:
                raise ValueError("sim users must define reading_state")
        return self


class UserRelationship(BaseModel):
    project_id: str
    user_a_id: str
    user_b_id: str
    interaction_count: int = Field(default=1, ge=1)
    affinity: float = Field(default=0.0, ge=-1.0, le=1.0)
    memory_note: str
    last_sim_day: int = Field(ge=0)

    @model_validator(mode="after")
    def _validate_no_self_tie(self) -> UserRelationship:
        if self.user_a_id == self.user_b_id:
            raise ValueError("user_a_id and user_b_id must not be equal")
        return self


class SimulationTick(BaseModel):
    id: str
    project_id: str
    tick_type: TickType
    status: TickStatus = "running"
    last_completed_stage: str = ""
    start_sim_day: int = Field(ge=0)
    sim_day: int = Field(ge=0)
    clock_advanced: bool = False
    chapter_num: int | None = None
    metadata: TickMetadata = Field(default_factory=TickMetadata)
    created_at: str | None = None

    @model_validator(mode="after")
    def _validate_stage(self) -> SimulationTick:
        if self.last_completed_stage != "":
            valid = CANONICAL_STAGES[self.tick_type]
            if self.last_completed_stage not in valid:
                raise ValueError(
                    f"Invalid stage {self.last_completed_stage!r} for tick_type={self.tick_type!r}; "
                    f"expected one of {valid}"
                )
        return self


class ContentNode(BaseModel):
    id: str
    project_id: str
    platform_id: str
    space_id: str
    parent_id: str | None = None
    root_id: str
    node_type: NodeType
    author_id: str
    tick_id: str
    stage: str
    sim_day: int = Field(ge=0)
    sim_timestamp: str
    payload: ContentNodePayload
    metrics: ContentNodeMetrics = Field(default_factory=ContentNodeMetrics)
    status: NodeStatus = "active"

    @model_validator(mode="after")
    def _validate_graph_and_status(self) -> ContentNode:
        expected_prefix = f"{self.platform_id}:"
        if not self.space_id.startswith(expected_prefix):
            raise ValueError(
                f"space_id {self.space_id!r} must be prefixed with {expected_prefix!r}"
            )

        if self.node_type == "reply":
            if self.parent_id is None:
                raise ValueError("reply nodes must have a non-None parent_id")
            if self.parent_id == self.id:
                raise ValueError("reply nodes cannot have parent_id == id")
        elif self.node_type in ROOT_AND_QUOTE_NODE_TYPES:
            if self.parent_id is not None:
                raise ValueError(f"{self.node_type} nodes must have parent_id == None")
            if self.root_id != self.id:
                raise ValueError(f"{self.node_type} nodes must have root_id == id")
        elif self.node_type == "mod_notice":
            if self.parent_id is None and self.root_id != self.id:
                raise ValueError("root mod_notice nodes must have root_id == id")

        if self.status == "locked":
            if self.id != self.root_id or self.parent_id is not None:
                raise ValueError("status='locked' may only be applied to root nodes")

        return self


class ZeitgeistRecord(BaseModel):
    project_id: str
    updated_sim_day: int = Field(ge=0)
    state: ZeitgeistState = Field(default_factory=ZeitgeistState)


class FandomEra(BaseModel):
    id: str
    project_id: str
    era_index: int = Field(ge=0)
    title: str
    chapter_range: str
    sim_day_range: str
    summary: str
