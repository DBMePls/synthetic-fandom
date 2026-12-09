from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from backend.core.models import (
    CANONICAL_STAGES,
    AccountRole,
    Chapter,
    ChapterDraft,
    ChapterMetrics,
    ContentNode,
    ContentNodeMetrics,
    ContentNodePayload,
    FandomEra,
    HistoricalSignals,
    NodeStatus,
    Project,
    ProjectDynamics,
    ReadingState,
    ScalePreset,
    SimulationTick,
    Space,
    StorySignals,
    TickMetadata,
    TickType,
    User,
    UserRelationship,
    UserTemperament,
    WorkType,
    ZeitgeistRecord,
    ZeitgeistState,
    default_dynamics_for_scale,
)
from backend.platforms.base import deduplicate_space_id, render_default_spaces
from backend.platforms.registry import CartridgeRegistry, get_registry

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    work_type TEXT NOT NULL,
    fandom_context TEXT DEFAULT '',
    scale_preset TEXT NOT NULL,
    sim_day INTEGER DEFAULT 0,
    last_chapter_num INTEGER DEFAULT 0,
    last_chapter_sim_day INTEGER DEFAULT 0,
    dynamics_json TEXT NOT NULL,
    historical_signals_json TEXT NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS chapters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    chapter_num INTEGER NOT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    word_count INTEGER NOT NULL,
    author_note TEXT DEFAULT '',
    signals_json TEXT DEFAULT '{}',
    metrics_json TEXT DEFAULT '{}',
    published_sim_day INTEGER NOT NULL,
    UNIQUE(project_id, chapter_num)
);

CREATE TABLE IF NOT EXISTS spaces (
    project_id TEXT NOT NULL REFERENCES projects(id),
    space_id TEXT NOT NULL,
    platform_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    is_default INTEGER DEFAULT 1,
    is_active INTEGER DEFAULT 1,
    created_sim_day INTEGER NOT NULL,
    founding_context TEXT DEFAULT '',
    local_culture_note TEXT DEFAULT '',
    PRIMARY KEY (project_id, space_id)
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    handle TEXT NOT NULL,
    display_name TEXT NOT NULL,
    account_role TEXT DEFAULT 'sim',
    joined_chapter INTEGER NOT NULL,
    joined_sim_day INTEGER NOT NULL,
    is_dormant INTEGER DEFAULT 0,
    is_mod_spaces_json TEXT DEFAULT '[]',
    reputation_score REAL DEFAULT 0.0,
    activity_drive REAL DEFAULT 0.5,
    identity_anchor TEXT DEFAULT '',
    style_fingerprint TEXT DEFAULT '',
    temperament_json TEXT DEFAULT '{}',
    reading_state_json TEXT DEFAULT '{}',
    current_lenses_json TEXT DEFAULT '[]',
    personal_history_json TEXT DEFAULT '[]',
    active_platforms_json TEXT DEFAULT '[]',
    active_spaces_json TEXT DEFAULT '[]',
    UNIQUE(project_id, handle)
);

CREATE TABLE IF NOT EXISTS user_relationships (
    project_id TEXT NOT NULL REFERENCES projects(id),
    user_a_id TEXT NOT NULL REFERENCES users(id),
    user_b_id TEXT NOT NULL REFERENCES users(id),
    interaction_count INTEGER DEFAULT 1,
    affinity REAL DEFAULT 0.0,
    memory_note TEXT NOT NULL,
    last_sim_day INTEGER NOT NULL,
    CHECK (user_a_id != user_b_id),
    PRIMARY KEY (project_id, user_a_id, user_b_id)
);

CREATE TABLE IF NOT EXISTS simulation_ticks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    tick_type TEXT NOT NULL,
    status TEXT DEFAULT 'running',
    last_completed_stage TEXT DEFAULT '',
    start_sim_day INTEGER NOT NULL,
    sim_day INTEGER NOT NULL,
    clock_advanced INTEGER DEFAULT 0,
    chapter_num INTEGER,
    metadata_json TEXT DEFAULT '{}',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS content_nodes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    platform_id TEXT NOT NULL,
    space_id TEXT NOT NULL,
    parent_id TEXT REFERENCES content_nodes(id),
    root_id TEXT REFERENCES content_nodes(id),
    node_type TEXT NOT NULL,
    author_id TEXT NOT NULL REFERENCES users(id),
    tick_id TEXT NOT NULL REFERENCES simulation_ticks(id),
    stage TEXT NOT NULL,
    sim_day INTEGER NOT NULL,
    sim_timestamp TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    status TEXT DEFAULT 'active',
    FOREIGN KEY (project_id, space_id) REFERENCES spaces(project_id, space_id)
);

CREATE INDEX IF NOT EXISTS idx_content_nodes_tick_stage
    ON content_nodes(tick_id, stage);
CREATE INDEX IF NOT EXISTS idx_content_nodes_root
    ON content_nodes(project_id, root_id);
CREATE INDEX IF NOT EXISTS idx_content_nodes_author_day
    ON content_nodes(project_id, author_id, sim_day DESC);

CREATE TABLE IF NOT EXISTS zeitgeist_state (
    project_id TEXT PRIMARY KEY REFERENCES projects(id),
    updated_sim_day INTEGER NOT NULL,
    state_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fandom_eras (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    era_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    chapter_range TEXT NOT NULL,
    sim_day_range TEXT NOT NULL,
    summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chapter_drafts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    order_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL,
    word_count INTEGER NOT NULL,
    author_note TEXT DEFAULT '',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_chapter_drafts_project_order
    ON chapter_drafts(project_id, order_index ASC);
"""


def _new_id() -> str:
    return uuid.uuid4().hex


def _topological_sort_nodes(nodes: list[ContentNode]) -> list[ContentNode]:
    """Order nodes so any parent_id within the same batch appears before its children."""
    by_id = {n.id: n for n in nodes}
    if len(by_id) != len(nodes):
        raise ValueError("Duplicate ContentNode ids in batch")

    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=visited
    ordered: list[ContentNode] = []

    def visit(node: ContentNode) -> None:
        st = state.get(node.id, 0)
        if st == 2:
            return
        if st == 1:
            raise ValueError(f"Cycle detected in ContentNode parent_id chain at {node.id!r}")
        state[node.id] = 1
        if node.parent_id is not None and node.parent_id in by_id:
            visit(by_id[node.parent_id])
        if node.root_id != node.id and node.root_id in by_id:
            visit(by_id[node.root_id])
        state[node.id] = 2
        ordered.append(node)

    for n in nodes:
        visit(n)
    return ordered


class Database:
    def __init__(
        self,
        db_path: str | Path,
        registry: CartridgeRegistry | None = None,
    ) -> None:
        self.db_path = str(db_path)
        self.registry = registry if registry is not None else get_registry()

    def connect(self, *, isolation_level: str | None = "") -> sqlite3.Connection:
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, isolation_level=isolation_level)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect(isolation_level=None)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        conn = self.connect()
        try:
            conn.executescript(SCHEMA_SQL)
            conn.execute("PRAGMA foreign_keys = ON;")
        finally:
            conn.close()

    # -----------------------------------------------------------------------
    # Row Deserializers
    # -----------------------------------------------------------------------

    @staticmethod
    def _row_to_project(row: sqlite3.Row) -> Project:
        return Project(
            id=row["id"],
            title=row["title"],
            work_type=row["work_type"],
            fandom_context=row["fandom_context"],
            scale_preset=row["scale_preset"],
            sim_day=row["sim_day"],
            last_chapter_num=row["last_chapter_num"],
            last_chapter_sim_day=row["last_chapter_sim_day"],
            dynamics=ProjectDynamics.model_validate_json(row["dynamics_json"]),
            historical_signals=HistoricalSignals.model_validate_json(
                row["historical_signals_json"]
            ),
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_chapter(row: sqlite3.Row) -> Chapter:
        return Chapter(
            id=row["id"],
            project_id=row["project_id"],
            chapter_num=row["chapter_num"],
            title=row["title"],
            raw_text=row["raw_text"],
            word_count=row["word_count"],
            author_note=row["author_note"],
            signals=StorySignals.model_validate_json(row["signals_json"] or "{}"),
            metrics=ChapterMetrics.model_validate_json(row["metrics_json"] or "{}"),
            published_sim_day=row["published_sim_day"],
        )

    @staticmethod
    def _row_to_chapter_draft(row: sqlite3.Row) -> ChapterDraft:
        return ChapterDraft(
            id=row["id"],
            project_id=row["project_id"],
            order_index=row["order_index"],
            title=row["title"],
            raw_text=row["raw_text"],
            word_count=row["word_count"],
            author_note=row["author_note"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_space(row: sqlite3.Row) -> Space:
        return Space(
            project_id=row["project_id"],
            space_id=row["space_id"],
            platform_id=row["platform_id"],
            display_name=row["display_name"],
            is_default=bool(row["is_default"]),
            is_active=bool(row["is_active"]),
            created_sim_day=row["created_sim_day"],
            founding_context=row["founding_context"],
            local_culture_note=row["local_culture_note"],
        )

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> User:
        raw_temp = json.loads(row["temperament_json"] or "{}")
        raw_rs = json.loads(row["reading_state_json"] or "{}")
        temperament = UserTemperament.model_validate(raw_temp) if raw_temp else None
        reading_state = ReadingState.model_validate(raw_rs) if raw_rs else None
        return User(
            id=row["id"],
            project_id=row["project_id"],
            handle=row["handle"],
            display_name=row["display_name"],
            account_role=row["account_role"],
            joined_chapter=row["joined_chapter"],
            joined_sim_day=row["joined_sim_day"],
            is_dormant=bool(row["is_dormant"]),
            is_mod_spaces=json.loads(row["is_mod_spaces_json"] or "[]"),
            reputation_score=row["reputation_score"],
            activity_drive=row["activity_drive"],
            identity_anchor=row["identity_anchor"],
            style_fingerprint=row["style_fingerprint"],
            temperament=temperament,
            reading_state=reading_state,
            current_lenses=json.loads(row["current_lenses_json"] or "[]"),
            personal_history=json.loads(row["personal_history_json"] or "[]"),
            active_platforms=json.loads(row["active_platforms_json"] or "[]"),
            active_spaces=json.loads(row["active_spaces_json"] or "[]"),
        )

    @staticmethod
    def _row_to_relationship(row: sqlite3.Row) -> UserRelationship:
        return UserRelationship(
            project_id=row["project_id"],
            user_a_id=row["user_a_id"],
            user_b_id=row["user_b_id"],
            interaction_count=row["interaction_count"],
            affinity=row["affinity"],
            memory_note=row["memory_note"],
            last_sim_day=row["last_sim_day"],
        )

    @staticmethod
    def _row_to_tick(row: sqlite3.Row) -> SimulationTick:
        return SimulationTick(
            id=row["id"],
            project_id=row["project_id"],
            tick_type=row["tick_type"],
            status=row["status"],
            last_completed_stage=row["last_completed_stage"],
            start_sim_day=row["start_sim_day"],
            sim_day=row["sim_day"],
            clock_advanced=bool(row["clock_advanced"]),
            chapter_num=row["chapter_num"],
            metadata=TickMetadata.model_validate_json(row["metadata_json"] or "{}"),
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_content_node(row: sqlite3.Row) -> ContentNode:
        return ContentNode(
            id=row["id"],
            project_id=row["project_id"],
            platform_id=row["platform_id"],
            space_id=row["space_id"],
            parent_id=row["parent_id"],
            root_id=row["root_id"],
            node_type=row["node_type"],
            author_id=row["author_id"],
            tick_id=row["tick_id"],
            stage=row["stage"],
            sim_day=row["sim_day"],
            sim_timestamp=row["sim_timestamp"],
            payload=ContentNodePayload.model_validate_json(row["payload_json"]),
            metrics=ContentNodeMetrics.model_validate_json(row["metrics_json"]),
            status=row["status"],
        )

    @staticmethod
    def _row_to_zeitgeist(row: sqlite3.Row) -> ZeitgeistRecord:
        return ZeitgeistRecord(
            project_id=row["project_id"],
            updated_sim_day=row["updated_sim_day"],
            state=ZeitgeistState.model_validate_json(row["state_json"]),
        )

    @staticmethod
    def _row_to_era(row: sqlite3.Row) -> FandomEra:
        return FandomEra(
            id=row["id"],
            project_id=row["project_id"],
            era_index=row["era_index"],
            title=row["title"],
            chapter_range=row["chapter_range"],
            sim_day_range=row["sim_day_range"],
            summary=row["summary"],
        )

    # -----------------------------------------------------------------------
    # Projects & Atomic Seeding
    # -----------------------------------------------------------------------

    def create_project(
        self,
        title: str,
        work_type: WorkType,
        scale_preset: ScalePreset,
        fandom_context: str = "",
        project_id: str | None = None,
        author_handle: str = "author",
        author_display_name: str = "Author",
    ) -> Project:
        pid = project_id or _new_id()
        dynamics = default_dynamics_for_scale(scale_preset)
        historical_signals = HistoricalSignals()
        zeitgeist = ZeitgeistState()

        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO projects (
                    id, title, work_type, fandom_context, scale_preset,
                    sim_day, last_chapter_num, last_chapter_sim_day,
                    dynamics_json, historical_signals_json
                ) VALUES (?, ?, ?, ?, ?, 0, 0, 0, ?, ?)
                """,
                (
                    pid,
                    title,
                    work_type,
                    fandom_context,
                    scale_preset,
                    dynamics.model_dump_json(),
                    historical_signals.model_dump_json(),
                ),
            )

            for cartridge in self.registry.list_all():
                for rendered in render_default_spaces(cartridge, title):
                    conn.execute(
                        """
                        INSERT INTO spaces (
                            project_id, space_id, platform_id, display_name,
                            is_default, is_active, created_sim_day,
                            founding_context, local_culture_note
                        ) VALUES (?, ?, ?, ?, 1, 1, 0, '', '')
                        """,
                        (
                            pid,
                            rendered["space_id"],
                            cartridge.platform_id,
                            rendered["display_name"],
                        ),
                    )

            for role, handle, display_name in (
                ("system", "system", "System"),
                ("human_author", author_handle, author_display_name),
            ):
                conn.execute(
                    """
                    INSERT INTO users (
                        id, project_id, handle, display_name, account_role,
                        joined_chapter, joined_sim_day, is_dormant,
                        is_mod_spaces_json, reputation_score, activity_drive,
                        identity_anchor, style_fingerprint,
                        temperament_json, reading_state_json,
                        current_lenses_json, personal_history_json,
                        active_platforms_json, active_spaces_json
                    ) VALUES (
                        ?, ?, ?, ?, ?,
                        0, 0, 0,
                        '[]', 0.0, 0.0,
                        '', '',
                        '{}', '{}',
                        '[]', '[]',
                        '[]', '[]'
                    )
                    """,
                    (_new_id(), pid, handle, display_name, role),
                )

            conn.execute(
                """
                INSERT INTO zeitgeist_state (project_id, updated_sim_day, state_json)
                VALUES (?, 0, ?)
                """,
                (pid, zeitgeist.model_dump_json()),
            )

            row = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
            return self._row_to_project(row)

    def get_project(self, project_id: str) -> Project | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            return self._row_to_project(row) if row else None

    def list_projects(self) -> list[Project]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY created_at DESC, id ASC"
            ).fetchall()
            return [self._row_to_project(r) for r in rows]

    def update_project_dynamics(
        self, project_id: str, dynamics: ProjectDynamics
    ) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE projects SET dynamics_json = ? WHERE id = ?",
                (dynamics.model_dump_json(), project_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown project_id: {project_id!r}")

    def update_project_historical_signals(
        self, project_id: str, signals: HistoricalSignals
    ) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                "UPDATE projects SET historical_signals_json = ? WHERE id = ?",
                (signals.model_dump_json(), project_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown project_id: {project_id!r}")

    def update_project_chapter_state(
        self,
        project_id: str,
        *,
        sim_day: int,
        last_chapter_num: int,
        last_chapter_sim_day: int,
    ) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE projects
                SET sim_day = ?, last_chapter_num = ?, last_chapter_sim_day = ?
                WHERE id = ?
                """,
                (sim_day, last_chapter_num, last_chapter_sim_day, project_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown project_id: {project_id!r}")

    # -----------------------------------------------------------------------
    # Chapters
    # -----------------------------------------------------------------------

    def insert_chapter(
        self,
        project_id: str,
        chapter_num: int,
        title: str,
        raw_text: str,
        published_sim_day: int,
        *,
        author_note: str = "",
        signals: StorySignals | None = None,
        metrics: ChapterMetrics | None = None,
        chapter_id: str | None = None,
        word_count: int | None = None,
    ) -> Chapter:
        cid = chapter_id or _new_id()
        wc = word_count if word_count is not None else len(raw_text.split())
        chapter = Chapter(
            id=cid,
            project_id=project_id,
            chapter_num=chapter_num,
            title=title,
            raw_text=raw_text,
            word_count=wc,
            author_note=author_note,
            signals=signals or StorySignals(),
            metrics=metrics or ChapterMetrics(),
            published_sim_day=published_sim_day,
        )
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO chapters (
                    id, project_id, chapter_num, title, raw_text, word_count,
                    author_note, signals_json, metrics_json, published_sim_day
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter.id,
                    chapter.project_id,
                    chapter.chapter_num,
                    chapter.title,
                    chapter.raw_text,
                    chapter.word_count,
                    chapter.author_note,
                    chapter.signals.model_dump_json(),
                    chapter.metrics.model_dump_json(),
                    chapter.published_sim_day,
                ),
            )
        return chapter

    def get_chapter(self, project_id: str, chapter_num: int) -> Chapter | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE project_id = ? AND chapter_num = ?",
                (project_id, chapter_num),
            ).fetchone()
            return self._row_to_chapter(row) if row else None

    def list_chapters(
        self, project_id: str, *, up_to_chapter_num: int | None = None
    ) -> list[Chapter]:
        with self.connect() as conn:
            if up_to_chapter_num is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM chapters
                    WHERE project_id = ? AND chapter_num <= ?
                    ORDER BY chapter_num ASC
                    """,
                    (project_id, up_to_chapter_num),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM chapters
                    WHERE project_id = ?
                    ORDER BY chapter_num ASC
                    """,
                    (project_id,),
                ).fetchall()
            return [self._row_to_chapter(r) for r in rows]

    # -----------------------------------------------------------------------
    # Spaces
    # -----------------------------------------------------------------------

    def create_space(self, space: Space) -> Space:
        with self.transaction() as conn:
            existing_rows = conn.execute(
                "SELECT space_id FROM spaces WHERE project_id = ?",
                (space.project_id,),
            ).fetchall()
            existing_ids = {r["space_id"] for r in existing_rows}
            unique_space_id = deduplicate_space_id(space.space_id, existing_ids)
            final_space = space.model_copy(update={"space_id": unique_space_id})
            conn.execute(
                """
                INSERT INTO spaces (
                    project_id, space_id, platform_id, display_name,
                    is_default, is_active, created_sim_day,
                    founding_context, local_culture_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    final_space.project_id,
                    final_space.space_id,
                    final_space.platform_id,
                    final_space.display_name,
                    int(final_space.is_default),
                    int(final_space.is_active),
                    final_space.created_sim_day,
                    final_space.founding_context,
                    final_space.local_culture_note,
                ),
            )
        return final_space

    def get_space(self, project_id: str, space_id: str) -> Space | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM spaces WHERE project_id = ? AND space_id = ?",
                (project_id, space_id),
            ).fetchone()
            return self._row_to_space(row) if row else None

    def list_spaces(
        self,
        project_id: str,
        *,
        platform_id: str | None = None,
        active_only: bool = True,
    ) -> list[Space]:
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if platform_id is not None:
            clauses.append("platform_id = ?")
            params.append(platform_id)
        if active_only:
            clauses.append("is_active = 1")
        sql = f"SELECT * FROM spaces WHERE {' AND '.join(clauses)} ORDER BY space_id ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_space(r) for r in rows]

    def update_space_culture_note(
        self, project_id: str, space_id: str, local_culture_note: str
    ) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE spaces SET local_culture_note = ?
                WHERE project_id = ? AND space_id = ?
                """,
                (local_culture_note, project_id, space_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown space ({project_id!r}, {space_id!r})")

    # -----------------------------------------------------------------------
    # Users
    # -----------------------------------------------------------------------

    @staticmethod
    def _insert_user_conn(conn: sqlite3.Connection, user: User) -> None:
        temp_json = (
            user.temperament.model_dump_json() if user.temperament is not None else "{}"
        )
        rs_json = (
            user.reading_state.model_dump_json()
            if user.reading_state is not None
            else "{}"
        )
        conn.execute(
            """
            INSERT INTO users (
                id, project_id, handle, display_name, account_role,
                joined_chapter, joined_sim_day, is_dormant,
                is_mod_spaces_json, reputation_score, activity_drive,
                identity_anchor, style_fingerprint,
                temperament_json, reading_state_json,
                current_lenses_json, personal_history_json,
                active_platforms_json, active_spaces_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user.id,
                user.project_id,
                user.handle,
                user.display_name,
                user.account_role,
                user.joined_chapter,
                user.joined_sim_day,
                int(user.is_dormant),
                json.dumps(user.is_mod_spaces),
                user.reputation_score,
                user.activity_drive,
                user.identity_anchor,
                user.style_fingerprint,
                temp_json,
                rs_json,
                json.dumps(user.current_lenses),
                json.dumps(user.personal_history),
                json.dumps(user.active_platforms),
                json.dumps(user.active_spaces),
            ),
        )

    def insert_user(self, user: User) -> User:
        with self.transaction() as conn:
            self._insert_user_conn(conn, user)
        return user

    def insert_users(self, users: list[User]) -> list[User]:
        with self.transaction() as conn:
            for u in users:
                self._insert_user_conn(conn, u)
        return users

    def get_user(self, project_id: str, user_id: str) -> User | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE project_id = ? AND id = ?",
                (project_id, user_id),
            ).fetchone()
            return self._row_to_user(row) if row else None

    def get_user_by_handle(self, project_id: str, handle: str) -> User | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE project_id = ? AND handle = ?",
                (project_id, handle),
            ).fetchone()
            return self._row_to_user(row) if row else None

    def get_system_user(self, project_id: str) -> User:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE project_id = ? AND account_role = 'system' LIMIT 1",
                (project_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No system user found for project {project_id!r}")
            return self._row_to_user(row)

    def get_human_author(self, project_id: str) -> User:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE project_id = ? AND account_role = 'human_author' LIMIT 1",
                (project_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"No human_author user found for project {project_id!r}")
            return self._row_to_user(row)

    def create_burner_account(
        self,
        project_id: str,
        *,
        handle: str,
        display_name: str = "",
    ) -> User:
        project = self.get_project(project_id)
        if project is None:
            raise KeyError(f"Unknown project_id: {project_id!r}")
        clean_handle = handle.strip().lstrip("@")
        if not clean_handle:
            raise ValueError("Burner handle must be non-empty")
        if self.get_user_by_handle(project_id, clean_handle) is not None:
            raise ValueError(
                f"Handle {clean_handle!r} already exists in project {project_id!r}"
            )
        user = User(
            id=_new_id(),
            project_id=project_id,
            handle=clean_handle,
            display_name=display_name.strip() or clean_handle,
            account_role="human_burner",
            joined_chapter=project.last_chapter_num,
            joined_sim_day=project.sim_day,
            is_dormant=False,
            is_mod_spaces=[],
            reputation_score=0.0,
            activity_drive=0.0,
            identity_anchor="",
            style_fingerprint="",
            temperament=None,
            reading_state=None,
            current_lenses=[],
            personal_history=[],
            active_platforms=[],
            active_spaces=[],
        )
        return self.insert_user(user)

    def list_users(
        self,
        project_id: str,
        *,
        account_role: AccountRole | None = None,
        is_dormant: bool | None = None,
    ) -> list[User]:
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if account_role is not None:
            clauses.append("account_role = ?")
            params.append(account_role)
        if is_dormant is not None:
            clauses.append("is_dormant = ?")
            params.append(int(is_dormant))
        sql = f"SELECT * FROM users WHERE {' AND '.join(clauses)} ORDER BY handle ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_user(r) for r in rows]

    def list_sim_users(
        self, project_id: str, *, active_only: bool = True
    ) -> list[User]:
        return self.list_users(
            project_id,
            account_role="sim",
            is_dormant=False if active_only else None,
        )

    def update_sim_user(
        self, project_id: str, user_id: str, **updates: Any
    ) -> User:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE project_id = ? AND id = ?",
                (project_id, user_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown user ({project_id!r}, {user_id!r})")
            if row["account_role"] != "sim":
                raise ValueError(
                    f"Cannot mutate non-sim user {user_id!r} with role={row['account_role']!r}"
                )

            existing = self._row_to_user(row)
            merged = dict(updates)
            if merged.get("is_dormant") is True:
                merged["is_mod_spaces"] = []

            updated = User.model_validate({**existing.model_dump(), **merged})
            temp_json = (
                updated.temperament.model_dump_json()
                if updated.temperament is not None
                else "{}"
            )
            rs_json = (
                updated.reading_state.model_dump_json()
                if updated.reading_state is not None
                else "{}"
            )
            conn.execute(
                """
                UPDATE users SET
                    display_name = ?,
                    is_dormant = ?,
                    is_mod_spaces_json = ?,
                    reputation_score = ?,
                    activity_drive = ?,
                    identity_anchor = ?,
                    style_fingerprint = ?,
                    temperament_json = ?,
                    reading_state_json = ?,
                    current_lenses_json = ?,
                    personal_history_json = ?,
                    active_platforms_json = ?,
                    active_spaces_json = ?
                WHERE id = ? AND project_id = ? AND account_role = 'sim'
                """,
                (
                    updated.display_name,
                    int(updated.is_dormant),
                    json.dumps(updated.is_mod_spaces),
                    updated.reputation_score,
                    updated.activity_drive,
                    updated.identity_anchor,
                    updated.style_fingerprint,
                    temp_json,
                    rs_json,
                    json.dumps(updated.current_lenses),
                    json.dumps(updated.personal_history),
                    json.dumps(updated.active_platforms),
                    json.dumps(updated.active_spaces),
                    user_id,
                    project_id,
                ),
            )
        return updated

    # -----------------------------------------------------------------------
    # User Relationships
    # -----------------------------------------------------------------------

    def upsert_relationship(self, rel: UserRelationship) -> UserRelationship:
        with self.transaction() as conn:
            row_a = conn.execute(
                "SELECT account_role FROM users WHERE project_id = ? AND id = ?",
                (rel.project_id, rel.user_a_id),
            ).fetchone()
            if row_a is None:
                raise ValueError(f"Unknown user_a_id {rel.user_a_id!r} in project")
            if row_a["account_role"] != "sim":
                raise ValueError("user_a_id must have account_role == 'sim'")

            row_b = conn.execute(
                "SELECT account_role FROM users WHERE project_id = ? AND id = ?",
                (rel.project_id, rel.user_b_id),
            ).fetchone()
            if row_b is None:
                raise ValueError(f"Unknown user_b_id {rel.user_b_id!r} in project")

            conn.execute(
                """
                INSERT INTO user_relationships (
                    project_id, user_a_id, user_b_id,
                    interaction_count, affinity, memory_note, last_sim_day
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project_id, user_a_id, user_b_id) DO UPDATE SET
                    interaction_count = excluded.interaction_count,
                    affinity = excluded.affinity,
                    memory_note = excluded.memory_note,
                    last_sim_day = excluded.last_sim_day
                """,
                (
                    rel.project_id,
                    rel.user_a_id,
                    rel.user_b_id,
                    rel.interaction_count,
                    rel.affinity,
                    rel.memory_note,
                    rel.last_sim_day,
                ),
            )
        return rel

    def list_relationships_for_user(
        self, project_id: str, user_a_id: str
    ) -> list[UserRelationship]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM user_relationships
                WHERE project_id = ? AND user_a_id = ?
                ORDER BY interaction_count DESC, ABS(affinity) DESC, last_sim_day DESC
                """,
                (project_id, user_a_id),
            ).fetchall()
            return [self._row_to_relationship(r) for r in rows]

    def list_project_relationships(
        self, project_id: str, *, user_id: str | None = None
    ) -> list[UserRelationship]:
        if user_id is not None:
            return self.list_relationships_for_user(project_id, user_id)
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM user_relationships
                WHERE project_id = ?
                ORDER BY interaction_count DESC, ABS(affinity) DESC, last_sim_day DESC
                """,
                (project_id,),
            ).fetchall()
            return [self._row_to_relationship(r) for r in rows]

    def prune_relationships_for_user(
        self, project_id: str, user_a_id: str, *, limit: int = 6
    ) -> int:
        with self.transaction() as conn:
            rows = conn.execute(
                """
                SELECT user_b_id FROM user_relationships
                WHERE project_id = ? AND user_a_id = ?
                ORDER BY interaction_count DESC, ABS(affinity) DESC, last_sim_day DESC
                """,
                (project_id, user_a_id),
            ).fetchall()
            to_drop = [r["user_b_id"] for r in rows[limit:]]
            if not to_drop:
                return 0
            placeholders = ",".join("?" for _ in to_drop)
            cur = conn.execute(
                f"""
                DELETE FROM user_relationships
                WHERE project_id = ? AND user_a_id = ? AND user_b_id IN ({placeholders})
                """,
                [project_id, user_a_id, *to_drop],
            )
            return cur.rowcount

    # -----------------------------------------------------------------------
    # Simulation Ticks
    # -----------------------------------------------------------------------

    def create_tick(
        self,
        project_id: str,
        tick_type: TickType,
        start_sim_day: int,
        sim_day: int,
        *,
        chapter_num: int | None = None,
        metadata: TickMetadata | None = None,
        tick_id: str | None = None,
        clock_advanced: bool = False,
    ) -> SimulationTick:
        tid = tick_id or _new_id()
        tick = SimulationTick(
            id=tid,
            project_id=project_id,
            tick_type=tick_type,
            status="running",
            last_completed_stage="",
            start_sim_day=start_sim_day,
            sim_day=sim_day,
            clock_advanced=clock_advanced,
            chapter_num=chapter_num,
            metadata=metadata or TickMetadata(),
        )
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO simulation_ticks (
                    id, project_id, tick_type, status, last_completed_stage,
                    start_sim_day, sim_day, clock_advanced, chapter_num, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tick.id,
                    tick.project_id,
                    tick.tick_type,
                    tick.status,
                    tick.last_completed_stage,
                    tick.start_sim_day,
                    tick.sim_day,
                    int(tick.clock_advanced),
                    tick.chapter_num,
                    tick.metadata.model_dump_json(),
                ),
            )
            row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tid,)
            ).fetchone()
            return self._row_to_tick(row)

    def get_tick(self, tick_id: str) -> SimulationTick | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            return self._row_to_tick(row) if row else None

    def list_ticks(self, project_id: str) -> list[SimulationTick]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM simulation_ticks WHERE project_id = ? ORDER BY rowid ASC",
                (project_id,),
            ).fetchall()
            return [self._row_to_tick(r) for r in rows]

    def update_tick_stage(
        self,
        tick_id: str,
        stage: str,
        *,
        metadata: TickMetadata | None = None,
    ) -> SimulationTick:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown tick_id: {tick_id!r}")
            tick = self._row_to_tick(row)
            if stage not in CANONICAL_STAGES[tick.tick_type]:
                raise ValueError(
                    f"Invalid stage {stage!r} for tick_type={tick.tick_type!r}"
                )
            new_meta = metadata if metadata is not None else tick.metadata
            conn.execute(
                """
                UPDATE simulation_ticks
                SET last_completed_stage = ?, metadata_json = ?
                WHERE id = ?
                """,
                (stage, new_meta.model_dump_json(), tick_id),
            )
            updated = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            return self._row_to_tick(updated)

    def complete_tick(
        self, tick_id: str, *, advance_project_clock: bool = True
    ) -> SimulationTick:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown tick_id: {tick_id!r}")
            tick = self._row_to_tick(row)

            if not tick.clock_advanced:
                if advance_project_clock:
                    conn.execute(
                        "UPDATE projects SET sim_day = ? WHERE id = ?",
                        (tick.sim_day, tick.project_id),
                    )
                conn.execute(
                    """
                    UPDATE simulation_ticks
                    SET status = 'completed', clock_advanced = 1
                    WHERE id = ?
                    """,
                    (tick_id,),
                )
            else:
                conn.execute(
                    "UPDATE simulation_ticks SET status = 'completed' WHERE id = ?",
                    (tick_id,),
                )

            updated = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            return self._row_to_tick(updated)

    def fail_tick(self, tick_id: str, error_message: str) -> SimulationTick:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown tick_id: {tick_id!r}")
            tick = self._row_to_tick(row)
            new_errors = [*tick.metadata.errors, error_message]
            new_meta = tick.metadata.model_copy(update={"errors": new_errors})
            conn.execute(
                """
                UPDATE simulation_ticks
                SET status = 'failed', metadata_json = ?
                WHERE id = ?
                """,
                (new_meta.model_dump_json(), tick_id),
            )
            updated = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            return self._row_to_tick(updated)

    def list_pending_aftermath_ticks(self, project_id: str) -> list[SimulationTick]:
        ticks = self.list_ticks(project_id)
        return [
            t
            for t in ticks
            if t.status == "completed" and t.metadata.aftermath_pending
        ]

    def clear_aftermath_pending(
        self, project_id: str, tick_ids: list[str]
    ) -> None:
        if not tick_ids:
            return
        with self.transaction() as conn:
            for tid in tick_ids:
                row = conn.execute(
                    "SELECT * FROM simulation_ticks WHERE id = ? AND project_id = ?",
                    (tid, project_id),
                ).fetchone()
                if row is None:
                    continue
                tick = self._row_to_tick(row)
                new_meta = tick.metadata.model_copy(
                    update={"aftermath_pending": False}
                )
                conn.execute(
                    "UPDATE simulation_ticks SET metadata_json = ? WHERE id = ?",
                    (new_meta.model_dump_json(), tid),
                )

    # -----------------------------------------------------------------------
    # Content Nodes & Atomic Stage Checkpointing
    # -----------------------------------------------------------------------

    def _lookup_node_status(
        self,
        conn: sqlite3.Connection,
        project_id: str,
        node_id: str,
        batch_status: dict[str, str],
    ) -> str | None:
        if node_id in batch_status:
            return batch_status[node_id]
        row = conn.execute(
            "SELECT status FROM content_nodes WHERE project_id = ? AND id = ?",
            (project_id, node_id),
        ).fetchone()
        return row["status"] if row is not None else None

    def _validate_and_insert_nodes(
        self, conn: sqlite3.Connection, nodes: list[ContentNode]
    ) -> None:
        ordered = _topological_sort_nodes(nodes)
        batch_status: dict[str, str] = {}

        for node in ordered:
            if node.parent_id is not None:
                parent_status = self._lookup_node_status(
                    conn, node.project_id, node.parent_id, batch_status
                )
                if parent_status is None:
                    raise ValueError(
                        f"parent_id {node.parent_id!r} does not exist in project {node.project_id!r}"
                    )
                root_status = self._lookup_node_status(
                    conn, node.project_id, node.root_id, batch_status
                )
                if root_status is None:
                    raise ValueError(
                        f"root_id {node.root_id!r} does not exist in project {node.project_id!r}"
                    )

                if node.node_type == "mod_notice":
                    if parent_status == "removed" or root_status == "removed":
                        raise ValueError("Cannot attach mod_notice to a removed node/thread")
                else:
                    if parent_status != "active" or root_status != "active":
                        raise ValueError(
                            f"Cannot reply to inactive node/thread "
                            f"(parent_status={parent_status!r}, root_status={root_status!r})"
                        )

            if node.payload.quoted_node_id is not None:
                quoted_status = self._lookup_node_status(
                    conn, node.project_id, node.payload.quoted_node_id, batch_status
                )
                if quoted_status is None:
                    raise ValueError(
                        f"quoted_node_id {node.payload.quoted_node_id!r} does not exist "
                        f"in project {node.project_id!r}"
                    )
                if quoted_status == "removed":
                    raise ValueError(
                        f"Cannot quote removed node {node.payload.quoted_node_id!r}"
                    )

            conn.execute(
                """
                INSERT INTO content_nodes (
                    id, project_id, platform_id, space_id,
                    parent_id, root_id, node_type, author_id,
                    tick_id, stage, sim_day, sim_timestamp,
                    payload_json, metrics_json, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    node.id,
                    node.project_id,
                    node.platform_id,
                    node.space_id,
                    node.parent_id,
                    node.root_id,
                    node.node_type,
                    node.author_id,
                    node.tick_id,
                    node.stage,
                    node.sim_day,
                    node.sim_timestamp,
                    node.payload.model_dump_json(),
                    node.metrics.model_dump_json(exclude_none=True),
                    node.status,
                ),
            )
            batch_status[node.id] = node.status

    def insert_content_nodes(self, nodes: list[ContentNode]) -> None:
        if not nodes:
            return
        with self.transaction() as conn:
            self._validate_and_insert_nodes(conn, nodes)

    def commit_stage_nodes(
        self,
        tick_id: str,
        stage: str,
        nodes: list[ContentNode],
        *,
        metric_updates: dict[str, ContentNodeMetrics] | None = None,
        status_updates: dict[str, NodeStatus] | None = None,
    ) -> None:
        with self.transaction() as conn:
            tick_row = conn.execute(
                "SELECT * FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            if tick_row is None:
                raise KeyError(f"Unknown tick_id: {tick_id!r}")
            tick = self._row_to_tick(tick_row)
            if stage not in CANONICAL_STAGES[tick.tick_type]:
                raise ValueError(
                    f"Invalid stage {stage!r} for tick_type={tick.tick_type!r}"
                )

            if nodes:
                self._validate_and_insert_nodes(conn, nodes)

            if metric_updates:
                for node_id, metrics in metric_updates.items():
                    cur = conn.execute(
                        """
                        UPDATE content_nodes SET metrics_json = ?
                        WHERE id = ? AND project_id = ?
                        """,
                        (
                            metrics.model_dump_json(exclude_none=True),
                            node_id,
                            tick.project_id,
                        ),
                    )
                    if cur.rowcount == 0:
                        raise KeyError(
                            f"Unknown node_id {node_id!r} for metric update"
                        )

            if status_updates:
                for node_id, new_status in status_updates.items():
                    row = conn.execute(
                        "SELECT id, root_id, parent_id FROM content_nodes WHERE id = ? AND project_id = ?",
                        (node_id, tick.project_id),
                    ).fetchone()
                    if row is None:
                        raise KeyError(
                            f"Unknown node_id {node_id!r} for status update"
                        )
                    if new_status == "locked" and (
                        row["id"] != row["root_id"] or row["parent_id"] is not None
                    ):
                        raise ValueError(
                            f"status='locked' may only be applied to root nodes (node_id={node_id!r})"
                        )
                    conn.execute(
                        "UPDATE content_nodes SET status = ? WHERE id = ? AND project_id = ?",
                        (new_status, node_id, tick.project_id),
                    )

            conn.execute(
                "UPDATE simulation_ticks SET last_completed_stage = ? WHERE id = ?",
                (stage, tick_id),
            )

    def cleanup_orphaned_stage_nodes(
        self, tick_id: str, last_completed_stage: str
    ) -> int:
        with self.transaction() as conn:
            tick_row = conn.execute(
                "SELECT tick_type FROM simulation_ticks WHERE id = ?", (tick_id,)
            ).fetchone()
            if tick_row is None:
                raise KeyError(f"Unknown tick_id: {tick_id!r}")
            stages = CANONICAL_STAGES[tick_row["tick_type"]]
            if last_completed_stage == "":
                orphan_stages = list(stages)
            else:
                if last_completed_stage not in stages:
                    raise ValueError(
                        f"Invalid last_completed_stage {last_completed_stage!r}"
                    )
                idx = stages.index(last_completed_stage)
                orphan_stages = list(stages[idx + 1 :])

            if not orphan_stages:
                return 0

            placeholders = ",".join("?" for _ in orphan_stages)
            total_deleted = 0
            while True:
                cur = conn.execute(
                    f"""
                    DELETE FROM content_nodes
                    WHERE tick_id = ?
                      AND stage IN ({placeholders})
                      AND id NOT IN (
                          SELECT parent_id FROM content_nodes WHERE parent_id IS NOT NULL
                      )
                    """,
                    [tick_id, *orphan_stages],
                )
                if cur.rowcount == 0:
                    break
                total_deleted += cur.rowcount

            remaining = conn.execute(
                f"""
                SELECT COUNT(*) AS cnt FROM content_nodes
                WHERE tick_id = ? AND stage IN ({placeholders})
                """,
                [tick_id, *orphan_stages],
            ).fetchone()["cnt"]
            if remaining > 0:
                raise RuntimeError(
                    f"Unable to delete {remaining} orphaned nodes for tick {tick_id!r}"
                )
            return total_deleted

    def update_node_metrics(
        self, project_id: str, node_id: str, metrics: ContentNodeMetrics
    ) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE content_nodes SET metrics_json = ?
                WHERE project_id = ? AND id = ?
                """,
                (metrics.model_dump_json(exclude_none=True), project_id, node_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown content_node ({project_id!r}, {node_id!r})")

    def apply_node_engagement(
        self,
        project_id: str,
        node_id: str,
        *,
        actor_id: str,
        action: str,
    ) -> ContentNodeMetrics:
        valid_actions = {"like", "unlike", "dislike", "undislike", "repost", "unrepost"}
        if action not in valid_actions:
            raise ValueError(f"Unsupported engagement action: {action!r}")

        with self.transaction() as conn:
            proj_row = conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")

            actor_row = conn.execute(
                "SELECT id, account_role FROM users WHERE project_id = ? AND id = ?",
                (project_id, actor_id),
            ).fetchone()
            if actor_row is None:
                raise KeyError(f"Unknown actor_id: {actor_id!r}")
            if actor_row["account_role"] not in ("human_author", "human_burner"):
                raise ValueError(
                    "Only human_author or human_burner accounts may engage with nodes"
                )

            node_row = conn.execute(
                "SELECT * FROM content_nodes WHERE project_id = ? AND id = ?",
                (project_id, node_id),
            ).fetchone()
            if node_row is None:
                raise KeyError(f"Unknown node_id: {node_id!r}")

            node = self._row_to_content_node(node_row)
            cartridge = self.registry.get(node.platform_id)
            caps = cartridge.metric_capabilities

            if action in ("dislike", "undislike") and not caps.get(
                "supports_dislikes", False
            ):
                raise ValueError(
                    f"Platform {node.platform_id!r} does not support dislikes"
                )
            if action in ("repost", "unrepost") and not caps.get(
                "supports_reposts", False
            ):
                raise ValueError(
                    f"Platform {node.platform_id!r} does not support reposts"
                )

            updates: dict[str, Any] = {}
            if action == "like":
                updates["likes"] = node.metrics.likes + 1
            elif action == "unlike":
                updates["likes"] = max(0, node.metrics.likes - 1)
            elif action == "dislike":
                updates["dislikes"] = (node.metrics.dislikes or 0) + 1
            elif action == "undislike":
                updates["dislikes"] = max(0, (node.metrics.dislikes or 0) - 1)
            elif action == "repost":
                updates["reposts"] = (node.metrics.reposts or 0) + 1
            elif action == "unrepost":
                updates["reposts"] = max(0, (node.metrics.reposts or 0) - 1)

            updated_metrics = node.metrics.model_copy(update=updates)
            conn.execute(
                """
                UPDATE content_nodes SET metrics_json = ?
                WHERE project_id = ? AND id = ?
                """,
                (
                    updated_metrics.model_dump_json(exclude_none=True),
                    project_id,
                    node_id,
                ),
            )
            return updated_metrics

    def update_node_status(
        self, project_id: str, node_id: str, status: NodeStatus
    ) -> None:
        with self.transaction() as conn:
            row = conn.execute(
                """
                SELECT id, root_id, parent_id FROM content_nodes
                WHERE project_id = ? AND id = ?
                """,
                (project_id, node_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown content_node ({project_id!r}, {node_id!r})")
            if status == "locked" and (
                row["id"] != row["root_id"] or row["parent_id"] is not None
            ):
                raise ValueError(
                    f"status='locked' may only be applied to root nodes (node_id={node_id!r})"
                )
            conn.execute(
                "UPDATE content_nodes SET status = ? WHERE project_id = ? AND id = ?",
                (status, project_id, node_id),
            )

    def get_content_node(
        self, project_id: str, node_id: str
    ) -> ContentNode | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM content_nodes WHERE project_id = ? AND id = ?",
                (project_id, node_id),
            ).fetchone()
            return self._row_to_content_node(row) if row else None

    def list_content_nodes(
        self,
        project_id: str,
        *,
        platform_id: str | None = None,
        space_id: str | None = None,
        tick_id: str | None = None,
        stage: str | None = None,
        root_id: str | None = None,
    ) -> list[ContentNode]:
        clauses = ["project_id = ?"]
        params: list[Any] = [project_id]
        if platform_id is not None:
            clauses.append("platform_id = ?")
            params.append(platform_id)
        if space_id is not None:
            clauses.append("space_id = ?")
            params.append(space_id)
        if tick_id is not None:
            clauses.append("tick_id = ?")
            params.append(tick_id)
        if stage is not None:
            clauses.append("stage = ?")
            params.append(stage)
        if root_id is not None:
            clauses.append("root_id = ?")
            params.append(root_id)
        sql = f"SELECT * FROM content_nodes WHERE {' AND '.join(clauses)} ORDER BY rowid ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_content_node(r) for r in rows]

    def get_ancestor_chain(
        self, project_id: str, node_id: str
    ) -> list[ContentNode]:
        chain: list[ContentNode] = []
        seen: set[str] = set()
        current_id: str | None = node_id
        with self.connect() as conn:
            while current_id is not None:
                if current_id in seen:
                    raise ValueError(f"Cycle detected in ancestor chain at {current_id!r}")
                seen.add(current_id)
                row = conn.execute(
                    "SELECT * FROM content_nodes WHERE project_id = ? AND id = ?",
                    (project_id, current_id),
                ).fetchone()
                if row is None:
                    break
                node = self._row_to_content_node(row)
                chain.append(node)
                current_id = node.parent_id
        chain.reverse()
        return chain

    def get_recent_user_nodes(
        self,
        project_id: str,
        author_id: str,
        *,
        limit: int = 3,
        exclude_megathreads_and_mod: bool = True,
    ) -> list[ContentNode]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM content_nodes
                WHERE project_id = ? AND author_id = ?
                ORDER BY sim_day DESC, rowid DESC
                """,
                (project_id, author_id),
            ).fetchall()
        results: list[ContentNode] = []
        for row in rows:
            node = self._row_to_content_node(row)
            if exclude_megathreads_and_mod and (
                node.node_type == "mod_notice" or node.payload.is_megathread
            ):
                continue
            results.append(node)
            if len(results) >= limit:
                break
        return results

    # -----------------------------------------------------------------------
    # Zeitgeist State & Fandom Eras
    # -----------------------------------------------------------------------

    def get_zeitgeist(self, project_id: str) -> ZeitgeistRecord | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM zeitgeist_state WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            return self._row_to_zeitgeist(row) if row else None

    def upsert_zeitgeist(
        self, project_id: str, updated_sim_day: int, state: ZeitgeistState
    ) -> ZeitgeistRecord:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO zeitgeist_state (project_id, updated_sim_day, state_json)
                VALUES (?, ?, ?)
                ON CONFLICT(project_id) DO UPDATE SET
                    updated_sim_day = excluded.updated_sim_day,
                    state_json = excluded.state_json
                """,
                (project_id, updated_sim_day, state.model_dump_json()),
            )
        return ZeitgeistRecord(
            project_id=project_id,
            updated_sim_day=updated_sim_day,
            state=state,
        )

    def insert_era(self, era: FandomEra) -> FandomEra:
        with self.transaction() as conn:
            conn.execute(
                """
                INSERT INTO fandom_eras (
                    id, project_id, era_index, title,
                    chapter_range, sim_day_range, summary
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    era.id,
                    era.project_id,
                    era.era_index,
                    era.title,
                    era.chapter_range,
                    era.sim_day_range,
                    era.summary,
                ),
            )
        return era

    def list_eras(self, project_id: str) -> list[FandomEra]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM fandom_eras WHERE project_id = ? ORDER BY era_index ASC",
                (project_id,),
            ).fetchall()
            return [self._row_to_era(r) for r in rows]

    # -----------------------------------------------------------------------
    # Author Studio: Chapter Drafts Queue & Safe Edit / Delete / Rewind
    # -----------------------------------------------------------------------

    def create_chapter_drafts_bulk(
        self, project_id: str, drafts: list[dict[str, Any]]
    ) -> list[ChapterDraft]:
        if not drafts:
            return []
        with self.transaction() as conn:
            proj_row = conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")
            row_max = conn.execute(
                "SELECT COALESCE(MAX(order_index), -1) AS max_idx FROM chapter_drafts WHERE project_id = ?",
                (project_id,),
            ).fetchone()
            next_idx = int(row_max["max_idx"]) + 1
            created_ids: list[str] = []
            for item in drafts:
                title = str(item.get("title", "")).strip()
                raw_text = str(item.get("raw_text", "")).strip()
                author_note = str(item.get("author_note", "") or "").strip()
                if not title or not raw_text:
                    raise ValueError("Each draft must have a non-empty title and raw_text")
                did = _new_id()
                wc = len(raw_text.split())
                conn.execute(
                    """
                    INSERT INTO chapter_drafts (
                        id, project_id, order_index, title, raw_text, word_count, author_note
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (did, project_id, next_idx, title, raw_text, wc, author_note),
                )
                created_ids.append(did)
                next_idx += 1

            placeholders = ",".join("?" for _ in created_ids)
            rows = conn.execute(
                f"SELECT * FROM chapter_drafts WHERE id IN ({placeholders}) ORDER BY order_index ASC",
                created_ids,
            ).fetchall()
            return [self._row_to_chapter_draft(r) for r in rows]

    def list_chapter_drafts(self, project_id: str) -> list[ChapterDraft]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM chapter_drafts
                WHERE project_id = ?
                ORDER BY order_index ASC, rowid ASC
                """,
                (project_id,),
            ).fetchall()
            return [self._row_to_chapter_draft(r) for r in rows]

    def get_chapter_draft(
        self, project_id: str, draft_id: str
    ) -> ChapterDraft | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM chapter_drafts WHERE project_id = ? AND id = ?",
                (project_id, draft_id),
            ).fetchone()
            return self._row_to_chapter_draft(row) if row else None

    def update_chapter_draft(
        self,
        project_id: str,
        draft_id: str,
        *,
        title: str | None = None,
        raw_text: str | None = None,
        author_note: str | None = None,
    ) -> ChapterDraft:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM chapter_drafts WHERE project_id = ? AND id = ?",
                (project_id, draft_id),
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown draft ({project_id!r}, {draft_id!r})")
            existing = self._row_to_chapter_draft(row)
            new_title = existing.title if title is None else title.strip()
            new_text = existing.raw_text if raw_text is None else raw_text.strip()
            new_note = existing.author_note if author_note is None else author_note.strip()
            if not new_title or not new_text:
                raise ValueError("Draft title and raw_text must be non-empty")
            new_wc = len(new_text.split())
            conn.execute(
                """
                UPDATE chapter_drafts
                SET title = ?, raw_text = ?, word_count = ?, author_note = ?
                WHERE project_id = ? AND id = ?
                """,
                (new_title, new_text, new_wc, new_note, project_id, draft_id),
            )
            updated = conn.execute(
                "SELECT * FROM chapter_drafts WHERE project_id = ? AND id = ?",
                (project_id, draft_id),
            ).fetchone()
            return self._row_to_chapter_draft(updated)

    def delete_chapter_draft(self, project_id: str, draft_id: str) -> None:
        with self.transaction() as conn:
            cur = conn.execute(
                "DELETE FROM chapter_drafts WHERE project_id = ? AND id = ?",
                (project_id, draft_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown draft ({project_id!r}, {draft_id!r})")

    def reorder_chapter_drafts(
        self, project_id: str, ordered_draft_ids: list[str]
    ) -> list[ChapterDraft]:
        with self.transaction() as conn:
            rows = conn.execute(
                "SELECT id FROM chapter_drafts WHERE project_id = ?", (project_id,)
            ).fetchall()
            existing_ids = {r["id"] for r in rows}
            if len(ordered_draft_ids) != len(existing_ids) or set(ordered_draft_ids) != existing_ids:
                raise ValueError(
                    "ordered_draft_ids must contain every draft id in the project exactly once"
                )
            for idx, did in enumerate(ordered_draft_ids):
                conn.execute(
                    "UPDATE chapter_drafts SET order_index = ? WHERE project_id = ? AND id = ?",
                    (idx, project_id, did),
                )
            updated_rows = conn.execute(
                "SELECT * FROM chapter_drafts WHERE project_id = ? ORDER BY order_index ASC",
                (project_id,),
            ).fetchall()
            return [self._row_to_chapter_draft(r) for r in updated_rows]

    def update_project(
        self,
        project_id: str,
        *,
        title: str | None = None,
        fandom_context: str | None = None,
        scale_preset: ScalePreset | None = None,
    ) -> Project:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")
            existing = self._row_to_project(row)
            new_title = existing.title if title is None else title.strip()
            if not new_title:
                raise ValueError("Project title must be non-empty")
            new_context = (
                existing.fandom_context
                if fandom_context is None
                else fandom_context.strip()
            )
            new_scale = existing.scale_preset if scale_preset is None else scale_preset
            new_dynamics = existing.dynamics
            if (
                scale_preset is not None
                and scale_preset != existing.scale_preset
                and existing.last_chapter_num == 0
            ):
                new_dynamics = default_dynamics_for_scale(new_scale)

            conn.execute(
                """
                UPDATE projects
                SET title = ?, fandom_context = ?, scale_preset = ?, dynamics_json = ?
                WHERE id = ?
                """,
                (
                    new_title,
                    new_context,
                    new_scale,
                    new_dynamics.model_dump_json(),
                    project_id,
                ),
            )
            updated = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            return self._row_to_project(updated)

    def delete_project(self, project_id: str) -> None:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")

            # Delete content_nodes children-first to respect self-referencing FKs
            while True:
                cur = conn.execute(
                    """
                    DELETE FROM content_nodes
                    WHERE project_id = ?
                      AND id NOT IN (
                          SELECT parent_id FROM content_nodes
                          WHERE project_id = ? AND parent_id IS NOT NULL
                      )
                      AND id NOT IN (
                          SELECT root_id FROM content_nodes
                          WHERE project_id = ? AND root_id IS NOT NULL AND root_id != id
                      )
                    """,
                    (project_id, project_id, project_id),
                )
                if cur.rowcount == 0:
                    break
            conn.execute("DELETE FROM content_nodes WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM simulation_ticks WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM user_relationships WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM fandom_eras WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM zeitgeist_state WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM users WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM spaces WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM chapters WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM chapter_drafts WHERE project_id = ?", (project_id,))
            conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))

    def update_chapter(
        self,
        project_id: str,
        chapter_num: int,
        *,
        title: str | None = None,
        raw_text: str | None = None,
        author_note: str | None = None,
    ) -> Chapter:
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM chapters WHERE project_id = ? AND chapter_num = ?",
                (project_id, chapter_num),
            ).fetchone()
            if row is None:
                raise KeyError(
                    f"Unknown chapter ({project_id!r}, chapter_num={chapter_num})"
                )
            existing = self._row_to_chapter(row)
            new_title = existing.title if title is None else title.strip()
            new_text = existing.raw_text if raw_text is None else raw_text.strip()
            new_note = (
                existing.author_note if author_note is None else author_note.strip()
            )
            if not new_title or not new_text:
                raise ValueError("Chapter title and raw_text must be non-empty")
            new_wc = len(new_text.split())
            conn.execute(
                """
                UPDATE chapters
                SET title = ?, raw_text = ?, word_count = ?, author_note = ?
                WHERE project_id = ? AND chapter_num = ?
                """,
                (new_title, new_text, new_wc, new_note, project_id, chapter_num),
            )
            updated = conn.execute(
                "SELECT * FROM chapters WHERE project_id = ? AND chapter_num = ?",
                (project_id, chapter_num),
            ).fetchone()
            return self._row_to_chapter(updated)

    def publish_chapter_silent_tx(
        self,
        project_id: str,
        *,
        title: str,
        raw_text: str,
        author_note: str = "",
        days_since_last_chapter_override: int | None = None,
    ) -> Chapter:
        clean_title = title.strip()
        clean_text = raw_text.strip()
        clean_note = author_note.strip()
        if not clean_title or not clean_text:
            raise ValueError("Chapter title and raw_text must be non-empty")
        with self.transaction() as conn:
            proj_row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")
            project = self._row_to_project(proj_row)
            next_ch_num = project.last_chapter_num + 1
            if next_ch_num == 1:
                pub_day = project.sim_day
            elif days_since_last_chapter_override is not None:
                pub_day = max(
                    project.sim_day,
                    project.last_chapter_sim_day + max(0, days_since_last_chapter_override),
                )
            else:
                pub_day = project.sim_day

            cid = _new_id()
            wc = len(clean_text.split())
            chapter = Chapter(
                id=cid,
                project_id=project_id,
                chapter_num=next_ch_num,
                title=clean_title,
                raw_text=clean_text,
                word_count=wc,
                author_note=clean_note,
                signals=StorySignals(),
                metrics=ChapterMetrics(),
                published_sim_day=pub_day,
            )
            conn.execute(
                """
                INSERT INTO chapters (
                    id, project_id, chapter_num, title, raw_text, word_count,
                    author_note, signals_json, metrics_json, published_sim_day
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chapter.id,
                    chapter.project_id,
                    chapter.chapter_num,
                    chapter.title,
                    chapter.raw_text,
                    chapter.word_count,
                    chapter.author_note,
                    chapter.signals.model_dump_json(),
                    chapter.metrics.model_dump_json(),
                    chapter.published_sim_day,
                ),
            )
            new_sim_day = max(project.sim_day, pub_day)
            conn.execute(
                """
                UPDATE projects
                SET sim_day = ?, last_chapter_num = ?, last_chapter_sim_day = ?
                WHERE id = ?
                """,
                (new_sim_day, next_ch_num, pub_day, project_id),
            )
            return chapter

    def delete_latest_chapter(self, project_id: str) -> dict[str, Any]:
        with self.transaction() as conn:
            proj_row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")
            project = self._row_to_project(proj_row)
            if project.last_chapter_num <= 0:
                raise ValueError("No published chapters to rewind")

            target_ch_num = project.last_chapter_num
            tick_rows = conn.execute(
                """
                SELECT id FROM simulation_ticks
                WHERE project_id = ? AND chapter_num = ?
                """,
                (project_id, target_ch_num),
            ).fetchall()
            tick_ids = [r["id"] for r in tick_rows]

            delete_node_ids: set[str] = set()
            if tick_ids:
                ph = ",".join("?" for _ in tick_ids)
                seed_rows = conn.execute(
                    f"SELECT id FROM content_nodes WHERE project_id = ? AND tick_id IN ({ph})",
                    [project_id, *tick_ids],
                ).fetchall()
                delete_node_ids = {r["id"] for r in seed_rows}

            # Expand to any descendant nodes referencing nodes in delete_node_ids
            if delete_node_ids:
                all_proj_nodes = conn.execute(
                    "SELECT id, parent_id, root_id FROM content_nodes WHERE project_id = ?",
                    (project_id,),
                ).fetchall()
                changed = True
                while changed:
                    changed = False
                    for nr in all_proj_nodes:
                        nid = nr["id"]
                        if nid in delete_node_ids:
                            continue
                        if (
                            nr["parent_id"] in delete_node_ids
                            or nr["root_id"] in delete_node_ids
                        ):
                            delete_node_ids.add(nid)
                            changed = True

                del_list = list(delete_node_ids)
                ph_del = ",".join("?" for _ in del_list)
                while True:
                    cur = conn.execute(
                        f"""
                        DELETE FROM content_nodes
                        WHERE project_id = ?
                          AND id IN ({ph_del})
                          AND id NOT IN (
                              SELECT parent_id FROM content_nodes
                              WHERE project_id = ? AND parent_id IS NOT NULL
                          )
                          AND id NOT IN (
                              SELECT root_id FROM content_nodes
                              WHERE project_id = ? AND root_id IS NOT NULL AND root_id != id
                          )
                        """,
                        [project_id, *del_list, project_id, project_id],
                    )
                    if cur.rowcount == 0:
                        break
                conn.execute(
                    f"DELETE FROM content_nodes WHERE project_id = ? AND id IN ({ph_del})",
                    [project_id, *del_list],
                )

            if tick_ids:
                ph_t = ",".join("?" for _ in tick_ids)
                conn.execute(
                    f"DELETE FROM simulation_ticks WHERE project_id = ? AND id IN ({ph_t})",
                    [project_id, *tick_ids],
                )

            conn.execute(
                "DELETE FROM chapters WHERE project_id = ? AND chapter_num = ?",
                (project_id, target_ch_num),
            )

            new_last_ch = target_ch_num - 1
            if new_last_ch == 0:
                # Remove sim users with no remaining content_nodes and clamp any survivors to osmosis_only
                sim_rows = conn.execute(
                    "SELECT * FROM users WHERE project_id = ? AND account_role = 'sim'",
                    (project_id,),
                ).fetchall()
                referenced_authors = {
                    r["author_id"]
                    for r in conn.execute(
                        "SELECT DISTINCT author_id FROM content_nodes WHERE project_id = ?",
                        (project_id,),
                    ).fetchall()
                }
                for srow in sim_rows:
                    uid = srow["id"]
                    if uid not in referenced_authors:
                        conn.execute(
                            """
                            DELETE FROM user_relationships
                            WHERE project_id = ? AND (user_a_id = ? OR user_b_id = ?)
                            """,
                            (project_id, uid, uid),
                        )
                        conn.execute(
                            "DELETE FROM users WHERE project_id = ? AND id = ?",
                            (project_id, uid),
                        )
                    else:
                        u = self._row_to_user(srow)
                        att = u.reading_state.attention if u.reading_state else 0.5
                        clean_rs = ReadingState(
                            status="osmosis_only", last_chapter_read=0, attention=att
                        )
                        conn.execute(
                            """
                            UPDATE users
                            SET joined_chapter = 0, reading_state_json = ?
                            WHERE project_id = ? AND id = ?
                            """,
                            (clean_rs.model_dump_json(), project_id, uid),
                        )

                fresh_dyn = default_dynamics_for_scale(project.scale_preset)
                fresh_hist = HistoricalSignals()
                fresh_zg = ZeitgeistState()
                conn.execute("DELETE FROM fandom_eras WHERE project_id = ?", (project_id,))
                conn.execute(
                    """
                    UPDATE zeitgeist_state
                    SET updated_sim_day = 0, state_json = ?
                    WHERE project_id = ?
                    """,
                    (fresh_zg.model_dump_json(), project_id),
                )
                conn.execute(
                    """
                    UPDATE projects
                    SET sim_day = 0, last_chapter_num = 0, last_chapter_sim_day = 0,
                        dynamics_json = ?, historical_signals_json = ?
                    WHERE id = ?
                    """,
                    (
                        fresh_dyn.model_dump_json(),
                        fresh_hist.model_dump_json(),
                        project_id,
                    ),
                )
            else:
                prev_ch_row = conn.execute(
                    "SELECT published_sim_day FROM chapters WHERE project_id = ? AND chapter_num = ?",
                    (project_id, new_last_ch),
                ).fetchone()
                prev_pub_day = int(prev_ch_row["published_sim_day"]) if prev_ch_row else 0
                latest_tick_row = conn.execute(
                    """
                    SELECT MAX(sim_day) AS max_day FROM simulation_ticks
                    WHERE project_id = ? AND status = 'completed'
                    """,
                    (project_id,),
                ).fetchone()
                latest_tick_day = (
                    int(latest_tick_row["max_day"])
                    if latest_tick_row and latest_tick_row["max_day"] is not None
                    else prev_pub_day
                )
                restored_sim_day = max(prev_pub_day, latest_tick_day)
                conn.execute(
                    """
                    UPDATE projects
                    SET sim_day = ?, last_chapter_num = ?, last_chapter_sim_day = ?
                    WHERE id = ?
                    """,
                    (restored_sim_day, new_last_ch, prev_pub_day, project_id),
                )

                # Clamp every sim user's reading_state and joined_chapter to <= new_last_ch
                sim_rows = conn.execute(
                    "SELECT * FROM users WHERE project_id = ? AND account_role = 'sim'",
                    (project_id,),
                ).fetchall()
                for srow in sim_rows:
                    u = self._row_to_user(srow)
                    new_joined = min(u.joined_chapter, new_last_ch)
                    if u.reading_state is not None:
                        rs = u.reading_state
                        if rs.status == "caught_up":
                            new_rs = ReadingState(
                                status="caught_up",
                                last_chapter_read=new_last_ch,
                                attention=rs.attention,
                            )
                        elif rs.status == "behind":
                            new_rs = ReadingState(
                                status="behind",
                                last_chapter_read=min(rs.last_chapter_read, new_last_ch - 1),
                                attention=rs.attention,
                            )
                        elif rs.status == "dropped_lurking":
                            new_rs = ReadingState(
                                status="dropped_lurking",
                                last_chapter_read=max(
                                    1, min(rs.last_chapter_read, new_last_ch)
                                ),
                                attention=rs.attention,
                            )
                        else:
                            new_rs = ReadingState(
                                status="osmosis_only",
                                last_chapter_read=0,
                                attention=rs.attention,
                            )
                        new_rs.validate_against_chapter(new_last_ch)
                        conn.execute(
                            """
                            UPDATE users
                            SET joined_chapter = ?, reading_state_json = ?
                            WHERE project_id = ? AND id = ?
                            """,
                            (new_joined, new_rs.model_dump_json(), project_id, u.id),
                        )

            updated_proj_row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            return {
                "deleted_chapter_num": target_ch_num,
                "deleted_nodes_count": len(delete_node_ids),
                "project": self._row_to_project(updated_proj_row).model_dump(),
            }

    def delete_human_node(
        self, project_id: str, node_id: str, *, actor_id: str
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            proj_row = conn.execute(
                "SELECT id FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            if proj_row is None:
                raise KeyError(f"Unknown project_id: {project_id!r}")

            actor_row = conn.execute(
                "SELECT id, account_role FROM users WHERE project_id = ? AND id = ?",
                (project_id, actor_id),
            ).fetchone()
            if actor_row is None:
                raise KeyError(f"Unknown actor_id: {actor_id!r}")

            node_row = conn.execute(
                "SELECT * FROM content_nodes WHERE project_id = ? AND id = ?",
                (project_id, node_id),
            ).fetchone()
            if node_row is None:
                raise KeyError(f"Unknown node_id: {node_id!r}")

            node = self._row_to_content_node(node_row)
            if (
                actor_row["account_role"] not in ("human_author", "human_burner")
                or node.author_id != actor_id
            ):
                raise ValueError(
                    "Only the authoring human_author or human_burner account may delete this node"
                )

            child_cnt = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM content_nodes
                WHERE project_id = ? AND (parent_id = ? OR (root_id = ? AND id != ?))
                """,
                (project_id, node_id, node_id, node_id),
            ).fetchone()["cnt"]

            quote_cnt = 0
            for r in conn.execute(
                "SELECT id, payload_json FROM content_nodes WHERE project_id = ? AND id != ?",
                (project_id, node_id),
            ).fetchall():
                payload_dict = json.loads(r["payload_json"] or "{}")
                if payload_dict.get("quoted_node_id") == node_id:
                    quote_cnt += 1
                    break

            if child_cnt == 0 and quote_cnt == 0:
                conn.execute(
                    "DELETE FROM content_nodes WHERE project_id = ? AND id = ?",
                    (project_id, node_id),
                )
                cartridge = self.registry.get(node.platform_id)

                def _dec_metric(target_id: str, field_name: str) -> None:
                    trow = conn.execute(
                        "SELECT metrics_json FROM content_nodes WHERE project_id = ? AND id = ?",
                        (project_id, target_id),
                    ).fetchone()
                    if trow is None:
                        return
                    m = ContentNodeMetrics.model_validate_json(trow["metrics_json"])
                    cur_val = getattr(m, field_name)
                    if cur_val is None:
                        return
                    updated_m = m.model_copy(update={field_name: max(0, cur_val - 1)})
                    conn.execute(
                        "UPDATE content_nodes SET metrics_json = ? WHERE project_id = ? AND id = ?",
                        (updated_m.model_dump_json(exclude_none=True), project_id, target_id),
                    )

                if node.parent_id is not None:
                    _dec_metric(node.parent_id, "replies_count")
                    if (
                        cartridge.replies_count_mode == "subtree"
                        and node.root_id != node.parent_id
                    ):
                        _dec_metric(node.root_id, "replies_count")
                if node.payload.quoted_node_id is not None:
                    _dec_metric(node.payload.quoted_node_id, "quotes_count")

                return {"deleted": True, "mode": "hard", "node_id": node_id}

            conn.execute(
                "UPDATE content_nodes SET status = 'removed' WHERE project_id = ? AND id = ?",
                (project_id, node_id),
            )
            return {"deleted": True, "mode": "soft_removed", "node_id": node_id}
