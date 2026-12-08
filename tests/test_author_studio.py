from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.agents.llm_router import LLMRouter, LLMRouterConfig
from backend.core.db import Database
from backend.core.importer import split_manuscript_into_chapters
from backend.main import create_app
from tests.conftest import make_content_node, make_sim_user
from tests.test_engine import _FullEngineMockAdapter


def test_split_manuscript_into_chapters_variants() -> None:
    # 1. Standard Chapter headings
    text = (
        "Chapter 1: The Arrival\n"
        "Rain fell over the iron docks as the ship came in.\n\n"
        "CHAPTER 2 - The Bell\n"
        "A single bell rang three times across the valley.\n\n"
        "Ch. 3: Aftermath\n"
        "Nobody spoke until morning."
    )
    parts = split_manuscript_into_chapters(text)
    assert len(parts) == 3
    assert parts[0]["title"] == "Chapter 1: The Arrival"
    assert "iron docks" in parts[0]["raw_text"]
    assert parts[1]["title"] == "CHAPTER 2 - The Bell"
    assert parts[2]["title"] == "Ch. 3: Aftermath"

    # 2. Markdown H1/H2 headings
    md_text = "# First Act\nOpening scene prose.\n\n## Second Act\nMiddle scene prose."
    md_parts = split_manuscript_into_chapters(md_text)
    assert len(md_parts) == 2
    assert md_parts[0]["title"] == "First Act"
    assert md_parts[1]["title"] == "Second Act"

    # 3. Divider lines
    div_text = "First chunk of prose.\n===\nSecond chunk of prose.\n===\nThird chunk."
    div_parts = split_manuscript_into_chapters(div_text)
    assert len(div_parts) == 3
    assert div_parts[0]["title"] == "Chapter 1"
    assert "Second chunk" in div_parts[1]["raw_text"]

    # 4. Custom regex & invalid regex
    custom = split_manuscript_into_chapters(
        "Intro prose.\n@@SCENE@@\nNext scene prose.",
        delimiter_regex=r"^@@SCENE@@$",
    )
    assert len(custom) == 2
    with pytest.raises(ValueError, match="Invalid delimiter_regex"):
        split_manuscript_into_chapters("Some text", delimiter_regex="[unclosed")

    # 5. Single-chapter fallback
    single = split_manuscript_into_chapters("Just one unbroken block of prose.")
    assert len(single) == 1
    assert single[0]["title"] == "Chapter 1"
    assert single[0]["word_count"] == 6


class _CountingMockAdapter(_FullEngineMockAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.call_count = 0

    async def generate(self, *args, **kwargs):
        self.call_count += 1
        return await super().generate(*args, **kwargs)


def test_draft_queue_silent_publish_and_post_canon(tmp_path: Path) -> None:
    db_file = tmp_path / "studio_post_canon.db"
    adapter = _CountingMockAdapter()
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=adapter,
    )
    app = create_app(db_path=db_file, router=router)
    client = TestClient(app)

    proj_id = client.post(
        "/api/projects",
        json={"title": "Post Canon Epic", "work_type": "original", "scale_preset": "niche"},
    ).json()["id"]

    # Preview split & bulk queue 3 drafts
    manuscript = (
        "Chapter 1: Sparks\nFirst chapter verbatim canon text.\n\n"
        "Chapter 2: Smoke\nSecond chapter verbatim canon text.\n\n"
        "Chapter 3: Wildfire\nThird chapter verbatim canon text."
    )
    split_resp = client.post(
        f"/api/projects/{proj_id}/drafts/preview-split",
        json={"raw_text": manuscript},
    )
    assert split_resp.status_code == 200
    preview = split_resp.json()["chapters"]
    assert len(preview) == 3

    created_drafts = client.post(
        f"/api/projects/{proj_id}/drafts",
        json={"drafts": preview},
    )
    assert created_drafts.status_code == 201
    drafts = created_drafts.json()
    assert len(drafts) == 3

    # Unpublished drafts stay strictly separate from published chapters
    assert client.get(f"/api/projects/{proj_id}/chapters").json() == []

    # Edit & reorder drafts
    edited = client.patch(
        f"/api/projects/{proj_id}/drafts/{drafts[0]['id']}",
        json={"title": "Chapter 1: First Spark"},
    )
    assert edited.status_code == 200
    assert edited.json()["title"] == "Chapter 1: First Spark"

    reordered = client.put(
        f"/api/projects/{proj_id}/drafts/reorder",
        json={"draft_ids": [drafts[1]["id"], drafts[0]["id"], drafts[2]["id"]]},
    )
    assert reordered.status_code == 200
    assert [d["id"] for d in reordered.json()] == [
        drafts[1]["id"],
        drafts[0]["id"],
        drafts[2]["id"],
    ]

    # Reorder back and test single silent publish (ZERO LLM calls)
    client.put(
        f"/api/projects/{proj_id}/drafts/reorder",
        json={"draft_ids": [drafts[0]["id"], drafts[1]["id"], drafts[2]["id"]]},
    )
    calls_before = adapter.call_count
    silent_pub = client.post(
        f"/api/projects/{proj_id}/drafts/{drafts[0]['id']}/publish",
        json={"simulate": False},
    )
    assert silent_pub.status_code == 200
    assert silent_pub.json()["tick"] is None
    assert silent_pub.json()["chapter"]["chapter_num"] == 1
    assert adapter.call_count == calls_before  # 0 LLM calls!
    assert len(client.get(f"/api/projects/{proj_id}/drafts").json()) == 2

    # Post-Canon publish remaining 2 drafts (Ch 2 silent + Ch 3 simulated)
    pc_resp = client.post(
        f"/api/projects/{proj_id}/drafts/post-canon",
        json={"days_between_chapters": 4},
    )
    assert pc_resp.status_code == 200
    pc_data = pc_resp.json()
    assert len(pc_data["silent_chapters"]) == 1
    assert pc_data["silent_chapters"][0]["chapter_num"] == 2
    assert pc_data["final_chapter"]["chapter_num"] == 3
    assert pc_data["tick"]["status"] == "completed"
    # Queue is now empty & full initial cast spawned on Ch 3
    assert client.get(f"/api/projects/{proj_id}/drafts").json() == []
    sim_users = client.get(f"/api/projects/{proj_id}/users?role=sim").json()
    assert len(sim_users) >= 8


def test_project_edit_delete_chapter_edit_rewind_and_own_node_delete(
    tmp_path: Path,
) -> None:
    db_file = tmp_path / "studio_edit_delete.db"
    router = LLMRouter(
        LLMRouterConfig(min_explicit_cache_tokens=1000, retry_base_delay_seconds=0.0),
        gemini_adapter=_FullEngineMockAdapter(),
    )
    app = create_app(db_path=db_file, router=router)
    client = TestClient(app)

    proj_id = client.post(
        "/api/projects",
        json={"title": "Editable Story", "work_type": "original", "scale_preset": "obscure"},
    ).json()["id"]

    # Edit project before Ch 1 (scale_preset updates initial dynamics prior)
    upd_proj = client.patch(
        f"/api/projects/{proj_id}",
        json={"title": "Renamed Epic", "scale_preset": "niche"},
    )
    assert upd_proj.status_code == 200
    assert upd_proj.json()["title"] == "Renamed Epic"
    assert upd_proj.json()["scale_preset"] == "niche"

    # Publish Ch 1 & Ch 2
    r1 = client.post(
        f"/api/projects/{proj_id}/chapters",
        json={"title": "Ch One", "raw_text": "Chapter one prose here."},
    )
    assert r1.status_code == 201
    r2 = client.post(
        f"/api/projects/{proj_id}/chapters",
        json={"title": "Ch Two", "raw_text": "Chapter two prose here."},
    )
    assert r2.status_code == 201

    # Edit published chapter 1
    ch_edit = client.patch(
        f"/api/projects/{proj_id}/chapters/1",
        json={"title": "Ch One (Revised)", "raw_text": "Revised chapter one prose with more words."},
    )
    assert ch_edit.status_code == 200
    assert ch_edit.json()["title"] == "Ch One (Revised)"
    assert ch_edit.json()["word_count"] == 7

    # Test own-node delete: leaf hard-delete vs parent-with-replies soft-remove
    detail = client.get(f"/api/projects/{proj_id}").json()
    author_id = detail["human_accounts"][0]["id"]
    db = Database(db_file)
    proj = db.get_project(proj_id)
    ticks = db.list_ticks(proj_id)
    sim_u = db.list_sim_users(proj_id)[0]

    human_parent = make_content_node(
        proj, ticks[0], author_id, node_id="h_parent", body="Author root post"
    )
    sim_child = make_content_node(
        proj,
        ticks[0],
        sim_u.id,
        node_id="s_child",
        node_type="reply",
        parent_id="h_parent",
        root_id="h_parent",
        body="Sim reply to author",
    )
    human_leaf = make_content_node(
        proj,
        ticks[0],
        author_id,
        node_id="h_leaf",
        node_type="reply",
        parent_id="h_parent",
        root_id="h_parent",
        body="Author leaf reply",
    )
    db.insert_content_nodes([human_parent, sim_child, human_leaf])
    db.update_node_metrics(
        proj_id,
        "h_parent",
        human_parent.metrics.model_copy(update={"replies_count": 2}),
    )

    # Reject deleting sim user's node
    assert (
        client.delete(
            f"/api/projects/{proj_id}/nodes/s_child?actor_id={author_id}"
        ).status_code
        == 400
    )

    # Hard-delete leaf human node -> decrements parent replies_count
    del_leaf = client.delete(
        f"/api/projects/{proj_id}/nodes/h_leaf?actor_id={author_id}"
    )
    assert del_leaf.status_code == 200
    assert del_leaf.json()["mode"] == "hard"
    assert db.get_content_node(proj_id, "h_leaf") is None
    assert db.get_content_node(proj_id, "h_parent").metrics.replies_count == 1

    # Soft-remove human node that has a child reply
    del_parent = client.delete(
        f"/api/projects/{proj_id}/nodes/h_parent?actor_id={author_id}"
    )
    assert del_parent.status_code == 200
    assert del_parent.json()["mode"] == "soft_removed"
    assert db.get_content_node(proj_id, "h_parent").status == "removed"

    # Rewind Ch 2 -> Ch 1 (clamps ReadingState cleanly)
    rewind2 = client.delete(f"/api/projects/{proj_id}/chapters/latest")
    assert rewind2.status_code == 200
    assert rewind2.json()["deleted_chapter_num"] == 2
    assert rewind2.json()["project"]["last_chapter_num"] == 1
    for u in db.list_sim_users(proj_id, active_only=False):
        assert u.reading_state is not None
        u.reading_state.validate_against_chapter(1)

    # Rewind Ch 1 -> Ch 0 (clean reset, zero ReadingState validator errors!)
    rewind1 = client.delete(f"/api/projects/{proj_id}/chapters/latest")
    assert rewind1.status_code == 200
    assert rewind1.json()["deleted_chapter_num"] == 1
    assert rewind1.json()["project"]["last_chapter_num"] == 0
    for u in db.list_sim_users(proj_id, active_only=False):
        assert u.reading_state is not None
        u.reading_state.validate_against_chapter(0)

    # Cascading project delete under PRAGMA foreign_keys = ON
    del_proj = client.delete(f"/api/projects/{proj_id}")
    assert del_proj.status_code == 200
    assert client.get(f"/api/projects/{proj_id}").status_code == 404
