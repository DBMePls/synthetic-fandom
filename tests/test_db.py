from __future__ import annotations

import sqlite3

import pytest

from backend.core.db import Database
from backend.core.models import (
    ContentNodeMetrics,
    UserRelationship,
)
from tests.conftest import make_content_node, make_sim_user


def test_schema_tables_indexes_and_foreign_keys(tmp_db: Database) -> None:
    with tmp_db.connect() as conn:
        fk_on = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        assert fk_on == 1

        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        expected_tables = {
            "projects",
            "chapters",
            "spaces",
            "users",
            "user_relationships",
            "simulation_ticks",
            "content_nodes",
            "zeitgeist_state",
            "fandom_eras",
        }
        assert expected_tables.issubset(tables)

        indexes = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        assert {
            "idx_content_nodes_tick_stage",
            "idx_content_nodes_root",
            "idx_content_nodes_author_day",
        }.issubset(indexes)


def test_create_project_atomic_seeding(tmp_db: Database) -> None:
    project = tmp_db.create_project(
        title="Ashes of Meridian!",
        work_type="original",
        scale_preset="obscure",
    )
    assert project.dynamics.visibility < 0.20
    assert project.historical_signals.chapters_seen == 0

    spaces = tmp_db.list_spaces(project.id)
    space_ids = {s.space_id for s in spaces}
    assert space_ids == {"pwitter:global", "veddit:v/ashes_of_meridian"}

    sys_user = tmp_db.get_system_user(project.id)
    assert sys_user.account_role == "system"
    assert sys_user.temperament is None
    assert sys_user.reading_state is None

    author = tmp_db.get_human_author(project.id)
    assert author.account_role == "human_author"
    assert author.temperament is None
    assert author.reading_state is None

    zg = tmp_db.get_zeitgeist(project.id)
    assert zg is not None
    assert zg.updated_sim_day == 0
    assert zg.state.known_figures == []


def test_composite_fk_rejects_unknown_or_cross_project_space(tmp_db: Database) -> None:
    p1 = tmp_db.create_project("Story One", "original", "niche")
    p2 = tmp_db.create_project("Story Two", "original", "niche")
    u1 = tmp_db.insert_user(make_sim_user(p1.id, "reader_a"))
    tick = tmp_db.create_tick(p1.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    bad_node = make_content_node(
        p1,
        tick,
        u1.id,
        platform_id="veddit",
        space_id="veddit:v/story_two",  # belongs to p2, not p1!
        node_type="thread",
        title="Cross-project",
    )
    with pytest.raises(sqlite3.IntegrityError):
        tmp_db.insert_content_nodes([bad_node])


def test_non_sim_protection_and_dormant_mod_clearing(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    sys_user = tmp_db.get_system_user(p.id)
    author = tmp_db.get_human_author(p.id)

    with pytest.raises(ValueError):
        tmp_db.update_sim_user(p.id, sys_user.id, reputation_score=10.0)
    with pytest.raises(ValueError):
        tmp_db.update_sim_user(p.id, author.id, is_dormant=True)

    sim_u = tmp_db.insert_user(
        make_sim_user(p.id, "mod_reader", is_mod_spaces=["veddit:v/story"])
    )
    updated = tmp_db.update_sim_user(p.id, sim_u.id, is_dormant=True)
    assert updated.is_dormant is True
    assert updated.is_mod_spaces == []


def test_relationships_enforcement_and_top6_pruning(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    author = tmp_db.get_human_author(p.id)
    u_a = tmp_db.insert_user(make_sim_user(p.id, "user_a"))
    others = [
        tmp_db.insert_user(make_sim_user(p.id, f"other_{i}")) for i in range(7)
    ]

    # non-sim user_a rejected
    with pytest.raises(ValueError):
        tmp_db.upsert_relationship(
            UserRelationship(
                project_id=p.id,
                user_a_id=author.id,
                user_b_id=u_a.id,
                memory_note="invalid",
                last_sim_day=1,
            )
        )

    # sim -> human_author allowed
    tmp_db.upsert_relationship(
        UserRelationship(
            project_id=p.id,
            user_a_id=u_a.id,
            user_b_id=author.id,
            interaction_count=10,
            affinity=0.8,
            memory_note="respects author",
            last_sim_day=1,
        )
    )

    for idx, other in enumerate(others):
        tmp_db.upsert_relationship(
            UserRelationship(
                project_id=p.id,
                user_a_id=u_a.id,
                user_b_id=other.id,
                interaction_count=idx + 1,
                affinity=0.2,
                memory_note=f"tie {idx}",
                last_sim_day=1,
            )
        )

    deleted = tmp_db.prune_relationships_for_user(p.id, u_a.id, limit=6)
    assert deleted == 2
    remaining = tmp_db.list_relationships_for_user(p.id, u_a.id)
    assert len(remaining) == 6
    assert remaining[0].user_b_id == author.id


def test_commit_stage_nodes_topological_order_and_rollback(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(make_sim_user(p.id, "u1"))
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    root = make_content_node(p, tick, u1.id, node_id="root1", stage="wave_1a")
    child = make_content_node(
        p, tick, u1.id, node_id="child1", node_type="reply", parent_id="root1", root_id="root1", stage="wave_1a"
    )
    grandchild = make_content_node(
        p, tick, u1.id, node_id="grand1", node_type="reply", parent_id="child1", root_id="root1", stage="wave_1a"
    )

    # Pass intentionally reversed [grandchild, child, root]
    tmp_db.commit_stage_nodes(tick.id, "wave_1a", [grandchild, child, root])
    assert tmp_db.get_tick(tick.id).last_completed_stage == "wave_1a"
    assert len(tmp_db.list_content_nodes(p.id, tick_id=tick.id)) == 3

    # Verify atomic rollback if status_update fails mid-transaction (attempting to lock a reply)
    extra = make_content_node(p, tick, u1.id, node_id="root2", stage="wave_1b")
    with pytest.raises(ValueError):
        tmp_db.commit_stage_nodes(
            tick.id,
            "wave_1b",
            [extra],
            status_updates={"child1": "locked"},
        )
    assert tmp_db.get_content_node(p.id, "root2") is None
    assert tmp_db.get_tick(tick.id).last_completed_stage == "wave_1a"


def test_cleanup_orphaned_stage_nodes_deep_tree(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(make_sim_user(p.id, "u1"))
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    w1 = make_content_node(p, tick, u1.id, node_id="w1_root", stage="wave_1a")
    tmp_db.commit_stage_nodes(tick.id, "wave_1a", [w1])

    # Simulate orphaned 4-level deep reply chain written in wave_2a without advancing checkpoint
    r1 = make_content_node(p, tick, u1.id, node_id="r1", node_type="reply", parent_id="w1_root", root_id="w1_root", stage="wave_2a")
    r2 = make_content_node(p, tick, u1.id, node_id="r2", node_type="reply", parent_id="r1", root_id="w1_root", stage="wave_2a")
    r3 = make_content_node(p, tick, u1.id, node_id="r3", node_type="reply", parent_id="r2", root_id="w1_root", stage="wave_2a")
    r4 = make_content_node(p, tick, u1.id, node_id="r4", node_type="reply", parent_id="r3", root_id="w1_root", stage="wave_2a")
    tmp_db.insert_content_nodes([r1, r2, r3, r4])

    deleted = tmp_db.cleanup_orphaned_stage_nodes(tick.id, last_completed_stage="wave_1a")
    assert deleted == 4
    remaining = tmp_db.list_content_nodes(p.id, tick_id=tick.id)
    assert [n.id for n in remaining] == ["w1_root"]


def test_status_guards_ancestor_chain_and_self_memory(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    u1 = tmp_db.insert_user(make_sim_user(p.id, "u1"))
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    root = make_content_node(
        p, tick, u1.id, node_id="t_root", platform_id="veddit", space_id="veddit:v/story", node_type="thread", title="Title", stage="wave_1a"
    )
    c1 = make_content_node(
        p, tick, u1.id, node_id="c1", platform_id="veddit", space_id="veddit:v/story", node_type="reply", parent_id="t_root", root_id="t_root", stage="wave_2a"
    )
    c2 = make_content_node(
        p, tick, u1.id, node_id="c2", platform_id="veddit", space_id="veddit:v/story", node_type="reply", parent_id="c1", root_id="t_root", stage="wave_2b"
    )
    tmp_db.insert_content_nodes([root, c1, c2])

    # Ancestor chain order
    chain = tmp_db.get_ancestor_chain(p.id, "c2")
    assert [n.id for n in chain] == ["t_root", "c1", "c2"]

    # Root-only lock guard
    with pytest.raises(ValueError):
        tmp_db.update_node_status(p.id, "c1", "locked")
    tmp_db.update_node_status(p.id, "t_root", "locked")

    # Reply to locked root or child under locked root fails
    bad_reply = make_content_node(
        p, tick, u1.id, node_id="c3", platform_id="veddit", space_id="veddit:v/story", node_type="reply", parent_id="c2", root_id="t_root", stage="wave_2b"
    )
    with pytest.raises(ValueError):
        tmp_db.insert_content_nodes([bad_reply])

    # mod_notice on locked thread succeeds
    mod_note = make_content_node(
        p, tick, u1.id, node_id="mn1", platform_id="veddit", space_id="veddit:v/story", node_type="mod_notice", parent_id="t_root", root_id="t_root", stage="mod_action"
    )
    tmp_db.insert_content_nodes([mod_note])

    # Quote of locked node succeeds
    q_locked = make_content_node(
        p, tick, u1.id, node_id="q1", platform_id="pwitter", space_id="pwitter:global", node_type="quote", quoted_node_id="t_root", stage="wave_3"
    )
    tmp_db.insert_content_nodes([q_locked])

    # Quote of removed node fails
    tmp_db.update_node_status(p.id, "c1", "removed")
    q_removed = make_content_node(
        p, tick, u1.id, node_id="q2", platform_id="pwitter", space_id="pwitter:global", node_type="quote", quoted_node_id="c1", stage="wave_3"
    )
    with pytest.raises(ValueError):
        tmp_db.insert_content_nodes([q_removed])

    # Self-memory excludes megathreads and mod_notice
    mega = make_content_node(
        p, tick, u1.id, node_id="mega1", platform_id="veddit", space_id="veddit:v/story", node_type="thread", title="[Discussion]", is_megathread=True, stage="megathread"
    )
    tmp_db.insert_content_nodes([mega])
    recent = tmp_db.get_recent_user_nodes(p.id, u1.id, limit=10, exclude_megathreads_and_mod=True)
    recent_ids = {n.id for n in recent}
    assert "mega1" not in recent_ids
    assert "mn1" not in recent_ids
    assert "q1" in recent_ids


def test_complete_tick_clock_advanced_idempotency(tmp_db: Database) -> None:
    p = tmp_db.create_project("Story", "original", "mid")
    tick = tmp_db.create_tick(p.id, "chapter_drop", start_sim_day=0, sim_day=1, chapter_num=1)

    t_done = tmp_db.complete_tick(tick.id, advance_project_clock=True)
    assert t_done.status == "completed"
    assert t_done.clock_advanced is True
    assert tmp_db.get_project(p.id).sim_day == 1

    # Manually advance project sim_day to 5, then re-call complete_tick -> must NOT overwrite
    tmp_db.update_project_chapter_state(p.id, sim_day=5, last_chapter_num=1, last_chapter_sim_day=0)
    tmp_db.complete_tick(tick.id, advance_project_clock=True)
    assert tmp_db.get_project(p.id).sim_day == 5
