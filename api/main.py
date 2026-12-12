import logging
from collections.abc import Callable
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.concurrency import contextmanager_in_threadpool, run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, StateSnapshot
from pydantic import ValidationError

from api.schemas import (
    HealthResponse,
    PreferencesResponse,
    ResumeRunRequest,
    RunResponse,
    SamplePosting,
    StartRunRequest,
    UserId,
)
from app.config import Settings
from app.graph.builder import open_graph
from app.graph.state import SearchPlan

logger = logging.getLogger(__name__)


class ApiSettings(Settings):
    frontend_origin: str = "http://localhost:5173"


def _config(thread_id: str, auto_approve_plan: bool = False) -> RunnableConfig:
    return {"configurable": {"thread_id": thread_id, "auto_approve_plan": auto_approve_plan}}


def _interrupt(snapshot: StateSnapshot) -> dict | None:
    return next((item.value for task in snapshot.tasks for item in task.interrupts), None)


def _run_response(thread_id: str, snapshot: StateSnapshot) -> RunResponse:
    values = snapshot.values
    pause = _interrupt(snapshot)
    if pause and pause["type"] == "clarification":
        status = "paused_clarify"
    elif pause and pause["type"] == "plan_approval":
        status = "paused_plan"
    elif not pause and not snapshot.next and values.get("market_brief") is not None:
        status = "complete"
    else:
        status = "error"
    return RunResponse(
        thread_id=thread_id, status=status, interrupt_payload=pause,
        market_brief=values.get("market_brief"), markdown_brief=values.get("markdown_brief"),
        aggregated_metrics=values.get("aggregated_metrics"),
        sample_postings=[SamplePosting(id=row.id, title=row.title, company=row.company, location=row.location, url=row.url)
                         for row in values.get("deduped_postings", [])[:15]],
    )


def _snapshot(graph: CompiledStateGraph, config: RunnableConfig) -> StateSnapshot:
    snapshot = graph.get_state(config)
    if not snapshot.values.get("user_id"):
        raise HTTPException(404, "Run not found.")
    return snapshot


def _start(graph: CompiledStateGraph, thread_id: str, body: StartRunRequest) -> RunResponse:
    config = _config(thread_id, body.auto_approve_plan)
    graph.invoke({"raw_input": body.raw_input, "user_id": body.user_id}, config)
    return _run_response(thread_id, _snapshot(graph, config))


def _resume(graph: CompiledStateGraph, thread_id: str, body: ResumeRunRequest) -> RunResponse:
    config = _config(thread_id, body.auto_approve_plan)
    snapshot = _snapshot(graph, config)
    if snapshot.values["user_id"] != body.user_id:
        raise HTTPException(404, "Run not found.")
    pause = _interrupt(snapshot)
    if pause is None:
        raise HTTPException(409, "The run is no longer paused.")

    answer = body.response
    if pause["type"] == "clarification" and not isinstance(answer, str):
        raise HTTPException(422, "Clarification requires a text response.")
    if pause["type"] == "plan_approval":
        # A pending approval has already been presented. Apply its answer even when the caller's toggle is on.
        config = _config(thread_id)
        if isinstance(answer, str):
            if answer.strip().lower() != "approve":
                raise HTTPException(422, "Approve the plan or provide edits to its search fields.")
        elif answer != {"approved": True}:
            if set(answer) - {"title_variants", "location_query", "max_days_old"}:
                raise HTTPException(422, "Only the titles, location, and maximum age can be edited.")
            try:
                SearchPlan.model_validate(pause["search_plan"] | answer)
            except ValidationError as error:
                raise HTTPException(422, "Use one to four titles and a posting age between 7 and 180 days.") from error
    graph.invoke(Command(resume=answer), config)
    return _run_response(thread_id, _snapshot(graph, config))


def _read(graph: CompiledStateGraph, thread_id: str) -> RunResponse:
    return _run_response(thread_id, _snapshot(graph, _config(thread_id)))


async def _execute(operation: Callable[..., RunResponse], request: Request, thread_id: str,
                   response: Response, *arguments: StartRunRequest | ResumeRunRequest) -> RunResponse:
    active = request.app.state.active_threads
    if thread_id in active:
        raise HTTPException(409, "The run is still processing.")
    if arguments:
        active.add(thread_id)
    try:
        result = await run_in_threadpool(operation, request.app.state.graph, thread_id, *arguments)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Run %s failed", thread_id)
        result = RunResponse(thread_id=thread_id, status="error")
    finally:
        if arguments:
            active.discard(thread_id)
    if result.status == "error":
        response.status_code = 500
    return result


def _preferences(graph: CompiledStateGraph, user_id: str) -> PreferencesResponse:
    item = graph.store.get((user_id, "preferences"), "defaults")
    return PreferencesResponse(user_id=user_id, preferences=item.value if item else {})


def create_app(settings: ApiSettings | None = None) -> FastAPI:
    settings = settings or ApiSettings()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        async with contextmanager_in_threadpool(open_graph(settings.sqlite_db_path)) as graph:
            application.state.graph = graph
            application.state.active_threads = set()
            yield

    application = FastAPI(title="Talent Market Scout API", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware, allow_origins=list(dict.fromkeys(["http://localhost:5173", settings.frontend_origin.rstrip("/")])),
        allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
    )

    @application.get("/api/health")
    async def health() -> HealthResponse:
        return HealthResponse(llm_provider=settings.llm_provider, primary_model=settings.primary_model,
                              reasoning_model=settings.reasoning_model)

    @application.get("/api/preferences/{user_id}")
    async def preferences(user_id: UserId, request: Request) -> PreferencesResponse:
        return await run_in_threadpool(_preferences, request.app.state.graph, user_id)

    @application.post("/api/runs", responses={500: {"model": RunResponse}})
    async def start_run(body: StartRunRequest, request: Request, response: Response) -> RunResponse:
        return await _execute(_start, request, str(uuid4()), response, body)

    @application.get("/api/runs/{thread_id}", responses={500: {"model": RunResponse}})
    async def get_run(thread_id: UUID, request: Request, response: Response) -> RunResponse:
        return await _execute(_read, request, str(thread_id), response)

    @application.post("/api/runs/{thread_id}/resume", responses={500: {"model": RunResponse}})
    async def resume_run(thread_id: UUID, body: ResumeRunRequest, request: Request, response: Response) -> RunResponse:
        return await _execute(_resume, request, str(thread_id), response, body)

    return application


app = create_app()
