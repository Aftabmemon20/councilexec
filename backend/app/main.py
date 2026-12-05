"""
CouncilExec — Production FastAPI Server (LangGraph 1.2+, durability="sync", Rich Discussion SSE, Langfuse OTel).

Endpoints:
  GET   /health                   (Zero-DB liveness probe — saves Neon CU-hrs)
  GET   /api/providers/status     (Configured providers + per-model CircuitBreaker snapshot)
  GET   /api/auth/me              (Current authenticated user info)
  POST  /api/auth/dev-token       (Mints HS256 JWT in AUTH_MODE=dev for local testing)
  GET   /api/runs                 (Recent run history for authenticated user)
  POST  /api/runs                 (4 Security Gates -> Fast 201 ticket)
  GET   /api/runs/{id}            (Full Neon timeline + pending_hitl recovery snapshot)
  GET   /api/runs/{id}/stream     (Typed SSE stream through Intent + Round 1-2 -> HITL Gate 1)
  POST  /api/runs/{id}/steer      (Resumes Neon checkpoint through Judge + Verifier -> Gate 2)
  POST  /api/runs/{id}/approve    (Idempotent Gate 2 GitHub Write / Reject)
  PATCH /api/reports/{id}/share   (Toggle public /share/[token] link)
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from langgraph.types import Command

from app.auth import (
    AuthUser,
    create_access_token,
    enforce_daily_quota,
    get_current_user,
)
from app.config import get_settings
from app.db import (
    close_db_pool,
    create_run_record,
    get_idempotency_record,
    get_run_with_steps,
    init_db_and_checkpointer,
    list_user_runs,
    purge_expired_checkpoints,
    toggle_report_share,
    update_run_status,
)
from app.graph.state import EphemeralCredentials, ephemeral_creds_var
from app.graph.workflow import (
    build_discussion_card,
    build_summary_bullets,
    compile_council_graph,
)
from app.llm_router import llm_router
from app.observability import observability
from app.prompts.registry import PROMPT_VERSION
from app.schemas import (
    ApproveRequest,
    CreateRunRequest,
    CreateRunResponse,
    RunDetailResponse,
    RunStepOut,
    RunSummaryOut,
    ShareToggleRequest,
    SteerRequest,
    normalize_tradeoff_questions,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger("councilexec.api")
settings = get_settings()

# Render 512 MB RAM guard (acquired for active streaming only; always released on pause/exit)
run_semaphore = asyncio.Semaphore(settings.max_concurrent_runs)
_compiled_graph = None
_active_streams: int = 0
_streams_drained_event: asyncio.Event | None = None


def _sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n"


def _validate_uuid(val: str, label: str = "run_id") -> None:
    try:
        uuid.UUID(val)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid {label} UUID format.") from exc


def _resolve_byok_headers(
    x_byok_provider: str | None,
    x_byok_key: str | None,
    x_byok_model: str | None,
    x_user_llm_provider: str | None,
    x_user_llm_key: str | None,
    x_user_llm_model: str | None,
) -> tuple[str | None, str | None, str | None]:
    provider = x_byok_provider or x_user_llm_provider
    key = x_byok_key or x_user_llm_key
    model = x_byok_model or x_user_llm_model
    return provider, key, model


def _reconstruct_pending_hitl(run_data: dict[str, Any]) -> dict[str, Any] | None:
    """Reconstruct pending HITL Gate 1 or Gate 2 payload from saved steps/report (0 LLM calls)."""
    st = run_data.get("status")
    run_id = run_data["run_id"]
    steps = run_data.get("steps") or []

    intent_mode = "architecture_spec"
    rebuttal_payload: dict[str, Any] = {}
    judge_payload: dict[str, Any] = {}
    for s in steps:
        if s.get("node_name") == "intent_router":
            intent_mode = (s.get("payload_json") or {}).get("mode", intent_mode)
        elif s.get("node_name") == "architect_rebuttal":
            rebuttal_payload = s.get("payload_json") or {}
        elif s.get("node_name") == "neutral_judge":
            judge_payload = s.get("payload_json") or {}

    if st in ("paused_steer", "waiting_steer"):
        questions = [
            q.model_dump()
            for q in normalize_tradeoff_questions(
                rebuttal_payload.get("unresolved_tradeoffs"),
                fallback_default=True,
                limit=3,
            )
        ]
        return {
            "gate": "steer",
            "run_id": run_id,
            "mode": intent_mode,
            "questions": questions,
            "unresolved_tradeoffs": questions,
            "prompt": "Resolve these tradeoffs so the 3rd-Company Neutral Judge can lock the final output.",
        }

    if st in ("waiting_approve", "paused_approve"):
        rep = run_data.get("report") or {}
        title = judge_payload.get("title") or "CouncilExec Report"
        md = rep.get("spec_markdown") or judge_payload.get("spec_markdown") or ""
        return {
            "gate": "approve",
            "run_id": run_id,
            "preview": {
                "target": "GitHub Secret Gist (councilexec_plan.md)",
                "title": title,
                "markdown_chars": len(md),
            },
        }
    return None


def _track_stream_enter() -> None:
    global _active_streams, _streams_drained_event
    _active_streams += 1
    if _streams_drained_event is None:
        _streams_drained_event = asyncio.Event()
    _streams_drained_event.clear()


def _track_stream_exit() -> None:
    global _active_streams, _streams_drained_event
    _active_streams = max(0, _active_streams - 1)
    if _active_streams == 0 and _streams_drained_event is not None:
        _streams_drained_event.set()


async def _drain_active_streams(timeout_s: float = 5.0) -> None:
    if _active_streams <= 0 or _streams_drained_event is None:
        return
    try:
        logger.info("Draining %d active stream(s) before shutdown...", _active_streams)
        await asyncio.wait_for(_streams_drained_event.wait(), timeout=timeout_s)
    except asyncio.TimeoutError:
        logger.warning("Shutdown drain timeout reached with %d active stream(s).", _active_streams)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _compiled_graph
    checkpointer = await init_db_and_checkpointer()
    _compiled_graph = compile_council_graph(checkpointer)
    await purge_expired_checkpoints(settings.checkpoint_retention_days)
    try:
        yield
    finally:
        await _drain_active_streams(timeout_s=5.0)
        _compiled_graph = None
        await observability.ashutdown()
        await llm_router.aclose()
        await close_db_pool()


app = FastAPI(title="CouncilExec API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Idempotency-Key",
        "X-Idempotency-Key",
        "X-BYOK-Key",
        "X-BYOK-Provider",
        "X-BYOK-Model",
        "X-User-LLM-Key",
        "X-User-LLM-Provider",
        "X-User-LLM-Model",
        "X-User-GitHub-Token",
    ],
)


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Ensure unexpected errors return JSON with CORS headers even when ServerErrorMiddleware catches them."""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    headers: dict[str, str] = {}
    origin = request.headers.get("origin")
    allowed = get_settings().cors_origins_list
    if origin and ("*" in allowed or origin in allowed):
        headers = {
            "Access-Control-Allow-Origin": origin,
            "Access-Control-Allow-Credentials": "true",
            "Vary": "Origin",
        }
    return JSONResponse(
        status_code=500,
        content={"detail": f"Internal server error: {type(exc).__name__}"},
        headers=headers,
    )


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Zero-DB liveness check (never touches Neon Postgres)."""
    return {"status": "ok", "version": "1.0.0", "prompt_version": PROMPT_VERSION}


@app.get("/api/providers/status")
async def provider_status() -> dict[str, Any]:
    """Expose active providers, configured models, and per-(provider, model) CircuitBreakers."""
    cur_settings = get_settings()
    return {
        "configured": {
            "gemini": bool(cur_settings.gemini_api_key),
            "groq": bool(cur_settings.groq_api_key),
            "openrouter": bool(cur_settings.openrouter_api_key),
            "tavily": bool(cur_settings.tavily_api_key),
            "langfuse": observability.enabled,
        },
        "models": {
            "gemini": cur_settings.gemini_model,
            "groq": cur_settings.groq_model,
            "openrouter": cur_settings.openrouter_model,
        },
        "circuit_breakers": llm_router.breaker.snapshot(),
        "auth_mode": cur_settings.auth_mode,
        "prompt_version": PROMPT_VERSION,
    }


@app.get("/api/auth/me")
async def auth_me(user: AuthUser = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "user_id": user.user_id,
        "username": user.username,
        "auth_mode": get_settings().auth_mode,
        "is_dev_fallback": user.is_dev_fallback,
    }


@app.post("/api/auth/dev-token")
async def issue_dev_token(username: str = "local_builder") -> dict[str, str]:
    """Local dev-only HS256 JWT minter for testing JWT verification end-to-end."""
    cur_settings = get_settings()
    if cur_settings.auth_mode.lower() != "dev":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Dev token endpoint is disabled when AUTH_MODE != dev.",
        )
    token = create_access_token(
        subject=f"dev_{username}",
        username=username,
        email=f"{username}@councilexec.local",
    )
    return {"access_token": token, "token_type": "bearer"}


@app.get("/api/runs", response_model=list[RunSummaryOut])
async def list_runs(
    limit: int = 20,
    user: AuthUser = Depends(get_current_user),
) -> list[RunSummaryOut]:
    rows = await list_user_runs(user.user_id, limit=limit)
    return [RunSummaryOut(**r) for r in rows]


@app.post("/api/runs", response_model=CreateRunResponse, status_code=status.HTTP_201_CREATED)
async def create_run(
    body: CreateRunRequest,
    user: AuthUser = Depends(get_current_user),
    x_byok_key: str | None = Header(default=None),
    x_byok_provider: str | None = Header(default=None),
    x_user_llm_key: str | None = Header(default=None),
    x_user_llm_provider: str | None = Header(default=None),
) -> CreateRunResponse:
    byok_p, byok_k, _ = _resolve_byok_headers(
        x_byok_provider, x_byok_key, None, x_user_llm_provider, x_user_llm_key, None
    )
    await enforce_daily_quota(user, byok_k, byok_p)
    record = await create_run_record(
        user_id=user.user_id,
        goal=body.goal,
        config_json={
            "constraints": body.constraints,
            "models": body.models.model_dump(),
            "enabled_tools": body.enabled_tools,
            "github_repo": body.github_repo,
            "prompt_version": PROMPT_VERSION,
        },
    )
    return CreateRunResponse(**record)


@app.get("/api/runs/{run_id}", response_model=RunDetailResponse)
async def get_run(
    run_id: str,
    user: AuthUser = Depends(get_current_user),
) -> RunDetailResponse:
    _validate_uuid(run_id)
    data = await get_run_with_steps(run_id, user_id=user.user_id)
    if not data:
        raise HTTPException(status_code=404, detail="Run not found.")

    intent_mode: str | None = None
    diversity_degraded = False
    enriched_steps: list[RunStepOut] = []
    for raw_step in data.get("steps") or []:
        payload = raw_step.get("payload_json") or {}
        node = raw_step.get("node_name", "")
        if node == "intent_router" and payload.get("mode"):
            intent_mode = payload.get("mode")
        if node == "deterministic_verify":
            diversity_degraded = bool(payload.get("diversity_degraded", False))
        enriched_steps.append(
            RunStepOut(
                **raw_step,
                summary_bullets=build_summary_bullets(node, payload),
            )
        )

    return RunDetailResponse(
        run_id=data["run_id"],
        thread_id=data["thread_id"],
        goal=data["goal"],
        status=data["status"],
        intent_mode=intent_mode,
        diversity_degraded=diversity_degraded,
        config_json=data["config_json"],
        total_tokens=data["total_tokens"],
        latency_ms=data["latency_ms"],
        error_message=data.get("error_message"),
        created_at=data["created_at"],
        steps=enriched_steps,
        report=data.get("report"),
        pending_hitl=_reconstruct_pending_hitl(data),
    )


async def _stream_graph_execution(
    run_id: str,
    thread_id: str,
    graph_input: Any,
    creds: EphemeralCredentials,
    initial_tokens: int = 0,
    initial_latency_ms: int = 0,
    keepalive_interval_s: float = 10.0,
) -> AsyncIterator[str]:
    """Shared typed SSE streaming driver with durability='sync', keepalive heartbeat, & Langfuse tracing."""
    if _compiled_graph is None:
        yield _sse(
            "run_error",
            {
                "version": "1.0",
                "run_id": run_id,
                "code": "GraphNotInitialized",
                "message": "Server graph is not initialized.",
                "recoverable": False,
            },
        )
        return

    token = ephemeral_creds_var.set(creds)
    config = {"configurable": {"thread_id": thread_id}}
    total_tokens = initial_tokens
    total_latency_ms = initial_latency_ms
    llm_calls_count = 0
    final_status = "completed"
    failed_node_seen: str | None = None
    intent_mode_seen: str | None = None

    try:
        with observability.trace_run(
            run_id=run_id,
            intent_mode=intent_mode_seen,
            prompt_version=PROMPT_VERSION,
        ) as run_span:
            stream_iter = _compiled_graph.astream(
                graph_input,
                config=config,
                stream_mode=["updates", "custom"],
                durability="sync",
            ).__aiter__()
            pending_next: asyncio.Task[tuple[str, Any]] | None = None
            try:
                while True:
                    if pending_next is None:
                        pending_next = asyncio.create_task(stream_iter.__anext__())
                    done, _ = await asyncio.wait(
                        {pending_next},
                        timeout=keepalive_interval_s,
                    )
                    if pending_next not in done:
                        yield ": keepalive\n\n"
                        continue
                    try:
                        mode, chunk = pending_next.result()
                    except StopAsyncIteration:
                        pending_next = None
                        break
                    finally:
                        pending_next = None

                    if mode == "custom" and isinstance(chunk, dict):
                        ev_name = str(chunk.get("event") or "message")
                        ev_data = chunk.get("data") or {}
                        yield _sse(ev_name, {"version": "1.0", **ev_data})
                        continue

                    if mode != "updates" or not isinstance(chunk, dict):
                        continue

                    if "__interrupt__" in chunk:
                        intr_tuple = chunk["__interrupt__"]
                        intr_payload = intr_tuple[0].value if intr_tuple else {}
                        gate = str(intr_payload.get("gate", "steer"))
                        new_status = "paused_steer" if gate == "steer" else "waiting_approve"
                        await update_run_status(run_id, new_status)
                        yield _sse(
                            "hitl_required",
                            {
                                "version": "1.0",
                                "gate": gate,
                                "payload": {**intr_payload, "slot_released": True},
                            },
                        )
                        return

                    for node_name, update in chunk.items():
                        if not isinstance(update, dict):
                            continue
                        if "llm_calls_count" in update:
                            llm_calls_count = int(update["llm_calls_count"] or llm_calls_count)
                        if update.get("degraded_error"):
                            deg_err = update["degraded_error"]
                            final_status = str(deg_err.get("status") or "failed")
                            failed_node_seen = deg_err.get("failed_node") or deg_err.get("node")

                        meta = update.get("last_step_meta")
                        if not isinstance(meta, dict):
                            continue

                        resolved_node = str(
                            meta.get("node")
                            or meta.get("failed_node")
                            or (failed_node_seen if node_name == "__default_error_handler__" else node_name)
                        )
                        t_in = int(meta.get("tokens_in") or 0)
                        t_out = int(meta.get("tokens_out") or 0)
                        lat = int(meta.get("latency_ms") or 0)
                        total_tokens += t_in + t_out
                        total_latency_ms += lat
                        payload = meta.get("payload") or {}

                        if resolved_node == "intent_router" and meta.get("agent_role") != "system":
                            intent_mode_seen = payload.get("mode", "architecture_spec")
                            if intent_mode_seen == "out_of_scope":
                                final_status = "rejected_out_of_scope"
                            yield _sse(
                                "intent_classified",
                                {
                                    "version": "1.0",
                                    "mode": intent_mode_seen,
                                    "reason": payload.get("reason", ""),
                                    "refusal_message": payload.get("refusal_message"),
                                    "prompt_version": PROMPT_VERSION,
                                },
                            )

                        if meta.get("fallback_used") or meta.get("diversity_degraded"):
                            yield _sse(
                                "provider_fallback",
                                {
                                    "version": "1.0",
                                    "node": resolved_node,
                                    "from_target": meta.get("target_provider") or "",
                                    "to_target": f"{meta.get('provider')}/{meta.get('model')}",
                                    "reason": meta.get("fallback_reason") or "provider fallback",
                                    "diversity_degraded": bool(meta.get("diversity_degraded", False)),
                                },
                            )

                        discussion_card = meta.get("discussion_card") or build_discussion_card(
                            resolved_node,
                            payload,
                            provider=str(meta.get("provider") or ""),
                            model=str(meta.get("model") or ""),
                            tokens_in=t_in,
                            tokens_out=t_out,
                            latency_ms=lat,
                            fallback_used=bool(meta.get("fallback_used", False)),
                            fallback_reason=meta.get("fallback_reason"),
                            diversity_degraded=bool(meta.get("diversity_degraded", False)),
                            status_override=meta.get("status"),
                            agent_role_override=meta.get("agent_role"),
                            failed_node=meta.get("failed_node"),
                            display_title=meta.get("display_title"),
                        )

                        node_event_payload: dict[str, Any] = {
                            "version": "1.0",
                            "step_id": meta.get("step_id"),
                            "node": resolved_node,
                            "agent_role": meta.get("agent_role") or discussion_card["agent_role"],
                            "status": discussion_card["status"],
                            "round": meta.get("round", 0),
                            "provider": meta.get("provider"),
                            "model": meta.get("model"),
                            "tokens_in": t_in,
                            "tokens_out": t_out,
                            "latency_ms": lat,
                            "diversity_degraded": bool(meta.get("diversity_degraded", False)),
                            "fallback_used": bool(meta.get("fallback_used", False)),
                            "prompt_version": meta.get("prompt_version") or PROMPT_VERSION,
                            "summary_bullets": meta.get("summary_bullets") or discussion_card["points"],
                            "discussion_card": discussion_card,
                            "raw_payload": payload,
                        }
                        failed_node_val = meta.get("failed_node") or discussion_card.get("failed_node")
                        display_title_val = meta.get("display_title") or discussion_card.get("display_title")
                        if failed_node_val:
                            node_event_payload["failed_node"] = failed_node_val
                        if display_title_val:
                            node_event_payload["display_title"] = display_title_val

                        yield _sse("node_completed", node_event_payload)

                        if resolved_node == "deterministic_verify":
                            ver = meta.get("verification_summary") or payload.get("verification_summary") or {}
                            yield _sse(
                                "verification_result",
                                {
                                    "version": "1.0",
                                    "grounding_ratio": ver.get("grounding_ratio", 0.0),
                                    "verified_urls": ver.get("verified_urls", []),
                                    "unverified_urls": ver.get("unverified_urls", []),
                                    "mermaid_valid": ver.get("mermaid_valid"),
                                    "mermaid_skipped": ver.get("mermaid_skipped", False),
                                    "mermaid_repair_used": ver.get("mermaid_repair_used", False),
                                },
                            )
                            yield _sse(
                                "artifact_ready",
                                {
                                    "version": "1.0",
                                    "report_id": payload.get("report_id"),
                                    "share_token": payload.get("share_token"),
                                    "mode": payload.get("mode", "architecture_spec"),
                                    "title": payload.get("title", ""),
                                    "executive_verdict": payload.get("executive_verdict"),
                                    "winner_by_use_case": payload.get("winner_by_use_case"),
                                    "spec_markdown": payload.get("spec_markdown", ""),
                                    "mermaid_code": payload.get("mermaid_code"),
                                    "citations": payload.get("citations") or [],
                                },
                            )
            finally:
                if pending_next is not None and not pending_next.done():
                    pending_next.cancel()
                    with contextlib.suppress(asyncio.CancelledError, StopAsyncIteration, Exception):
                        await pending_next
                aclose_fn = getattr(stream_iter, "aclose", None)
                if callable(aclose_fn):
                    with contextlib.suppress(Exception):
                        await aclose_fn()

            run_span.update(
                metadata={
                    "status": final_status,
                    "intent_mode": intent_mode_seen or "unknown",
                    "total_tokens": total_tokens,
                    "total_latency_ms": total_latency_ms,
                    "llm_calls_count": llm_calls_count,
                }
            )

        await observability.aflush()
        completed_payload: dict[str, Any] = {
            "version": "1.0",
            "run_id": run_id,
            "status": final_status,
            "total_tokens": total_tokens,
            "total_latency_ms": total_latency_ms,
            "llm_calls_count": llm_calls_count,
            "prompt_version": PROMPT_VERSION,
        }
        if failed_node_seen:
            completed_payload["failed_node"] = failed_node_seen
        yield _sse("run_completed", completed_payload)
    except Exception as exc:
        logger.exception("Graph stream error for run %s", run_id)
        await update_run_status(run_id, "failed", error_message=str(exc))
        await observability.aflush()
        yield _sse(
            "run_error",
            {
                "version": "1.0",
                "run_id": run_id,
                "code": type(exc).__name__,
                "message": str(exc),
                "recoverable": False,
            },
        )
    finally:
        ephemeral_creds_var.reset(token)


@app.get("/api/runs/{run_id}/stream")
async def stream_run(
    run_id: str,
    user: AuthUser = Depends(get_current_user),
    x_byok_key: str | None = Header(default=None),
    x_byok_provider: str | None = Header(default=None),
    x_byok_model: str | None = Header(default=None),
    x_user_llm_key: str | None = Header(default=None),
    x_user_llm_provider: str | None = Header(default=None),
    x_user_llm_model: str | None = Header(default=None),
) -> StreamingResponse:
    _validate_uuid(run_id)
    run_data = await get_run_with_steps(run_id, user_id=user.user_id)
    if not run_data:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run_data["status"] != "queued":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run is in status '{run_data['status']}'; initial stream requires 'queued'.",
        )

    try:
        await asyncio.wait_for(run_semaphore.acquire(), timeout=0.05)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server busy: max 3 live debates running (512 MB cap). Retry in 30s.",
            headers={"Retry-After": "30"},
        ) from exc

    cfg = run_data.get("config_json") or {}
    constraints = cfg.get("constraints") or []
    initial_state = {
        "run_id": run_id,
        "user_id": user.user_id,
        "goal": run_data["goal"],
        "constraints": constraints,
        "model_config": cfg.get("models") or {},
        "enabled_tools": cfg.get("enabled_tools") or [],
        "github_repo": cfg.get("github_repo"),
        "prompt_version": PROMPT_VERSION,
        "fetched_tool_urls": [],
        "verified_evidence": [],
        "diversity_degraded": False,
        "llm_calls_count": 0,
        "search_calls_count": 0,
        "fetch_calls_count": 0,
        "repair_attempts": 0,
    }

    byok_p, byok_k, byok_m = _resolve_byok_headers(
        x_byok_provider, x_byok_key, x_byok_model,
        x_user_llm_provider, x_user_llm_key, x_user_llm_model,
    )
    creds = EphemeralCredentials(byok_provider=byok_p, byok_key=byok_k, byok_model=byok_m)

    _track_stream_enter()

    async def wrapped() -> AsyncIterator[str]:
        try:
            await update_run_status(run_id, "running")
            yield _sse(
                "run_started",
                {
                    "version": "1.0",
                    "run_id": run_id,
                    "goal": run_data["goal"],
                    "constraints": constraints,
                    "prompt_version": PROMPT_VERSION,
                },
            )
            async for frame in _stream_graph_execution(
                run_id=run_id,
                thread_id=run_data["thread_id"],
                graph_input=initial_state,
                creds=creds,
            ):
                yield frame
        except Exception as exc:
            logger.exception("Stream wrapper setup error for run %s", run_id)
            yield _sse(
                "run_error",
                {
                    "version": "1.0",
                    "run_id": run_id,
                    "code": type(exc).__name__,
                    "message": str(exc),
                    "recoverable": False,
                },
            )
        finally:
            run_semaphore.release()
            _track_stream_exit()

    return StreamingResponse(
        wrapped(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/api/runs/{run_id}/steer")
async def steer_run(
    run_id: str,
    body: SteerRequest,
    user: AuthUser = Depends(get_current_user),
    x_byok_key: str | None = Header(default=None),
    x_byok_provider: str | None = Header(default=None),
    x_byok_model: str | None = Header(default=None),
    x_user_llm_key: str | None = Header(default=None),
    x_user_llm_provider: str | None = Header(default=None),
    x_user_llm_model: str | None = Header(default=None),
) -> StreamingResponse:
    """HITL Gate 1 Resume: Loads durable Neon checkpoint & streams Judge + Verifier."""
    _validate_uuid(run_id)
    run_data = await get_run_with_steps(run_id, user_id=user.user_id)
    if not run_data:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run_data["status"] not in ("paused_steer", "waiting_steer"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run is in status '{run_data['status']}'; steering requires 'paused_steer'.",
        )

    try:
        await asyncio.wait_for(run_semaphore.acquire(), timeout=0.05)
    except asyncio.TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Server busy (3 active runs). Retry in 30s.",
            headers={"Retry-After": "30"},
        ) from exc

    byok_p, byok_k, byok_m = _resolve_byok_headers(
        x_byok_provider, x_byok_key, x_byok_model,
        x_user_llm_provider, x_user_llm_key, x_user_llm_model,
    )
    creds = EphemeralCredentials(byok_provider=byok_p, byok_key=byok_k, byok_model=byok_m)

    _track_stream_enter()

    async def wrapped() -> AsyncIterator[str]:
        try:
            await update_run_status(run_id, "running")
            yield _sse(
                "run_started",
                {
                    "version": "1.0",
                    "run_id": run_id,
                    "goal": run_data["goal"],
                    "constraints": (run_data.get("config_json") or {}).get("constraints") or [],
                    "resumed_gate": "steer",
                    "prompt_version": PROMPT_VERSION,
                },
            )
            async for frame in _stream_graph_execution(
                run_id=run_id,
                thread_id=run_data["thread_id"],
                graph_input=Command(resume=body.to_resume_payload()),
                creds=creds,
                initial_tokens=int(run_data.get("total_tokens") or 0),
                initial_latency_ms=int(run_data.get("latency_ms") or 0),
            ):
                yield frame
        except Exception as exc:
            logger.exception("Steer wrapper setup error for run %s", run_id)
            yield _sse(
                "run_error",
                {
                    "version": "1.0",
                    "run_id": run_id,
                    "code": type(exc).__name__,
                    "message": str(exc),
                    "recoverable": True,
                },
            )
        finally:
            run_semaphore.release()
            _track_stream_exit()

    return StreamingResponse(
        wrapped(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/api/runs/{run_id}/approve")
async def approve_run(
    run_id: str,
    body: ApproveRequest,
    user: AuthUser = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    x_idempotency_key: str | None = Header(default=None, alias="X-Idempotency-Key"),
    x_user_github_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """HITL Gate 2: Idempotent GitHub Gist execution or local-only rejection."""
    _validate_uuid(run_id)
    raw_idem = (x_idempotency_key or idempotency_key or "").strip()
    if len(raw_idem) < 6:
        raise HTTPException(
            status_code=400,
            detail="Missing required X-Idempotency-Key (or Idempotency-Key) header.",
        )

    idem_key = f"{user.user_id}:{run_id}:{raw_idem}"
    cached = await get_idempotency_record(idem_key)
    if cached and not cached.get("_pending"):
        if "external_action" in cached:
            return {**cached, "idempotent_replay": True}
        return {
            "run_id": run_id,
            "status": "completed",
            "external_action": cached,
            "idempotent_replay": True,
        }

    run_data = await get_run_with_steps(run_id, user_id=user.user_id)
    if not run_data:
        raise HTTPException(status_code=404, detail="Run not found.")
    if run_data["status"] not in ("waiting_approve", "paused_approve"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run is in status '{run_data['status']}'; approval requires 'waiting_approve'.",
        )

    token = ephemeral_creds_var.set(EphemeralCredentials(github_token=x_user_github_token))
    try:
        config = {"configurable": {"thread_id": run_data["thread_id"]}}
        final_state = await _compiled_graph.ainvoke(
            Command(
                resume={
                    "action": body.action,
                    "edited_title": body.edited_title,
                    "dry_run": body.dry_run,
                    "idempotency_key": raw_idem,
                }
            ),
            config=config,
            durability="sync",
        )
        ext = final_state.get("github_result") or {}
        return {
            "run_id": run_id,
            "status": "completed",
            "external_action": ext,
            "idempotent_replay": bool(ext.get("idempotent_replay", False)),
        }
    except Exception as exc:
        logger.exception("Approve gate error for run %s", run_id)
        raise HTTPException(status_code=502, detail=f"External publish failed: {exc}") from exc
    finally:
        ephemeral_creds_var.reset(token)


@app.patch("/api/reports/{report_id}/share")
async def share_report(
    report_id: str,
    body: ShareToggleRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    _validate_uuid(report_id, "report_id")
    updated = await toggle_report_share(report_id, user.user_id, body.is_public)
    if not updated:
        raise HTTPException(status_code=404, detail="Report not found.")
    return {
        "report_id": updated["id"],
        "share_token": updated["share_token"],
        "is_public": updated["is_public"],
        "share_path": f"/share/{updated['share_token']}",
    }
