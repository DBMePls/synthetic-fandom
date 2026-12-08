from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.core.models import (
    ChapterMetrics,
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    HistoricalSignals,
    MemeEntry,
    ProjectDynamics,
    ReadingState,
    ReceiptRef,
    SimulationTick,
    Space,
    StorySignals,
    TickMetadata,
    User,
    UserRelationship,
    UserTemperament,
    ZeitgeistState,
    default_dynamics_for_scale,
)


def test_json_models_round_trip() -> None:
    dyn = default_dynamics_for_scale("obscure")
    assert dyn.visibility < 0.20
    assert ProjectDynamics.model_validate_json(dyn.model_dump_json()) == dyn

    sig = StorySignals(
        tone_maturity=0.7,
        volatility_potential=0.6,
        pacing_tempo=0.4,
        hook_categories=["mystery", "ensemble"],
        demographic_attractors={"slow_burn": 0.8},
        drift_score=0.0,
    )
    assert StorySignals.model_validate_json(sig.model_dump_json()) == sig

    hist = HistoricalSignals()
    assert HistoricalSignals.model_validate_json(hist.model_dump_json()) == hist

    ch_m = ChapterMetrics(views=100, likes=25, bookmarks=8, drop_offs=3)
    assert ChapterMetrics.model_validate_json(ch_m.model_dump_json()) == ch_m

    meta = TickMetadata(days_since_last_chapter=3, cadence_trend="steady")
    assert TickMetadata.model_validate_json(meta.model_dump_json()) == meta

    zg = ZeitgeistState(
        dominant_vibe="curious",
        active_memes_with_age=[
            MemeEntry(id="m1", phrase="exact phrase", origin_chapter=1, age_ticks=2)
        ],
        iconic_moments=[
            ReceiptRef(node_id="n1", author_handle="u1", chapter_num=1, note="notable post")
        ],
    )
    assert ZeitgeistState.model_validate_json(zg.model_dump_json()) == zg


def test_payload_tag_normalization_and_extra_forbid() -> None:
    payload = ContentNodePayload(body="hello", tags=["  TagA ", "tagb", "taga", ""])
    assert payload.tags == ["taga", "tagb"]

    with pytest.raises(ValidationError):
        ContentNodeMetrics.model_validate({"likes": 1, "unknown_field": 99})


def test_reading_state_invariants_and_chapter_bounds() -> None:
    # osmosis_only must be 0
    ReadingState(status="osmosis_only", last_chapter_read=0)
    with pytest.raises(ValidationError):
        ReadingState(status="osmosis_only", last_chapter_read=1)

    # dropped_lurking must be >= 1
    rs_drop = ReadingState(status="dropped_lurking", last_chapter_read=1)
    rs_drop.validate_against_chapter(1)
    rs_drop.validate_against_chapter(3)
    with pytest.raises(ValidationError):
        ReadingState(status="dropped_lurking", last_chapter_read=0)

    # caught_up must be >= 1 and == N
    rs_cu = ReadingState(status="caught_up", last_chapter_read=3)
    rs_cu.validate_against_chapter(3)
    with pytest.raises(ValueError):
        rs_cu.validate_against_chapter(4)
    with pytest.raises(ValidationError):
        ReadingState(status="caught_up", last_chapter_read=0)

    # behind allows 0..N-1
    rs_b0 = ReadingState(status="behind", last_chapter_read=0)
    rs_b0.validate_against_chapter(1)
    rs_b2 = ReadingState(status="behind", last_chapter_read=2)
    rs_b2.validate_against_chapter(3)
    with pytest.raises(ValueError):
        rs_b2.validate_against_chapter(2)


def test_user_role_and_caps() -> None:
    # non-sim allows None temperament and reading_state
    sys_user = User(
        id="u_sys",
        project_id="p1",
        handle="system",
        display_name="System",
        account_role="system",
    )
    assert sys_user.temperament is None
    assert sys_user.reading_state is None

    # sim requires both temperament and reading_state
    with pytest.raises(ValidationError):
        User(
            id="u_sim",
            project_id="p1",
            handle="r1",
            display_name="R1",
            account_role="sim",
        )

    # caps: current_lenses <= 3, personal_history <= 4
    with pytest.raises(ValidationError):
        User(
            id="u_sim2",
            project_id="p1",
            handle="r2",
            display_name="R2",
            account_role="sim",
            temperament=UserTemperament(),
            reading_state=ReadingState(status="caught_up", last_chapter_read=1),
            current_lenses=["a", "b", "c", "d"],
        )

    with pytest.raises(ValidationError):
        User(
            id="u_sim3",
            project_id="p1",
            handle="r3",
            display_name="R3",
            account_role="sim",
            temperament=UserTemperament(),
            reading_state=ReadingState(status="caught_up", last_chapter_read=1),
            personal_history=["1", "2", "3", "4", "5"],
        )


def test_space_and_content_node_invariants() -> None:
    with pytest.raises(ValidationError):
        Space(
            project_id="p1",
            space_id="wrong:global",
            platform_id="pwitter",
            display_name="Global",
        )

    # reply requires parent_id
    with pytest.raises(ValidationError):
        ContentNode(
            id="n1",
            project_id="p1",
            platform_id="pwitter",
            space_id="pwitter:global",
            parent_id=None,
            root_id="n0",
            node_type="reply",
            author_id="u1",
            tick_id="t1",
            stage="wave_2a",
            sim_day=0,
            sim_timestamp="Day 0 12:00",
            payload=ContentNodePayload(body="reply"),
        )

    # quote must have parent_id=None and root_id==id
    with pytest.raises(ValidationError):
        ContentNode(
            id="n2",
            project_id="p1",
            platform_id="pwitter",
            space_id="pwitter:global",
            parent_id="n0",
            root_id="n0",
            node_type="quote",
            author_id="u1",
            tick_id="t1",
            stage="wave_2a",
            sim_day=0,
            sim_timestamp="Day 0 12:00",
            payload=ContentNodePayload(body="quote", quoted_node_id="n0"),
        )

    # status='locked' rejected on non-root reply
    with pytest.raises(ValidationError):
        ContentNode(
            id="n3",
            project_id="p1",
            platform_id="veddit",
            space_id="veddit:v/test",
            parent_id="root1",
            root_id="root1",
            node_type="reply",
            author_id="u1",
            tick_id="t1",
            stage="wave_2a",
            sim_day=0,
            sim_timestamp="Day 0 12:00",
            payload=ContentNodePayload(body="reply"),
            status="locked",
        )


def test_relationship_and_tick_validators() -> None:
    with pytest.raises(ValidationError):
        UserRelationship(
            project_id="p1",
            user_a_id="u1",
            user_b_id="u1",
            memory_note="self",
            last_sim_day=0,
        )

    with pytest.raises(ValidationError):
        UserRelationship(
            project_id="p1",
            user_a_id="u1",
            user_b_id="u2",
            affinity=1.5,
            memory_note="out of bounds",
            last_sim_day=0,
        )

    tick = SimulationTick(
        id="t1",
        project_id="p1",
        tick_type="chapter_drop",
        last_completed_stage="mod_action",
        start_sim_day=0,
        sim_day=1,
    )
    assert tick.last_completed_stage == "mod_action"

    with pytest.raises(ValidationError):
        SimulationTick(
            id="t2",
            project_id="p1",
            tick_type="time_skip",
            last_completed_stage="wave_1a",
            start_sim_day=0,
            sim_day=7,
        )
