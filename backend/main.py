from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from backend.agents.broker import mask_node_body
from backend.agents.llm_router import LLMRouter, LLMRouterConfig
from backend.core.db import Database
from backend.core.engine import SimulationEngine, TickExecutionError
from backend.core.models import AccountRole, ScalePreset, WorkType
from backend.platforms.registry import CartridgeRegistry, get_registry


class CreateProjectRequest(BaseModel):
    title: str = Field(min_length=1)
    work_type: WorkType = "original"
    scale_preset: ScalePreset = "niche"
    fandom_context: str = ""
    author_handle: str = "author"
    author_display_name: str = "Author"


class ChapterDropRequest(BaseModel):
    title: str = Field(min_length=1)
    raw_text: str = Field(min_length=1)
    author_note: str = ""
    days_since_last_chapter_override: int | None = Field(default=None, ge=0)
    advance_clock: bool = True


def health() -> dict[str, str]:
    return {"status": "ok"}


def create_app(
    *,
    db_path: str | Path | None = None,
    router: LLMRouter | None = None,
    registry: CartridgeRegistry | None = None,
) -> FastAPI:
    active_registry = registry if registry is not None else get_registry()
    resolved_db_path = (
        Path(db_path)
        if db_path is not None
        else Path(os.environ.get("FANDOM_SIM_DB_DIR", "./data")) / "fandom_sim.db"
    )
    db = Database(resolved_db_path, registry=active_registry)
    db_initialized = False

    def _get_db() -> Database:
        nonlocal db_initialized
        if not db_initialized:
            db.init_schema()
            db_initialized = True
        return db

    def _get_engine() -> SimulationEngine:
        active_router = router if router is not None else LLMRouter(LLMRouterConfig.from_env())
        return SimulationEngine(_get_db(), active_router, registry=active_registry)

    fastapi_app = FastAPI(title="Fandom Sim")
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    fastapi_app.get("/health")(health)

    @fastapi_app.get("/api/platforms")
    def list_platforms() -> list[dict[str, Any]]:
        return [
            {
                "platform_id": c.platform_id,
                "display_name": c.display_name,
                "topology": c.topology,
                "allowed_node_types": c.allowed_node_types,
                "titled_node_types": c.titled_node_types,
                "metric_capabilities": c.metric_capabilities,
                "replies_count_mode": c.replies_count_mode,
                "feed_ranking_strategy": c.feed_ranking_strategy,
                "spawns_chapter_megathread": c.spawns_chapter_megathread,
                "supports_splinter_spaces": c.supports_splinter_spaces,
                "supports_moderation": c.supports_moderation,
            }
            for c in active_registry.list_all()
        ]

    @fastapi_app.post("/api/projects", status_code=201)
    def create_project(req: CreateProjectRequest) -> dict[str, Any]:
        project = _get_db().create_project(
            title=req.title,
            work_type=req.work_type,
            scale_preset=req.scale_preset,
            fandom_context=req.fandom_context,
            author_handle=req.author_handle,
            author_display_name=req.author_display_name,
        )
        return project.model_dump()

    @fastapi_app.get("/api/projects")
    def list_projects() -> list[dict[str, Any]]:
        return [p.model_dump() for p in _get_db().list_projects()]

    @fastapi_app.get("/api/projects/{project_id}")
    def get_project_detail(project_id: str) -> dict[str, Any]:
        database = _get_db()
        project = database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        zg = database.get_zeitgeist(project_id)
        return {
            "project": project.model_dump(),
            "spaces": [s.model_dump() for s in database.list_spaces(project_id)],
            "chapters": [c.model_dump() for c in database.list_chapters(project_id)],
            "zeitgeist": zg.model_dump() if zg is not None else None,
            "eras": [e.model_dump() for e in database.list_eras(project_id)],
            "ticks": [t.model_dump() for t in database.list_ticks(project_id)],
        }

    @fastapi_app.get("/api/projects/{project_id}/chapters")
    def list_chapters(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return [c.model_dump() for c in database.list_chapters(project_id)]

    @fastapi_app.post("/api/projects/{project_id}/chapters", status_code=201)
    async def upload_chapter(project_id: str, req: ChapterDropRequest) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        engine = _get_engine()
        try:
            tick = await engine.run_chapter_drop(
                project_id,
                title=req.title,
                raw_text=req.raw_text,
                author_note=req.author_note,
                days_since_last_chapter_override=req.days_since_last_chapter_override,
                advance_clock=req.advance_clock,
            )
        except TickExecutionError as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": str(exc),
                    "tick_id": exc.tick_id,
                    "stage": exc.stage,
                },
            ) from exc

        project = database.get_project(project_id)
        chapter = (
            database.get_chapter(project_id, tick.chapter_num)
            if tick.chapter_num is not None
            else None
        )
        return {
            "project": project.model_dump() if project else None,
            "chapter": chapter.model_dump() if chapter else None,
            "tick": tick.model_dump(),
        }

    @fastapi_app.get("/api/projects/{project_id}/ticks")
    def list_ticks(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return [t.model_dump() for t in database.list_ticks(project_id)]

    @fastapi_app.post("/api/projects/{project_id}/ticks/{tick_id}/resume")
    async def resume_tick(project_id: str, tick_id: str) -> dict[str, Any]:
        database = _get_db()
        tick = database.get_tick(tick_id)
        if tick is None or tick.project_id != project_id:
            raise HTTPException(status_code=404, detail="Tick not found")
        engine = _get_engine()
        try:
            resumed = await engine.resume_tick(tick_id)
        except TickExecutionError as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": str(exc),
                    "tick_id": exc.tick_id,
                    "stage": exc.stage,
                },
            ) from exc
        return {"tick": resumed.model_dump()}

    @fastapi_app.get("/api/projects/{project_id}/feed")
    def get_feed(
        project_id: str,
        platform_id: str | None = Query(default=None),
        space_id: str | None = Query(default=None),
        tick_id: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")

        nodes = database.list_content_nodes(
            project_id, platform_id=platform_id, space_id=space_id, tick_id=tick_id
        )
        all_nodes_by_id = {
            n.id: n for n in database.list_content_nodes(project_id)
        }
        users_by_id = {u.id: u for u in database.list_users(project_id)}

        enriched: list[dict[str, Any]] = []
        for node in nodes:
            author = users_by_id.get(node.author_id)
            data = node.model_dump()
            data["payload"]["body"] = mask_node_body(node)
            data["author_handle"] = author.handle if author else "unknown"
            data["author_display_name"] = author.display_name if author else "Unknown"
            data["author_role"] = author.account_role if author else "sim"

            quoted_preview: dict[str, Any] | None = None
            if node.payload.quoted_node_id:
                qnode = all_nodes_by_id.get(node.payload.quoted_node_id)
                if qnode is not None:
                    q_author = users_by_id.get(qnode.author_id)
                    quoted_preview = {
                        "id": qnode.id,
                        "platform_id": qnode.platform_id,
                        "space_id": qnode.space_id,
                        "node_type": qnode.node_type,
                        "status": qnode.status,
                        "author_handle": q_author.handle if q_author else "unknown",
                        "author_display_name": (
                            q_author.display_name if q_author else "Unknown"
                        ),
                        "title": qnode.payload.title,
                        "body": mask_node_body(qnode),
                    }
            data["quoted_node"] = quoted_preview
            enriched.append(data)
        return enriched

    @fastapi_app.get("/api/projects/{project_id}/users")
    def list_users(
        project_id: str,
        role: AccountRole | None = Query(default=None),
        active_only: bool = Query(default=False),
    ) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        users = database.list_users(
            project_id,
            account_role=role,
            is_dormant=False if active_only else None,
        )
        return [u.model_dump() for u in users]

    @fastapi_app.get("/api/projects/{project_id}/zeitgeist")
    def get_zeitgeist(project_id: str) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        zg = database.get_zeitgeist(project_id)
        if zg is None:
            raise HTTPException(status_code=404, detail="Zeitgeist not found")
        return zg.model_dump()

    @fastapi_app.get("/api/projects/{project_id}/eras")
    def list_eras(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return [e.model_dump() for e in database.list_eras(project_id)]

    @fastapi_app.get("/api/projects/{project_id}/relationships")
    def list_relationships(
        project_id: str,
        user_id: str | None = Query(default=None),
    ) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        rels = database.list_project_relationships(project_id, user_id=user_id)
        return [r.model_dump() for r in rels]

    return fastapi_app


app = create_app()
