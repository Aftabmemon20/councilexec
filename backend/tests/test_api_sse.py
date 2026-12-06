"""
Phase 3 API, Typed SSE Contract, Reconnect Recovery & Production Guard Tests.
Runs deterministically offline via httpx.ASGITransport + MemorySaver + MockTransport.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import MemorySaver

import app.auth as auth_mod
import app.db as db_mod
import app.graph.workflow as wf
import app.main as main_mod
import app.tools as tools_mod
from app.config import get_settings
from app.llm_router import LLMRouter


class ApiFakeDb:
    """In-memory DB layer simulating Neon runs, run_steps, reports, and idempotency."""

    def __init__(self) -> None:
        self.user_id = str(uuid.uuid4())
        self.runs: dict[str, dict[str, Any]] = {}
        self.steps: dict[str, list[dict[str, Any]]] = {}
        self.reports: dict[str, dict[str, Any]] = {}
        self.tool_cache: dict[str, dict[str, Any]] = {}
        self.idempotency: dict[str, dict[str, Any]] = {}

    async def upsert_user(self, github_id: str, username: str, email: str | None = None) -> str:
        return self.user_id

    async def count_user_runs_today(self, user_id: str) -> int:
        return len(self.runs)

    async def create_run_record(
        self, user_id: str, goal: str, config_json: dict[str, Any]
    ) -> dict[str, str]:
        run_id = str(uuid.uuid4())
        thread_id = f"thr_{run_id[:8]}"
        self.runs[run_id] = {
            "run_id": run_id,
            "user_id": user_id,
            "thread_id": thread_id,
            "goal": goal,
            "status": "queued",
            "config_json": config_json,
            "total_tokens": 0,
            "latency_ms": 0,
            "error_message": None,
            "created_at": datetime.now(timezone.utc),
        }
        self.steps[run_id] = []
        return {"run_id": run_id, "thread_id": thread_id, "status": "queued"}

    async def list_user_runs(self, user_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return [r for r in self.runs.values() if r["user_id"] == user_id][:limit]

    async def get_run_with_steps(self, run_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        r = self.runs.get(run_id)
        if not r or (user_id and r["user_id"] != user_id):
            return None
        return {
            **r,
            "steps": list(self.steps.get(run_id, [])),
            "report": self.reports.get(run_id),
        }

    async def update_run_status(
        self,
        run_id: str,
        status: str,
        add_tokens: int = 0,
        add_latency_ms: int = 0,
        error_message: str | None = None,
    ) -> None:
        r = self.runs[run_id]
        r["status"] = status
        r["total_tokens"] += add_tokens
        r["latency_ms"] += add_latency_ms
        if error_message is not None:
            r["error_message"] = error_message

    async def save_run_step(
        self,
        run_id: str,
        node_name: str,
        provider_used: str,
        model_used: str,
        payload_json: dict[str, Any],
        tokens_in: int,
        tokens_out: int,
        latency_ms: int,
    ) -> str:
        sid = str(uuid.uuid4())
        self.steps.setdefault(run_id, []).append(
            {
                "id": sid,
                "node_name": node_name,
                "provider_used": provider_used,
                "model_used": model_used,
                "payload_json": payload_json,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "latency_ms": latency_ms,
                "created_at": datetime.now(timezone.utc),
            }
        )
        return sid

    async def save_report(
        self,
        run_id: str,
        user_id: str,
        spec_markdown: str,
        mermaid_code: str,
        citations: list[str],
        verification_summary: dict[str, Any],
        external_action_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        rep = {
            "id": str(uuid.uuid4()),
            "run_id": run_id,
            "user_id": user_id,
            "share_token": "tok_api_test",
            "is_public": False,
            "spec_markdown": spec_markdown,
            "mermaid_code": mermaid_code,
            "citations_json": citations,
            "verification_summary": verification_summary,
            "external_action_result": external_action_result,
            "created_at": datetime.now(timezone.utc),
        }
        self.reports[run_id] = rep
        return rep

    async def update_report_external_action(self, run_id: str, result_json: dict[str, Any]) -> None:
        if run_id in self.reports:
            self.reports[run_id]["external_action_result"] = result_json

    async def get_tool_cache(self, cache_key: str) -> dict[str, Any] | None:
        return self.tool_cache.get(cache_key)

    async def set_tool_cache(self, cache_key: str, tool_name: str, response_json: dict[str, Any], ttl_hours: int = 24) -> None:
        self.tool_cache[cache_key] = response_json

    async def get_idempotency_record(self, key: str) -> dict[str, Any] | None:
        return self.idempotency.get(key)

    async def save_idempotency_record(self, key: str, user_id: str, run_id: str, response_json: dict[str, Any]) -> bool:
        if key in self.idempotency:
            return False
        self.idempotency[key] = response_json
        return True

    async def update_idempotency_record(self, key: str, response_json: dict[str, Any]) -> None:
        self.idempotency[key] = response_json

    async def delete_idempotency_record(self, key: str) -> None:
        self.idempotency.pop(key, None)


def _parse_sse_frames(text: str) -> list[tuple[str, dict[str, Any]]]:
    frames: list[tuple[str, dict[str, Any]]] = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev = "message"
        data_raw = "{}"
        for line in block.splitlines():
            if line.startswith("event:"):
                ev = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_raw = line.split(":", 1)[1].strip()
        frames.append((ev, json.loads(data_raw)))
    return frames


@pytest.fixture
def api_env(monkeypatch) -> ApiFakeDb:
    db = ApiFakeDb()
    auth_mod.ip_limiter._hits.clear()
    monkeypatch.setattr(auth_mod, "upsert_user", db.upsert_user)
    monkeypatch.setattr(auth_mod, "count_user_runs_today", db.count_user_runs_today)
    monkeypatch.setattr(main_mod, "create_run_record", db.create_run_record)
    monkeypatch.setattr(main_mod, "list_user_runs", db.list_user_runs)
    monkeypatch.setattr(main_mod, "get_run_with_steps", db.get_run_with_steps)
    monkeypatch.setattr(main_mod, "update_run_status", db.update_run_status)
    monkeypatch.setattr(main_mod, "get_idempotency_record", db.get_idempotency_record)

    monkeypatch.setattr(wf, "save_run_step", db.save_run_step)
    monkeypatch.setattr(wf, "update_run_status", db.update_run_status)
    monkeypatch.setattr(wf, "save_report", db.save_report)
    monkeypatch.setattr(wf, "update_report_external_action", db.update_report_external_action)
    monkeypatch.setattr(wf, "get_idempotency_record", db.get_idempotency_record)
    monkeypatch.setattr(wf, "save_idempotency_record", db.save_idempotency_record)
    monkeypatch.setattr(wf, "update_idempotency_record", db.update_idempotency_record)
    monkeypatch.setattr(wf, "delete_idempotency_record", db.delete_idempotency_record)
    monkeypatch.setattr(tools_mod, "get_tool_cache", db.get_tool_cache)
    monkeypatch.setattr(tools_mod, "set_tool_cache", db.set_tool_cache)

    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk_or_test")
    get_settings.cache_clear()
    monkeypatch.setattr(main_mod, "_compiled_graph", wf.compile_council_graph(MemorySaver()))
    monkeypatch.setattr(main_mod, "run_semaphore", asyncio.Semaphore(3))
    return db


@pytest.mark.asyncio
async def test_health_touches_zero_db_connections(monkeypatch):
    def explode_pool():
        raise AssertionError("DB pool must NOT be touched by /health")

    monkeypatch.setattr(db_mod, "get_pool", explode_pool)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_typed_sse_stream_order_reconnect_recovery_and_approve(api_env: ApiFakeDb, monkeypatch):
    async def mock_search(query: str) -> dict[str, Any]:
        return {
            "query": query,
            "provider": "tavily",
            "cache_hit": False,
            "results": [
                {
                    "title": "Render Docs",
                    "url": "https://render.com/docs/free",
                    "content": tools_mod.sanitize_untrusted_source("https://render.com/docs/free", "Free tier info"),
                }
            ],
        }

    async def mock_fetch(url: str) -> dict[str, Any]:
        return {"url": url, "cache_hit": True, "content": tools_mod.sanitize_untrusted_source(url, "Fetched doc")}

    monkeypatch.setattr(wf, "tavily_web_search", mock_search)
    monkeypatch.setattr(wf, "jina_fetch_url", mock_fetch)

    def llm_handler(request: httpx.Request) -> httpx.Response:
        sys_p = json.loads(request.content.decode("utf-8"))["messages"][0]["content"]
        if "intent classifier" in sys_p:
            obj = {"mode": "architecture_spec", "reason": "System design"}
        elif "Proposal v1" in sys_p:
            obj = {
                "summary": "$0 webhook architecture.",
                "architecture_steps": ["FastAPI ingest", "Neon persistence"],
                "key_choices": [{"choice": "Neon", "reason": "Serverless Postgres"}],
                "assumptions_to_verify": ["Render free tier limits"],
            }
        elif "adversarial staff engineer" in sys_p:
            obj = {
                "flaws": ["Cold starts"],
                "missing_constraints": ["Rate limiting"],
                "claims_to_search": ["Render cold start latency"],
                "tradeoff_questions": ["Async 202 vs Sync 200?"],
            }
        elif "Final Rebuttal" in sys_p:
            obj = {
                "accepted_fixes": ["Added rate limiter"],
                "rebuttals": ["Neon stays warm via pool"],
                "updated_steps": ["Verify HMAC", "Queue task"],
                "unresolved_tradeoffs": ["Prefer async 202 ack?"],
            }
        else:
            obj = {
                "title": "Verified Webhook Spec",
                "spec_markdown": "## Overview\nFastAPI + Neon [1].\n## Tradeoffs & Risks\nCold start risk [1].",
                "mermaid_code": 'flowchart TB\n  A["FastAPI (Render)"] --> B[(Neon Postgres)]',
                "citations": ["https://render.com/docs/free"],
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(obj)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10},
            },
        )

    router = LLMRouter(transport=httpx.MockTransport(llm_handler))
    monkeypatch.setattr(wf, "llm_router", router)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
        ) as client:
            # 1. Create run
            r_create = await client.post(
                "/api/runs",
                json={"goal": "Design a $0 webhook processor on FastAPI and Neon"},
            )
            assert r_create.status_code == 201
            run_id = r_create.json()["run_id"]

            # 2. Stream Phase 1 (Intent -> Round 1 -> Grounding -> Round 2 -> HITL Gate 1)
            r_stream = await client.get(f"/api/runs/{run_id}/stream")
            assert r_stream.status_code == 200
            frames = _parse_sse_frames(r_stream.text)
            ev_names = [f[0] for f in frames]

            assert ev_names[0] == "run_started"
            assert frames[0][1].get("prompt_version")
            assert "intent_classified" in ev_names
            assert "node_started" in ev_names
            assert "tool_call" in ev_names
            assert "tool_result" in ev_names
            assert "node_completed" in ev_names
            assert ev_names[-1] == "hitl_required"
            assert frames[-1][1]["gate"] == "steer"

            # Verify node_started live indicator metadata
            started_frames = [d for ev, d in frames if ev == "node_started"]
            assert len(started_frames) >= 4
            for sf in started_frames:
                assert sf.get("agent_role")
                assert sf.get("target_provider")
                assert sf.get("target_model") is not None
                assert sf.get("action_label")

            # Verify node_completed rich discussion_card contract
            completed_cards = [d["discussion_card"] for ev, d in frames if ev == "node_completed" and "discussion_card" in d]
            assert len(completed_cards) >= 4
            required_card_keys = {
                "agent_role",
                "status",
                "headline",
                "points",
                "provider",
                "model",
                "tokens_in",
                "tokens_out",
                "latency_ms",
                "fallback_used",
                "fallback_reason",
                "diversity_degraded",
            }
            for card in completed_cards:
                assert required_card_keys.issubset(card.keys())
                assert card["status"] in ("completed", "degraded", "failed")
                assert isinstance(card["headline"], str) and len(card["headline"]) > 0
                assert isinstance(card["points"], list) and 1 <= len(card["points"]) <= 4

            # Verify ordering invariants
            assert ev_names.index("intent_classified") < ev_names.index("tool_call")
            assert ev_names.index("tool_call") < ev_names.index("tool_result")

            # 3. Reconnect recovery while paused at Gate 1 (0 LLM tokens!)
            r_rec1 = await client.get(f"/api/runs/{run_id}")
            assert r_rec1.status_code == 200
            d1 = r_rec1.json()
            assert d1["status"] == "paused_steer"
            assert d1["intent_mode"] == "architecture_spec"
            assert d1["pending_hitl"]["gate"] == "steer"
            assert len(d1["steps"]) == 5
            assert all(len(s["summary_bullets"]) >= 1 for s in d1["steps"])

            # 4. Resume via /steer -> Neutral Judge -> Deterministic Verify -> HITL Gate 2
            r_steer = await client.post(
                f"/api/runs/{run_id}/steer",
                json={"decisions": "Use async 202 ack"},
            )
            assert r_steer.status_code == 200
            steer_frames = _parse_sse_frames(r_steer.text)
            s_names = [f[0] for f in steer_frames]
            assert "verification_result" in s_names
            assert "artifact_ready" in s_names
            assert s_names[-1] == "hitl_required"
            assert steer_frames[-1][1]["gate"] == "approve"
            assert s_names.index("verification_result") < s_names.index("artifact_ready")

            # 5. Reconnect recovery while paused at Gate 2
            r_rec2 = await client.get(f"/api/runs/{run_id}")
            d2 = r_rec2.json()
            assert d2["status"] == "waiting_approve"
            assert d2["pending_hitl"]["gate"] == "approve"
            assert d2["report"]["share_token"] == "tok_api_test"

            # 6. Approve with X-Idempotency-Key twice -> 2nd returns idempotent_replay=True
            r_app1 = await client.post(
                f"/api/runs/{run_id}/approve",
                headers={"X-Idempotency-Key": "idem-key-001"},
                json={"action": "approve", "dry_run": True},
            )
            assert r_app1.status_code == 200
            assert r_app1.json()["idempotent_replay"] is False

            r_app2 = await client.post(
                f"/api/runs/{run_id}/approve",
                headers={"X-Idempotency-Key": "idem-key-001"},
                json={"action": "approve", "dry_run": True},
            )
            assert r_app2.status_code == 200
            assert r_app2.json()["idempotent_replay"] is True

            # 7. Completed recovery & run history list
            r_rec3 = await client.get(f"/api/runs/{run_id}")
            assert r_rec3.json()["status"] == "completed"
            assert r_rec3.json()["pending_hitl"] is None

            r_list = await client.get("/api/runs")
            assert r_list.status_code == 200
            assert len(r_list.json()) == 1
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_semaphore_limits_4th_concurrent_stream_and_releases_on_error(api_env: ApiFakeDb):
    # Pre-acquire all 3 semaphore slots to simulate 3 active live streams
    for _ in range(3):
        await main_mod.run_semaphore.acquire()

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
        ) as client:
            r_create = await client.post(
                "/api/runs",
                json={"goal": "Design a $0 concurrent webhook queue"},
            )
            run_id = r_create.json()["run_id"]
            r_4th = await client.get(f"/api/runs/{run_id}/stream")
            assert r_4th.status_code == 503
            assert r_4th.headers.get("retry-after") == "30"
    finally:
        for _ in range(3):
            main_mod.run_semaphore.release()


@pytest.mark.asyncio
async def test_jwt_auth_and_byok_quota_validation(api_env: ApiFakeDb, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("AUTH_MODE", "dev")
    get_settings.cache_clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
    ) as client:
        # Mint real HS256 JWT in dev mode
        r_tok = await client.post("/api/auth/dev-token?username=alice")
        assert r_tok.status_code == 200
        jwt_token = r_tok.json()["access_token"]

        # Switch to strict jwt mode: unauthenticated fails 401, Bearer succeeds
        monkeypatch.setenv("AUTH_MODE", "jwt")
        get_settings.cache_clear()
        r_unauth = await client.get("/api/auth/me")
        assert r_unauth.status_code == 401

        r_auth = await client.get(
            "/api/auth/me",
            headers={"Authorization": f"Bearer {jwt_token}"},
        )
        assert r_auth.status_code == 200
        assert r_auth.json()["username"] == "alice"
        assert r_auth.json()["is_dev_fallback"] is False

        # Dummy BYOK key cannot bypass daily quota (3 runs in jwt mode)
        for idx in range(3):
            ok = await client.post(
                "/api/runs",
                headers={"Authorization": f"Bearer {jwt_token}"},
                json={"goal": f"Design system architecture #{idx}"},
            )
            assert ok.status_code == 201

        blocked = await client.post(
            "/api/runs",
            headers={
                "Authorization": f"Bearer {jwt_token}",
                "X-BYOK-Key": "dummy",
                "X-BYOK-Provider": "openai",
            },
            json={"goal": "Design system architecture #4 with dummy key"},
        )
        assert blocked.status_code == 429

        # Valid-looking BYOK key passes quota check
        allowed = await client.post(
            "/api/runs",
            headers={
                "Authorization": f"Bearer {jwt_token}",
                "X-BYOK-Key": "sk-proj-1234567890abcdef",
                "X-BYOK-Provider": "openai",
            },
            json={"goal": "Design system architecture #4 with valid BYOK"},
        )
        assert allowed.status_code == 201

        # Modern Gemini AQ. BYOK key with frontend headers also bypasses 3/3 quota
        allowed_gemini_aq = await client.post(
            "/api/runs",
            headers={
                "Authorization": f"Bearer {jwt_token}",
                "X-BYOK-Key": "AQ.test_dummy_gemini_key_1234567890",
                "X-BYOK-Provider": "gemini",
                "X-BYOK-Model": "gemini-3.5-flash-lite",
            },
            json={
                "goal": "Design system architecture #5 with Gemini AQ BYOK",
                "models": {"architect": "gemini", "critic": "groq", "judge": "gemini"},
            },
        )
        assert allowed_gemini_aq.status_code == 201


@pytest.mark.asyncio
async def test_langfuse_observability_degrades_cleanly_to_noop(monkeypatch):
    from app.config import get_settings
    from app.observability import ObservabilityTracer, _NoOpObservation

    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "")
    get_settings.cache_clear()

    tracer = ObservabilityTracer()
    assert tracer.enabled is False

    with tracer.trace_run(run_id="run-noop", intent_mode="architecture_spec", prompt_version="2026.12.1") as root:
        assert isinstance(root, _NoOpObservation)
        with tracer.trace_node(node_name="architect_draft", agent_role="architect", provider="gemini", model="gemini-2.5-flash") as span:
            assert isinstance(span, _NoOpObservation)
            tracer.record_node_result(span, provider="gemini", model="gemini-2.5-flash", tokens_in=10, tokens_out=20, latency_ms=50)

    await tracer.aflush()
    await tracer.ashutdown()


@pytest.mark.asyncio
async def test_lifespan_shutdown_closes_db_and_llm_router_and_cors_headers(monkeypatch):
    closed = {"db": False, "router": False, "purged": False, "obs": False}

    async def fake_init():
        return MemorySaver()

    async def fake_purge(days: int = 7):
        closed["purged"] = True

    async def fake_close_db():
        closed["db"] = True

    async def fake_close_router():
        closed["router"] = True

    async def fake_obs_shutdown():
        closed["obs"] = True

    monkeypatch.setattr(main_mod, "init_db_and_checkpointer", fake_init)
    monkeypatch.setattr(main_mod, "purge_expired_checkpoints", fake_purge)
    monkeypatch.setattr(main_mod, "close_db_pool", fake_close_db)
    monkeypatch.setattr(main_mod.llm_router, "aclose", fake_close_router)
    monkeypatch.setattr(main_mod.observability, "ashutdown", fake_obs_shutdown)

    async with main_mod.lifespan(main_mod.app):
        assert main_mod._compiled_graph is not None
        assert closed["purged"] is True

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
        ) as client:
            preflight = await client.options(
                "/api/runs/00000000-0000-0000-0000-000000000000/approve",
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "X-Idempotency-Key, X-BYOK-Key",
                },
            )
            assert preflight.status_code == 200
            allow_hdrs = preflight.headers.get("access-control-allow-headers", "").lower()
            assert "x-idempotency-key" in allow_hdrs
            assert "x-byok-key" in allow_hdrs

    assert main_mod._compiled_graph is None
    assert closed["db"] is True
    assert closed["router"] is True
    assert closed["obs"] is True


@pytest.mark.asyncio
async def test_sse_error_handler_emits_clean_halted_metadata(api_env: ApiFakeDb, monkeypatch):
    def failing_handler(request: httpx.Request) -> httpx.Response:
        sys_p = json.loads(request.content.decode("utf-8"))["messages"][0]["content"]
        if "intent classifier" in sys_p:
            obj = {"mode": "architecture_spec", "reason": "System design"}
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(obj)}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 5},
                },
            )
        if "Proposal v1" in sys_p:
            obj = {
                "summary": "FastAPI ingest with Postgres storage.",
                "architecture_steps": ["Receive webhook", "Store row"],
                "key_choices": [{"choice": "Postgres", "reason": "ACID"}],
                "assumptions_to_verify": [],
            }
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(obj)}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 5},
                },
            )
        # Crash anon_critic cleanly without retry via 400
        return httpx.Response(400, text="Bad request on critic")

    router = LLMRouter(transport=httpx.MockTransport(failing_handler))
    monkeypatch.setattr(wf, "llm_router", router)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
        ) as client:
            r_create = await client.post(
                "/api/runs",
                json={"goal": "Design resilient SSE error propagation flow"},
            )
            assert r_create.status_code == 201
            run_id = r_create.json()["run_id"]

            r_stream = await client.get(f"/api/runs/{run_id}/stream")
            assert r_stream.status_code == 200
            frames = _parse_sse_frames(r_stream.text)
            completed_nodes = [d for ev, d in frames if ev == "node_completed"]
            halted = [d for d in completed_nodes if d.get("status") == "failed"]
            assert len(halted) == 1
            h = halted[0]
            assert h["node"] == "anon_critic"
            assert h["node"] != "__default_error_handler__"
            assert h["agent_role"] == "system"
            assert h["failed_node"] == "anon_critic"
            assert h["display_title"] == "Execution Halted"
            assert h["fallback_used"] is False
            card = h["discussion_card"]
            assert card["agent_role"] == "system"
            assert card["failed_node"] == "anon_critic"
            assert card["display_title"] == "Execution Halted"
            assert card["status"] == "failed"
            assert card["fallback_used"] is False

            run_done = [d for ev, d in frames if ev == "run_completed"][-1]
            assert run_done["status"] == "failed"
            assert run_done["failed_node"] == "anon_critic"
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_sse_keepalive_emits_while_slow_node_awaits_without_canceling(monkeypatch):
    class SlowFakeGraph:
        async def astream(self, graph_input, config=None, stream_mode=None, durability=None):
            yield ("custom", {"event": "node_started", "data": {"node": "neutral_judge", "agent_role": "judge", "target_provider": "openrouter", "target_model": "nemotron", "action_label": "Synthesizing..."}})
            await asyncio.sleep(0.14)
            yield (
                "updates",
                {
                    "neutral_judge": {
                        "llm_calls_count": 1,
                        "last_step_meta": {
                            "step_id": "s1",
                            "node": "neutral_judge",
                            "agent_role": "judge",
                            "provider": "openrouter",
                            "model": "nvidia/nemotron-3-ultra-550b-a55b:free",
                            "tokens_in": 100,
                            "tokens_out": 50,
                            "latency_ms": 140,
                            "payload": {"title": "Spec", "executive_verdict": "Go ahead."},
                        },
                    }
                },
            )

    monkeypatch.setattr(main_mod, "_compiled_graph", SlowFakeGraph())
    chunks: list[str] = []
    async for chunk in main_mod._stream_graph_execution(
        run_id="00000000-0000-0000-0000-000000000123",
        thread_id="thr-keep",
        graph_input={},
        creds=main_mod.EphemeralCredentials(),
        keepalive_interval_s=0.04,
    ):
        chunks.append(chunk)

    assert any(c == ": keepalive\n\n" for c in chunks)
    assert any(c.startswith("event: node_completed") for c in chunks)
    assert any(c.startswith("event: run_completed") for c in chunks)


@pytest.mark.asyncio
async def test_tenant_isolation_and_pydantic_input_caps(api_env: ApiFakeDb, monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("AUTH_MODE", "dev")
    get_settings.cache_clear()

    users_by_gh: dict[str, str] = {}

    async def multi_upsert(github_id: str, username: str, email: str | None = None) -> str:
        if github_id not in users_by_gh:
            users_by_gh[github_id] = str(uuid.uuid4())
        return users_by_gh[github_id]

    async def fake_toggle_share(report_id: str, user_id: str, is_public: bool):
        for rep in api_env.reports.values():
            if rep["id"] == report_id and rep["user_id"] == user_id:
                rep["is_public"] = is_public
                return rep
        return None

    monkeypatch.setattr(auth_mod, "upsert_user", multi_upsert)
    monkeypatch.setattr(main_mod, "toggle_report_share", fake_toggle_share)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_mod.app), base_url="http://testserver"
    ) as client:
        tok_a = (await client.post("/api/auth/dev-token?username=tenant_a")).json()["access_token"]
        tok_b = (await client.post("/api/auth/dev-token?username=tenant_b")).json()["access_token"]

        monkeypatch.setenv("AUTH_MODE", "jwt")
        get_settings.cache_clear()

        # Pydantic input cap enforcement
        too_short = await client.post(
            "/api/runs",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"goal": "abc"},
        )
        assert too_short.status_code == 422

        too_long = await client.post(
            "/api/runs",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"goal": "x" * 1001},
        )
        assert too_long.status_code == 422

        too_many_constraints = await client.post(
            "/api/runs",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"goal": "Valid five+", "constraints": [f"c{i}" for i in range(9)]},
        )
        assert too_many_constraints.status_code == 422

        constraint_too_long = await client.post(
            "/api/runs",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"goal": "Valid five+", "constraints": ["y" * 121]},
        )
        assert constraint_too_long.status_code == 422

        # Tenant A creates valid 5-char run + report
        created = await client.post(
            "/api/runs",
            headers={"Authorization": f"Bearer {tok_a}"},
            json={"goal": "Redis"},
        )
        assert created.status_code == 201
        run_a_id = created.json()["run_id"]
        owner_a_uid = api_env.runs[run_a_id]["user_id"]
        rep_a = await api_env.save_report(run_a_id, owner_a_uid, "# Spec", "", [], {})

        # Tenant B is strictly blocked (404) from reading, streaming, steering, approving, or sharing Tenant A's run/report
        hdr_b = {"Authorization": f"Bearer {tok_b}"}
        assert (await client.get(f"/api/runs/{run_a_id}", headers=hdr_b)).status_code == 404
        assert (await client.get(f"/api/runs/{run_a_id}/stream", headers=hdr_b)).status_code == 404
        assert (
            await client.post(
                f"/api/runs/{run_a_id}/steer",
                headers=hdr_b,
                json={"decisions": "hijack"},
            )
        ).status_code == 404
        assert (
            await client.post(
                f"/api/runs/{run_a_id}/approve",
                headers={**hdr_b, "X-Idempotency-Key": "idem-b-hijack"},
                json={"action": "approve", "dry_run": True},
            )
        ).status_code == 404
        assert (
            await client.patch(
                f"/api/reports/{rep_a['id']}/share",
                headers=hdr_b,
                json={"is_public": True},
            )
        ).status_code == 404

        # Tenant A CAN share its own report
        assert (
            await client.patch(
                f"/api/reports/{rep_a['id']}/share",
                headers={"Authorization": f"Bearer {tok_a}"},
                json={"is_public": True},
            )
        ).status_code == 200


@pytest.mark.asyncio
async def test_db_retry_recovers_stale_ssl_and_500_preserves_cors_headers(
    api_env: ApiFakeDb, monkeypatch
):
    import psycopg
    from contextlib import asynccontextmanager

    # 1. Verify _run_with_fresh_conn retries once on closed SSL connection
    attempts = 0

    class FakePool:
        @asynccontextmanager
        async def connection(self):
            yield object()

    monkeypatch.setattr(db_mod, "_pool", FakePool())

    async def flaky_op(_conn):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise psycopg.OperationalError("consuming input failed: SSL connection has been closed unexpectedly")
        return "recovered-ok"

    assert await db_mod._run_with_fresh_conn(flaky_op) == "recovered-ok"
    assert attempts == 2

    # 2. Verify unhandled exceptions inside FastAPI still carry CORSMiddleware headers
    async def broken_upsert(_gh_id: str, _username: str, _email: str | None = None):
        raise psycopg.OperationalError("simulated persistent DB failure")

    monkeypatch.setattr(auth_mod, "upsert_user", broken_upsert)
    monkeypatch.setenv("AUTH_MODE", "dev")
    from app.config import get_settings

    get_settings.cache_clear()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main_mod.app, raise_app_exceptions=False),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(
            "/api/auth/me",
            headers={"Origin": "http://localhost:3000"},
        )
    assert resp.status_code == 500
    assert resp.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "Internal server error" in resp.json()["detail"]
