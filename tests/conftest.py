from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from backend.core.db import Database
from backend.core.models import (
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    NodeStatus,
    NodeType,
    Project,
    ReadingState,
    SimulationTick,
    User,
    UserTemperament,
)


@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    db = Database(tmp_path / "test.db")
    db.init_schema()
    return db


def make_sim_user(
    project_id: str,
    handle: str = "reader_one",
    *,
    user_id: str | None = None,
    display_name: str = "Reader One",
    reading_state: ReadingState | None = None,
    temperament: UserTemperament | None = None,
    is_mod_spaces: list[str] | None = None,
    active_platforms: list[str] | None = None,
    active_spaces: list[str] | None = None,
) -> User:
    return User(
        id=user_id or uuid.uuid4().hex,
        project_id=project_id,
        handle=handle,
        display_name=display_name,
        account_role="sim",
        joined_chapter=1,
        joined_sim_day=0,
        is_mod_spaces=is_mod_spaces or [],
        temperament=temperament or UserTemperament(),
        reading_state=reading_state
        or ReadingState(status="caught_up", last_chapter_read=1, attention=0.6),
        active_platforms=active_platforms or ["pwitter"],
        active_spaces=active_spaces or ["pwitter:global"],
    )


def make_content_node(
    project: Project,
    tick: SimulationTick,
    author_id: str,
    *,
    node_id: str | None = None,
    platform_id: str = "pwitter",
    space_id: str = "pwitter:global",
    node_type: NodeType = "post",
    parent_id: str | None = None,
    root_id: str | None = None,
    stage: str = "wave_1a",
    body: str = "Initial reaction text.",
    title: str | None = None,
    quoted_node_id: str | None = None,
    is_megathread: bool = False,
    status: NodeStatus = "active",
    sim_day: int = 0,
    sim_timestamp: str = "Day 0 10:00",
) -> ContentNode:
    nid = node_id or uuid.uuid4().hex
    resolved_root = root_id if root_id is not None else nid
    return ContentNode(
        id=nid,
        project_id=project.id,
        platform_id=platform_id,
        space_id=space_id,
        parent_id=parent_id,
        root_id=resolved_root,
        node_type=node_type,
        author_id=author_id,
        tick_id=tick.id,
        stage=stage,
        sim_day=sim_day,
        sim_timestamp=sim_timestamp,
        payload=ContentNodePayload(
            title=title,
            body=body,
            tags=["Plot", "  pacing ", "plot"],
            quoted_node_id=quoted_node_id,
            is_megathread=is_megathread,
        ),
        metrics=ContentNodeMetrics(likes=1, views=10, replies_count=0),
        status=status,
    )
