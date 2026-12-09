from __future__ import annotations

import asyncio
import os
import sys
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, Literal, TypeVar

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.agents.broker import mask_node_body
from backend.agents.llm_router import (
    LLMRouter,
    LLMRouterConfig,
    ThinkingLevel,
    save_persisted_settings,
)
from backend.core.db import Database
from backend.core.engine import SimulationEngine, TickExecutionError
from backend.core.importer import split_manuscript_into_chapters
from backend.core.models import (
    CANONICAL_STAGES,
    AccountRole,
    ContentNode,
    NodeType,
    ScalePreset,
    WorkType,
)
from backend.core.security import (
    AccessSecurityConfig,
    is_ip_allowed,
    issue_session_token,
    validate_bind_security,
    verify_bearer_header,
    verify_session_token,
)
from backend.platforms.registry import CartridgeRegistry, get_registry

_T = TypeVar("_T")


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


class TimeSkipRequest(BaseModel):
    delta_days: int = Field(ge=1, le=365)


class CreateBurnerRequest(BaseModel):
    handle: str = Field(min_length=1)
    display_name: str = ""


class HumanInterventionRequest(BaseModel):
    author_id: str = Field(min_length=1)
    platform_id: str = Field(min_length=1)
    space_id: str = Field(min_length=1)
    node_type: NodeType
    body: str = Field(min_length=1)
    title: str | None = None
    parent_id: str | None = None
    quoted_node_id: str | None = None
    force_aftermath: bool = False


EngageAction = Literal[
    "like", "unlike", "dislike", "undislike", "repost", "unrepost"
]


class EngageNodeRequest(BaseModel):
    actor_id: str = Field(min_length=1)
    action: EngageAction


class UpdateProjectRequest(BaseModel):
    title: str | None = None
    fandom_context: str | None = None
    scale_preset: ScalePreset | None = None


class UpdateChapterRequest(BaseModel):
    title: str | None = None
    raw_text: str | None = None
    author_note: str | None = None


class SilentChapterRequest(BaseModel):
    title: str = Field(min_length=1)
    raw_text: str = Field(min_length=1)
    author_note: str = ""
    days_since_last_chapter_override: int | None = Field(default=None, ge=0)


class PreviewSplitRequest(BaseModel):
    raw_text: str = Field(min_length=1)
    delimiter_regex: str | None = None


class DraftItemInput(BaseModel):
    title: str = Field(min_length=1)
    raw_text: str = Field(min_length=1)
    author_note: str = ""


class CreateDraftsBulkRequest(BaseModel):
    drafts: list[DraftItemInput] = Field(min_length=1)


class UpdateDraftRequest(BaseModel):
    title: str | None = None
    raw_text: str | None = None
    author_note: str | None = None


class ReorderDraftsRequest(BaseModel):
    draft_ids: list[str]


class PublishDraftRequest(BaseModel):
    simulate: bool = True
    days_since_last_chapter_override: int | None = Field(default=None, ge=0)
    advance_clock: bool = True


class PostCanonRequest(BaseModel):
    draft_ids: list[str] | None = None
    days_between_chapters: int = Field(default=3, ge=0, le=365)


class UpdateSettingsRequest(BaseModel):
    cache_story_model: str | None = None
    discourse_model: str | None = None
    structured_json_model: str | None = None
    max_cached_calls_per_tick: int | None = Field(default=None, ge=0)
    story_cache_ttl_minutes: int | None = Field(default=None, ge=1)
    gemini_discourse_thinking_budget: int | None = Field(default=None, ge=0)
    gemini_structured_thinking_budget: int | None = Field(default=None, ge=0)
    gemini_thinking_level: ThinkingLevel | None = None
    crowd_density: Literal["compact", "standard", "bustling"] | None = None
    openai_base_url: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None


class LoginRequest(BaseModel):
    password: str = Field(min_length=1)


def _mask_settings(cfg: LLMRouterConfig) -> dict[str, Any]:
    return {
        "cache_story_model": cfg.cache_story_model,
        "discourse_model": cfg.discourse_model,
        "structured_json_model": cfg.structured_json_model,
        "max_cached_calls_per_tick": cfg.max_cached_calls_per_tick,
        "story_cache_ttl_minutes": cfg.story_cache_ttl_minutes,
        "gemini_discourse_thinking_budget": cfg.gemini_discourse_thinking_budget,
        "gemini_structured_thinking_budget": cfg.gemini_structured_thinking_budget,
        "gemini_thinking_level": cfg.gemini_thinking_level,
        "crowd_density": cfg.crowd_density,
        "openai_base_url": cfg.openai_base_url,
        "has_gemini_key": bool(cfg.gemini_api_key.strip()),
        "has_openai_key": bool(cfg.openai_api_key.strip()),
        "has_anthropic_key": bool(cfg.anthropic_api_key.strip()),
    }


def _enrich_content_nodes(
    database: Database, project_id: str, nodes: list[ContentNode]
) -> list[dict[str, Any]]:
    all_nodes_by_id = {n.id: n for n in database.list_content_nodes(project_id)}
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


def health() -> dict[str, str]:
    return {"status": "ok"}


def _resolve_frontend_dist_dir(explicit: str | Path | None = None) -> Path | None:
    if explicit is not None:
        candidate = Path(explicit)
        return candidate if (candidate / "index.html").is_file() else None
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        candidate = Path(getattr(sys, "_MEIPASS")) / "frontend" / "dist"
        if (candidate / "index.html").is_file():
            return candidate
    candidate = Path(__file__).resolve().parent.parent / "frontend" / "dist"
    return candidate if (candidate / "index.html").is_file() else None


def create_app(
    *,
    db_path: str | Path | None = None,
    router: LLMRouter | None = None,
    registry: CartridgeRegistry | None = None,
    settings_path: str | Path | None = None,
    frontend_dist_dir: str | Path | None = None,
    security_config: AccessSecurityConfig | None = None,
) -> FastAPI:
    sec_cfg = (
        security_config
        if security_config is not None
        else AccessSecurityConfig.from_env()
    )
    validate_bind_security(sec_cfg)
    active_registry = registry if registry is not None else get_registry()
    resolved_db_path = (
        Path(db_path)
        if db_path is not None
        else Path(os.environ.get("FANDOM_SIM_DB_DIR", "./data")) / "fandom_sim.db"
    )
    resolved_settings_path = (
        Path(settings_path)
        if settings_path is not None
        else resolved_db_path.parent / "settings.json"
    )
    db = Database(resolved_db_path, registry=active_registry)
    db_initialized = False

    def _get_db() -> Database:
        nonlocal db_initialized
        if not db_initialized:
            db.init_schema()
            db_initialized = True
        return db

    runtime_router: LLMRouter | None = router

    def _get_router() -> LLMRouter:
        nonlocal runtime_router
        if runtime_router is None:
            runtime_router = LLMRouter(
                LLMRouterConfig.from_env_and_file(resolved_settings_path)
            )
        return runtime_router

    def _get_engine() -> SimulationEngine:
        return SimulationEngine(_get_db(), _get_router(), registry=active_registry)

    active_tasks: dict[str, asyncio.Task[Any]] = {}
    active_run_meta: dict[str, dict[str, Any]] = {}

    async def _run_project_simulation(
        project_id: str,
        *,
        kind: str,
        label: str,
        tick_type: str,
        coro_factory: Callable[[], Coroutine[Any, Any, _T]],
        chapter_num: int | None = None,
    ) -> _T:
        existing = active_tasks.get(project_id)
        if existing is not None and not existing.done():
            raise HTTPException(
                status_code=409,
                detail="A simulation is already running for this project.",
            )
        task: asyncio.Task[_T] = asyncio.create_task(coro_factory())
        active_tasks[project_id] = task
        active_run_meta[project_id] = {
            "kind": kind,
            "label": label,
            "tick_type": tick_type,
            "started_at": time.time(),
            "chapter_num": chapter_num,
        }

        def _cleanup(done_task: asyncio.Task[Any]) -> None:
            if active_tasks.get(project_id) is done_task:
                active_tasks.pop(project_id, None)
                active_run_meta.pop(project_id, None)
            if not done_task.cancelled():
                try:
                    done_task.exception()
                except Exception:
                    pass

        task.add_done_callback(_cleanup)
        return await asyncio.shield(task)

    def _build_active_simulation(
        database: Database, project_id: str
    ) -> dict[str, Any] | None:
        live_task = active_tasks.get(project_id)
        is_live = live_task is not None and not live_task.done()
        meta = active_run_meta.get(project_id) if is_live else None
        ticks = database.list_ticks(project_id)
        running_tick = next((t for t in reversed(ticks) if t.status == "running"), None)
        if not is_live and running_tick is None:
            return None

        tick_type = (
            running_tick.tick_type
            if running_tick is not None
            else (meta["tick_type"] if meta else "chapter_drop")
        )
        if meta and meta.get("kind") == "consolidate":
            stages = ["aftermath"]
        else:
            stages = list(CANONICAL_STAGES.get(tick_type, ()))

        last_completed = running_tick.last_completed_stage if running_tick else ""
        completed_count = (
            stages.index(last_completed) + 1
            if (last_completed and last_completed in stages)
            else 0
        )
        current_stage = (
            stages[completed_count]
            if completed_count < len(stages)
            else (stages[-1] if stages else "")
        )
        nodes_generated = (
            len(database.list_content_nodes(project_id, tick_id=running_tick.id))
            if running_tick is not None
            else 0
        )
        if meta and meta.get("label"):
            label = str(meta["label"])
        elif running_tick is not None:
            if running_tick.tick_type == "chapter_drop" and running_tick.chapter_num:
                label = f"Simulating Chapter {running_tick.chapter_num}"
            elif running_tick.tick_type == "time_skip":
                delta = max(1, running_tick.sim_day - running_tick.start_sim_day)
                label = f"Passing +{delta}d"
            else:
                label = "Generating community reactions"
        else:
            label = "Simulating…"

        elapsed_seconds = (
            max(0, int(time.time() - float(meta["started_at"])))
            if (meta and meta.get("started_at") is not None)
            else None
        )
        return {
            "is_live": is_live,
            "kind": meta["kind"] if meta else tick_type,
            "label": label,
            "tick_id": running_tick.id if running_tick is not None else None,
            "tick_type": tick_type,
            "chapter_num": (
                running_tick.chapter_num
                if running_tick is not None
                else (meta.get("chapter_num") if meta else None)
            ),
            "stages": stages,
            "last_completed_stage": last_completed,
            "current_stage": current_stage,
            "completed_stages_count": completed_count,
            "total_stages": len(stages),
            "nodes_generated": nodes_generated,
            "elapsed_seconds": elapsed_seconds,
        }

    fastapi_app = FastAPI(title="Fandom Sim")
    cors_origins = list(
        dict.fromkeys(
            [
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                *sec_cfg.cors_origins,
            ]
        )
    )
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _is_request_authenticated(request: Request) -> bool:
        if not sec_cfg.access_password:
            return True
        cookie_val = request.cookies.get(sec_cfg.cookie_name, "")
        if verify_session_token(sec_cfg, cookie_val):
            return True
        auth_header = request.headers.get("authorization", "")
        return verify_bearer_header(sec_cfg, auth_header)

    @fastapi_app.middleware("http")
    async def access_security_middleware(request: Request, call_next: Any) -> Any:
        if sec_cfg.allowed_networks:
            client_ip = request.client.host if request.client else ""
            if not is_ip_allowed(client_ip, sec_cfg.allowed_networks):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Access denied: client IP not allowed."},
                )

        path = request.url.path
        if (
            sec_cfg.access_password
            and request.method != "OPTIONS"
            and (path == "/api" or path.startswith("/api/"))
            and not path.startswith("/api/auth/")
        ):
            if not _is_request_authenticated(request):
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required."},
                )

        return await call_next(request)

    fastapi_app.get("/health")(health)

    @fastapi_app.get("/api/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        required = bool(sec_cfg.access_password)
        return {
            "auth_required": required,
            "authenticated": (not required) or _is_request_authenticated(request),
        }

    @fastapi_app.post("/api/auth/login")
    def auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        if not sec_cfg.access_password:
            return {"auth_required": False, "authenticated": True}
        import hmac as _hmac

        if not _hmac.compare_digest(req.password, sec_cfg.access_password):
            raise HTTPException(status_code=401, detail="Invalid password.")
        token = issue_session_token(sec_cfg)
        response.set_cookie(
            key=sec_cfg.cookie_name,
            value=token,
            max_age=sec_cfg.session_ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=(request.url.scheme == "https"),
            path="/",
        )
        return {"auth_required": True, "authenticated": True}

    @fastapi_app.post("/api/auth/logout")
    def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(key=sec_cfg.cookie_name, path="/")
        return {
            "auth_required": bool(sec_cfg.access_password),
            "authenticated": not bool(sec_cfg.access_password),
        }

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
        all_users = database.list_users(project_id)
        human_accounts = [
            u.model_dump()
            for u in all_users
            if u.account_role in ("human_author", "human_burner")
        ]
        pending_aftermath_count = len(database.list_pending_aftermath_ticks(project_id))
        return {
            "project": project.model_dump(),
            "spaces": [s.model_dump() for s in database.list_spaces(project_id)],
            "chapters": [c.model_dump() for c in database.list_chapters(project_id)],
            "drafts": [d.model_dump() for d in database.list_chapter_drafts(project_id)],
            "zeitgeist": zg.model_dump() if zg is not None else None,
            "eras": [e.model_dump() for e in database.list_eras(project_id)],
            "ticks": [t.model_dump() for t in database.list_ticks(project_id)],
            "human_accounts": human_accounts,
            "pending_aftermath_count": pending_aftermath_count,
            "active_simulation": _build_active_simulation(database, project_id),
        }

    @fastapi_app.get("/api/projects/{project_id}/status")
    def get_project_status(project_id: str) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        ticks = database.list_ticks(project_id)
        return {
            "active_simulation": _build_active_simulation(database, project_id),
            "latest_tick": ticks[-1].model_dump() if ticks else None,
            "pending_aftermath_count": len(
                database.list_pending_aftermath_ticks(project_id)
            ),
        }

    @fastapi_app.patch("/api/projects/{project_id}")
    def update_project(project_id: str, req: UpdateProjectRequest) -> dict[str, Any]:
        database = _get_db()
        try:
            updated = database.update_project(
                project_id,
                title=req.title,
                fandom_context=req.fandom_context,
                scale_preset=req.scale_preset,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.model_dump()

    @fastapi_app.delete("/api/projects/{project_id}")
    def delete_project(project_id: str) -> dict[str, Any]:
        database = _get_db()
        try:
            database.delete_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"deleted": True, "project_id": project_id}

    @fastapi_app.get("/api/projects/{project_id}/chapters")
    def list_chapters(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return [c.model_dump() for c in database.list_chapters(project_id)]

    @fastapi_app.post("/api/projects/{project_id}/chapters", status_code=201)
    async def upload_chapter(project_id: str, req: ChapterDropRequest) -> dict[str, Any]:
        database = _get_db()
        proj_before = database.get_project(project_id)
        if proj_before is None:
            raise HTTPException(status_code=404, detail="Project not found")
        engine = _get_engine()
        next_ch = proj_before.last_chapter_num + 1
        try:
            tick = await _run_project_simulation(
                project_id,
                kind="chapter_drop",
                label=f"Simulating Chapter {next_ch}: {req.title}",
                tick_type="chapter_drop",
                chapter_num=next_ch,
                coro_factory=lambda: engine.run_chapter_drop(
                    project_id,
                    title=req.title,
                    raw_text=req.raw_text,
                    author_note=req.author_note,
                    days_since_last_chapter_override=req.days_since_last_chapter_override,
                    advance_clock=req.advance_clock,
                ),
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

    @fastapi_app.post("/api/projects/{project_id}/chapters/silent", status_code=201)
    def publish_chapter_silent(
        project_id: str, req: SilentChapterRequest
    ) -> dict[str, Any]:
        database = _get_db()
        engine = _get_engine()
        try:
            chapter = engine.publish_chapter_silent(
                project_id,
                title=req.title,
                raw_text=req.raw_text,
                author_note=req.author_note,
                days_since_last_chapter_override=req.days_since_last_chapter_override,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        project = database.get_project(project_id)
        return {
            "project": project.model_dump() if project else None,
            "chapter": chapter.model_dump(),
        }

    @fastapi_app.patch("/api/projects/{project_id}/chapters/{chapter_num}")
    def update_chapter(
        project_id: str, chapter_num: int, req: UpdateChapterRequest
    ) -> dict[str, Any]:
        database = _get_db()
        try:
            updated = database.update_chapter(
                project_id,
                chapter_num,
                title=req.title,
                raw_text=req.raw_text,
                author_note=req.author_note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.model_dump()

    @fastapi_app.delete("/api/projects/{project_id}/chapters/latest")
    def delete_latest_chapter(project_id: str) -> dict[str, Any]:
        database = _get_db()
        try:
            return database.delete_latest_chapter(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @fastapi_app.post("/api/projects/{project_id}/drafts/preview-split")
    def preview_split_drafts(
        project_id: str, req: PreviewSplitRequest
    ) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            chapters = split_manuscript_into_chapters(
                req.raw_text, delimiter_regex=req.delimiter_regex
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"chapters": chapters}

    @fastapi_app.get("/api/projects/{project_id}/drafts")
    def list_drafts(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        return [d.model_dump() for d in database.list_chapter_drafts(project_id)]

    @fastapi_app.post("/api/projects/{project_id}/drafts", status_code=201)
    def create_drafts_bulk(
        project_id: str, req: CreateDraftsBulkRequest
    ) -> list[dict[str, Any]]:
        database = _get_db()
        try:
            created = database.create_chapter_drafts_bulk(
                project_id, [d.model_dump() for d in req.drafts]
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [d.model_dump() for d in created]

    @fastapi_app.put("/api/projects/{project_id}/drafts/reorder")
    def reorder_drafts(
        project_id: str, req: ReorderDraftsRequest
    ) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        try:
            reordered = database.reorder_chapter_drafts(project_id, req.draft_ids)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return [d.model_dump() for d in reordered]

    @fastapi_app.patch("/api/projects/{project_id}/drafts/{draft_id}")
    def update_draft(
        project_id: str, draft_id: str, req: UpdateDraftRequest
    ) -> dict[str, Any]:
        database = _get_db()
        try:
            updated = database.update_chapter_draft(
                project_id,
                draft_id,
                title=req.title,
                raw_text=req.raw_text,
                author_note=req.author_note,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.model_dump()

    @fastapi_app.delete("/api/projects/{project_id}/drafts/{draft_id}")
    def delete_draft(project_id: str, draft_id: str) -> dict[str, Any]:
        database = _get_db()
        try:
            database.delete_chapter_draft(project_id, draft_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"deleted": True, "draft_id": draft_id}

    @fastapi_app.post("/api/projects/{project_id}/drafts/{draft_id}/publish")
    async def publish_draft(
        project_id: str, draft_id: str, req: PublishDraftRequest
    ) -> dict[str, Any]:
        database = _get_db()
        engine = _get_engine()
        try:
            if req.simulate:
                proj_before = database.get_project(project_id)
                next_ch = (proj_before.last_chapter_num + 1) if proj_before else None
                result = await _run_project_simulation(
                    project_id,
                    kind="chapter_drop",
                    label=f"Publishing Chapter {next_ch}" if next_ch else "Publishing draft",
                    tick_type="chapter_drop",
                    chapter_num=next_ch,
                    coro_factory=lambda: engine.publish_draft(
                        project_id,
                        draft_id,
                        simulate=req.simulate,
                        days_since_last_chapter_override=req.days_since_last_chapter_override,
                        advance_clock=req.advance_clock,
                    ),
                )
            else:
                result = await engine.publish_draft(
                    project_id,
                    draft_id,
                    simulate=req.simulate,
                    days_since_last_chapter_override=req.days_since_last_chapter_override,
                    advance_clock=req.advance_clock,
                )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        return {
            "project": project.model_dump() if project else None,
            "chapter": result["chapter"].model_dump() if result["chapter"] else None,
            "tick": result["tick"].model_dump() if result["tick"] else None,
        }

    @fastapi_app.post("/api/projects/{project_id}/drafts/post-canon")
    async def publish_post_canon(
        project_id: str, req: PostCanonRequest
    ) -> dict[str, Any]:
        database = _get_db()
        engine = _get_engine()
        try:
            result = await _run_project_simulation(
                project_id,
                kind="post_canon",
                label="Publishing Post-Canon batch",
                tick_type="chapter_drop",
                coro_factory=lambda: engine.publish_drafts_post_canon(
                    project_id,
                    draft_ids=req.draft_ids,
                    days_between_chapters=req.days_between_chapters,
                ),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        return {
            "project": project.model_dump() if project else None,
            "silent_chapters": [c.model_dump() for c in result["silent_chapters"]],
            "final_chapter": (
                result["final_chapter"].model_dump() if result["final_chapter"] else None
            ),
            "tick": result["tick"].model_dump(),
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
            resumed = await _run_project_simulation(
                project_id,
                kind="resume",
                label=f"Resuming {tick.tick_type.replace('_', ' ')}",
                tick_type=tick.tick_type,
                chapter_num=tick.chapter_num,
                coro_factory=lambda: engine.resume_tick(tick_id),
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
        return _enrich_content_nodes(database, project_id, nodes)

    @fastapi_app.post("/api/projects/{project_id}/nodes/{node_id}/engage")
    def engage_node(
        project_id: str, node_id: str, req: EngageNodeRequest
    ) -> dict[str, Any]:
        database = _get_db()
        try:
            updated = database.apply_node_engagement(
                project_id,
                node_id,
                actor_id=req.actor_id,
                action=req.action,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return updated.model_dump()

    @fastapi_app.delete("/api/projects/{project_id}/nodes/{node_id}")
    def delete_node(
        project_id: str,
        node_id: str,
        actor_id: str = Query(..., min_length=1),
    ) -> dict[str, Any]:
        database = _get_db()
        try:
            return database.delete_human_node(
                project_id, node_id, actor_id=actor_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @fastapi_app.get("/api/projects/{project_id}/users/{user_id}/profile")
    def get_user_profile(
        project_id: str,
        user_id: str,
        platform_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        user = database.get_user(project_id, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")

        all_platform_nodes = database.list_content_nodes(
            project_id, platform_id=platform_id
        )
        user_nodes = [n for n in all_platform_nodes if n.author_id == user_id]
        enriched = _enrich_content_nodes(database, project_id, user_nodes)

        total_posts = sum(
            1 for n in user_nodes if n.parent_id is None and n.node_type != "fanwork"
        )
        total_replies = sum(1 for n in user_nodes if n.parent_id is not None)
        total_fanworks = sum(1 for n in user_nodes if n.node_type == "fanwork")
        total_likes_received = sum(n.metrics.likes for n in user_nodes)
        total_dislikes_received = sum(n.metrics.dislikes or 0 for n in user_nodes)
        post_karma = sum(
            n.metrics.likes - (n.metrics.dislikes or 0)
            for n in user_nodes
            if n.parent_id is None
        )
        comment_karma = sum(
            n.metrics.likes - (n.metrics.dislikes or 0)
            for n in user_nodes
            if n.parent_id is not None
        )
        total_quotes_received = sum(n.metrics.quotes_count or 0 for n in user_nodes)

        return {
            "user": user.model_dump(),
            "nodes": enriched,
            "stats": {
                "total_posts": total_posts,
                "total_replies": total_replies,
                "total_fanworks": total_fanworks,
                "total_likes_received": total_likes_received,
                "total_dislikes_received": total_dislikes_received,
                "post_karma": post_karma,
                "comment_karma": comment_karma,
                "total_quotes_received": total_quotes_received,
            },
        }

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

    @fastapi_app.post("/api/projects/{project_id}/time-skip")
    async def time_skip(project_id: str, req: TimeSkipRequest) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        engine = _get_engine()
        try:
            tick = await _run_project_simulation(
                project_id,
                kind="time_skip",
                label=f"Passing +{req.delta_days}d",
                tick_type="time_skip",
                coro_factory=lambda: engine.run_time_skip(
                    project_id, delta_days=req.delta_days
                ),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
        return {
            "project": project.model_dump() if project else None,
            "tick": tick.model_dump(),
        }

    @fastapi_app.get("/api/projects/{project_id}/burners")
    def list_burners(project_id: str) -> list[dict[str, Any]]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        burners = database.list_users(project_id, account_role="human_burner")
        return [u.model_dump() for u in burners]

    @fastapi_app.post("/api/projects/{project_id}/burners", status_code=201)
    def create_burner(project_id: str, req: CreateBurnerRequest) -> dict[str, Any]:
        database = _get_db()
        try:
            burner = database.create_burner_account(
                project_id, handle=req.handle, display_name=req.display_name
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return burner.model_dump()

    @fastapi_app.post("/api/projects/{project_id}/interventions", status_code=201)
    async def create_intervention(
        project_id: str, req: HumanInterventionRequest
    ) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        engine = _get_engine()
        try:
            tick = await _run_project_simulation(
                project_id,
                kind="human_intervention",
                label="Generating community reactions",
                tick_type="human_intervention",
                coro_factory=lambda: engine.run_human_intervention(
                    project_id,
                    author_id=req.author_id,
                    platform_id=req.platform_id,
                    space_id=req.space_id,
                    node_type=req.node_type,
                    body=req.body,
                    title=req.title,
                    parent_id=req.parent_id,
                    quoted_node_id=req.quoted_node_id,
                    force_aftermath=req.force_aftermath,
                ),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except TickExecutionError as exc:
            raise HTTPException(
                status_code=500,
                detail={
                    "message": str(exc),
                    "tick_id": exc.tick_id,
                    "stage": exc.stage,
                },
            ) from exc
        return {
            "tick": tick.model_dump(),
            "pending_aftermath_count": len(
                database.list_pending_aftermath_ticks(project_id)
            ),
        }

    @fastapi_app.post("/api/projects/{project_id}/consolidate")
    async def consolidate_aftermath(project_id: str) -> dict[str, Any]:
        database = _get_db()
        if database.get_project(project_id) is None:
            raise HTTPException(status_code=404, detail="Project not found")
        engine = _get_engine()
        tick = await _run_project_simulation(
            project_id,
            kind="consolidate",
            label="Consolidating community aftermath",
            tick_type="chapter_drop",
            coro_factory=lambda: engine.consolidate_pending_aftermath(project_id),
        )
        zg = database.get_zeitgeist(project_id)
        return {
            "consolidated": tick is not None,
            "tick": tick.model_dump() if tick is not None else None,
            "zeitgeist": zg.model_dump() if zg is not None else None,
            "pending_aftermath_count": len(
                database.list_pending_aftermath_ticks(project_id)
            ),
        }

    @fastapi_app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return _mask_settings(_get_router().config)

    @fastapi_app.put("/api/settings")
    def update_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
        active = _get_router()
        updates = req.model_dump(exclude_unset=True)
        new_cfg = active.config.model_copy(update=updates)
        active.update_config(new_cfg)
        save_persisted_settings(resolved_settings_path, active.config)
        return _mask_settings(active.config)

    dist_dir = _resolve_frontend_dist_dir(frontend_dist_dir)
    if dist_dir is not None:
        dist_resolved = dist_dir.resolve()
        assets_dir = dist_resolved / "assets"
        if assets_dir.is_dir():
            fastapi_app.mount(
                "/assets",
                StaticFiles(directory=str(assets_dir)),
                name="frontend_assets",
            )

        @fastapi_app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> FileResponse:
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not found")
            if full_path:
                candidate = (dist_resolved / full_path).resolve()
                if candidate.is_relative_to(dist_resolved) and candidate.is_file():
                    return FileResponse(candidate)
            return FileResponse(dist_resolved / "index.html")

    return fastapi_app


app = create_app()
