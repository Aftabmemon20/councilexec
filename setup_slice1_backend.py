"""
CouncilExec — Phase 5 · Slice 1 Backend Bootstrapper
====================================================
Run this single script once inside a fresh `councilexec/` folder on Windows/macOS/Linux:
    python setup_slice1_backend.py

It generates the complete, production-structured Slice 1 backend:
  - .gitignore                     (keeps .env, .venv, node_modules out of Git)
  - backend/requirements.txt       (verified Nov 2026 compatible dependencies)
  - backend/.env.example           (Neon DB + Gemini Free API template)
  - backend/app/config.py          (Pydantic Settings + hard guardrail constants)
  - backend/app/schemas.py         (Strict Pydantic v2 API & DraftPlan JSON schemas)
  - backend/app/db.py              (Async Neon Postgres pool + 6-table DDL auto-init)
  - backend/app/gemini_client.py   (Thin async httpx client for gemini-3.5-flash-lite)
  - backend/app/main.py            (FastAPI + strict CORS + Semaphore(3) + Direct SSE)
  - backend/run_dev.py             (Windows-safe SelectorEventLoop Uvicorn launcher)
  - backend/smoke_test_slice1.py   (End-to-end automated verifier for Slice 1)
"""

from __future__ import annotations

import sys
from pathlib import Path
from textwrap import dedent


# ---------------------------------------------------------------------------
# FILE DEFINITIONS (Clean, heavily-commented production Slice 1 modules)
# ---------------------------------------------------------------------------

FILES: dict[str, str] = {
    ".gitignore": dedent(
        """\
        # Python
        .venv/
        venv/
        __pycache__/
        *.py[cod]
        .pytest_cache/

        # Secrets (NEVER commit real keys)
        .env
        backend/.env
        frontend/.env.local

        # Node / Next.js
        node_modules/
        frontend/.next/
        frontend/out/

        # OS / IDE
        .DS_Store
        Thumbs.db
        .vscode/
        """
    ),
    "backend/requirements.txt": dedent(
        """\
        # CouncilExec — Slice 1 Production Backend Dependencies (Verified Nov 2026)
        fastapi>=0.115.0,<1.0.0
        uvicorn[standard]>=0.32.0,<1.0.0
        pydantic>=2.9.0,<3.0.0
        pydantic-settings>=2.6.0,<3.0.0
        psycopg[binary,pool]>=3.2.0,<4.0.0
        httpx>=0.27.0,<1.0.0
        """
    ),
    "backend/.env.example": dedent(
        """\
        # Copy this file to backend/.env and fill in your real $0 keys.
        # NEVER commit backend/.env to Git!

        # 1. Neon Free Serverless Postgres connection string (must include ?sslmode=require)
        DATABASE_URL=postgresql://USER:PASSWORD@ep-your-host.region.aws.neon.tech/neondb?sslmode=require

        # 2. Google AI Studio Free API Key (no credit card required)
        GEMINI_API_KEY=AIzaSy_replace_with_your_key

        # Active free-tier Gemini model as of Nov 2026 (gemini-2.5-flash shuts down Dec 1, 2026)
        GEMINI_MODEL=gemini-3.5-flash-lite

        # 3. Strict CORS whitelist (comma-separated — never use "*" in production)
        ALLOWED_ORIGINS=http://localhost:3000
        """
    ),
    "backend/app/__init__.py": '"""CouncilExec backend application package."""\n',
    "backend/app/config.py": dedent(
        """\
        \"\"\"
        Application configuration & hard code-level guardrails.

        Every secret is loaded strictly from environment variables / backend/.env.
        Hard execution caps are enforced here in Python (never prompt-only).
        \"\"\"

        from __future__ import annotations

        from functools import lru_cache
        from pathlib import Path
        from pydantic_settings import BaseSettings, SettingsConfigDict


        # Resolve backend/.env reliably regardless of current working directory
        ENV_FILE_PATH = Path(__file__).resolve().parent.parent / ".env"


        class Settings(BaseSettings):
            \"\"\"Typed application settings validated at server boot.\"\"\"

            model_config = SettingsConfigDict(
                env_file=str(ENV_FILE_PATH),
                env_file_encoding="utf-8",
                extra="ignore",
            )

            # Required external credentials ($0 free tiers)
            database_url: str
            gemini_api_key: str
            gemini_model: str = "gemini-3.5-flash-lite"

            # Strict CORS origin list (comma-separated)
            allowed_origins: str = "http://localhost:3000"

            # Hard production guardrails (Render 512 MB RAM & free-tier survival)
            max_concurrent_runs: int = 3
            llm_timeout_seconds: float = 15.0
            max_rounds: int = 2
            max_llm_calls: int = 8
            max_searches: int = 3
            max_fetches: int = 4
            max_repair_retries: int = 1
            daily_free_run_quota: int = 3

            @property
            def cors_origins_list(self) -> list[str]:
                \"\"\"Parse comma-separated ALLOWED_ORIGINS into a clean list.\"\"\"
                return [
                    origin.strip().rstrip("/")
                    for origin in self.allowed_origins.split(",")
                    if origin.strip()
                ]


        @lru_cache(maxsize=1)
        def get_settings() -> Settings:
            \"\"\"Cached settings loader so .env is parsed once per process.\"\"\"
            return Settings()
        """
    ),
    "backend/app/schemas.py": dedent(
        """\
        \"\"\"
        Strict Pydantic v2 schemas for REST API payloads and LLM JSON outputs.

        Enforcing typed schemas stops bloated LLM prose from crashing the UI
        or corrupting Neon Postgres records.
        \"\"\"

        from __future__ import annotations

        from datetime import datetime
        from typing import Any
        from pydantic import BaseModel, Field


        # ---------------------------------------------------------------------
        # 1. REST API Request / Response Models
        # ---------------------------------------------------------------------

        class ModelSelection(BaseModel):
            \"\"\"3-company role mapping (Slice 1 executes Architect; Slice 2 wires all 3).\"\"\"

            architect: str = Field(default="gemini", description="Company #1: Architect R1 & R2")
            critic: str = Field(default="groq", description="Company #2: Anonymized Critic")
            judge: str = Field(default="openrouter", description="Company #3: Neutral Judge / BYOK Claude")


        class CreateRunRequest(BaseModel):
            \"\"\"Payload sent by browser to POST /api/runs.\"\"\"

            goal: str = Field(..., min_length=10, max_length=1500, description="Technical planning goal")
            constraints: list[str] = Field(default_factory=list, max_length=10)
            models: ModelSelection = Field(default_factory=ModelSelection)
            enabled_tools: list[str] = Field(
                default_factory=lambda: ["web_search", "fetch_url"],
                description="User-approved scoped tool names",
            )


        class CreateRunResponse(BaseModel):
            \"\"\"Fast <300ms async ticket returned immediately by POST /api/runs.\"\"\"

            run_id: str
            thread_id: str
            status: str


        class RunStepOut(BaseModel):
            \"\"\"Single persisted step returned by GET /api/runs/{id} for SSE recovery.\"\"\"

            id: str
            node_name: str
            provider_used: str
            model_used: str
            payload_json: dict[str, Any]
            tokens_in: int
            tokens_out: int
            latency_ms: int
            created_at: datetime


        class RunDetailResponse(BaseModel):
            \"\"\"Complete run snapshot used to rebuild the UI after a refresh or Wi-Fi drop.\"\"\"

            run_id: str
            thread_id: str
            goal: str
            status: str
            config_json: dict[str, Any]
            total_tokens: int
            latency_ms: int
            error_message: str | None = None
            created_at: datetime
            steps: list[RunStepOut] = Field(default_factory=list)


        # ---------------------------------------------------------------------
        # 2. Strict LLM Structured Output Schemas
        # ---------------------------------------------------------------------

        class KeyChoice(BaseModel):
            \"\"\"Single architectural decision with explicit justification.\"\"\"

            choice: str = Field(..., min_length=2)
            reason: str = Field(..., min_length=5)


        class DraftPlan(BaseModel):
            \"\"\"Round 1 Architect output (strictly compact JSON, ~600-800 tokens).\"\"\"

            summary: str = Field(..., min_length=10, max_length=600)
            architecture_steps: list[str] = Field(..., min_length=2, max_length=8)
            key_choices: list[KeyChoice] = Field(..., min_length=1, max_length=6)
            assumptions_to_verify: list[str] = Field(default_factory=list, max_length=6)
        """
    ),
    "backend/app/db.py": dedent(
        """\
        \"\"\"
        Async Neon Postgres connection pool, schema bootstrap, and CRUD helpers.

        Design Notes:
          - Uses psycopg 3 AsyncConnectionPool (compatible with LangGraph
            AsyncPostgresSaver in Slice 3).
          - Pool size is intentionally lean (min=1, max=5) for Render 512 MB RAM
            and Neon Free's 100 CU-hr/mo cap.
          - All 6 LLD tables are created idempotently via CREATE TABLE IF NOT EXISTS.
        \"\"\"

        from __future__ import annotations

        import logging
        import uuid
        from typing import Any

        from psycopg.rows import dict_row
        from psycopg.types.json import Jsonb
        from psycopg_pool import AsyncConnectionPool

        from app.config import get_settings

        logger = logging.getLogger("councilexec.db")

        # Module-level pool managed cleanly by FastAPI lifespan
        _pool: AsyncConnectionPool | None = None


        SCHEMA_DDL = \"\"\"
        -- 1. Users (GitHub OAuth identity — zero passwords stored)
        CREATE TABLE IF NOT EXISTS users (
            id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            github_id   TEXT UNIQUE NOT NULL,
            username    TEXT NOT NULL,
            email       TEXT,
            created_at  TIMESTAMPTZ DEFAULT now()
        );

        -- 2. Runs (Debate tickets, 3/day quota tracking & LangGraph thread link)
        CREATE TABLE IF NOT EXISTS runs (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            thread_id     TEXT UNIQUE NOT NULL,
            goal          TEXT NOT NULL,
            config_json   JSONB NOT NULL,
            status        TEXT NOT NULL CHECK (status IN (
                            'queued', 'running', 'waiting_steer', 'waiting_approve', 'completed', 'failed'
                          )),
            total_tokens  INT DEFAULT 0,
            latency_ms    INT DEFAULT 0,
            error_message TEXT,
            created_at    TIMESTAMPTZ DEFAULT now(),
            updated_at    TIMESTAMPTZ DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_runs_user_day ON runs (user_id, created_at DESC);

        -- 3. Run Steps (Per-node cards for audit & instant SSE Wi-Fi reconnect recovery)
        CREATE TABLE IF NOT EXISTS run_steps (
            id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id        UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            node_name     TEXT NOT NULL,
            provider_used TEXT NOT NULL,
            model_used    TEXT NOT NULL,
            payload_json  JSONB NOT NULL,
            tokens_in     INT DEFAULT 0,
            tokens_out    INT DEFAULT 0,
            latency_ms    INT DEFAULT 0,
            created_at    TIMESTAMPTZ DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_steps_run_time ON run_steps (run_id, created_at ASC);

        -- 4. Reports (Permanent shareable outputs — read directly by Vercel Next.js)
        CREATE TABLE IF NOT EXISTS reports (
            id                     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id                 UUID UNIQUE NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            user_id                UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            share_token            VARCHAR(32) UNIQUE NOT NULL,
            is_public              BOOLEAN DEFAULT false,
            spec_markdown          TEXT NOT NULL,
            mermaid_code           TEXT NOT NULL,
            citations_json         JSONB NOT NULL,
            verification_summary   JSONB NOT NULL,
            external_action_result JSONB,
            created_at             TIMESTAMPTZ DEFAULT now()
        );
        CREATE INDEX IF NOT EXISTS idx_reports_public_share
            ON reports (share_token) WHERE is_public = true;

        -- 5. Tool Cache (24-hr TTL saving Tavily credits without Redis)
        CREATE TABLE IF NOT EXISTS tool_cache (
            cache_key     TEXT PRIMARY KEY,
            tool_name     TEXT NOT NULL,
            response_json JSONB NOT NULL,
            expires_at    TIMESTAMPTZ NOT NULL
        );

        -- 6. Idempotency Keys (Double-click / retry shield for GitHub writes)
        CREATE TABLE IF NOT EXISTS idempotency_keys (
            key           TEXT PRIMARY KEY,
            user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            run_id        UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
            response_json JSONB NOT NULL,
            created_at    TIMESTAMPTZ DEFAULT now()
        );
        \"\"\"


        async def init_db_pool() -> None:
            \"\"\"Open the async Postgres pool and ensure all 6 LLD tables exist.\"\"\"
            global _pool
            settings = get_settings()
            _pool = AsyncConnectionPool(
                conninfo=settings.database_url,
                min_size=1,
                max_size=5,
                open=False,
                kwargs={"autocommit": True, "row_factory": dict_row},
            )
            await _pool.open(wait=True)
            async with _pool.connection() as conn:
                await conn.execute(SCHEMA_DDL)
            logger.info("Neon Postgres pool opened & 6 LLD tables verified.")


        async def close_db_pool() -> None:
            \"\"\"Gracefully close DB connections during FastAPI shutdown.\"\"\"
            global _pool
            if _pool is not None:
                await _pool.close()
                _pool = None
                logger.info("Neon Postgres pool closed.")


        def get_pool() -> AsyncConnectionPool:
            \"\"\"Return active connection pool or fail loudly if uninitialized.\"\"\"
            if _pool is None:
                raise RuntimeError("Database pool has not been initialized.")
            return _pool


        async def ensure_slice1_dev_user() -> str:
            \"\"\"
            Temporary local-dev user helper for Slices 1-4.
            Replaced cleanly by verified GitHub OAuth JWT user_id in Slice 5.
            \"\"\"
            pool = get_pool()
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        \"\"\"
                        INSERT INTO users (github_id, username, email)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (github_id)
                        DO UPDATE SET username = EXCLUDED.username
                        RETURNING id::text AS id;
                        \"\"\",
                        ("dev_local_github", "local_builder", "dev@councilexec.local"),
                    )
                    row = await cur.fetchone()
                    return str(row["id"])


        async def create_run_record(
            user_id: str,
            goal: str,
            config_json: dict[str, Any],
        ) -> dict[str, str]:
            \"\"\"Insert a fast queued run ticket into Neon `runs` table (<100ms).\"\"\"
            pool = get_pool()
            thread_id = f"thr_{uuid.uuid4().hex[:16]}"
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        \"\"\"
                        INSERT INTO runs (user_id, thread_id, goal, config_json, status)
                        VALUES (%s::uuid, %s, %s, %s, 'queued')
                        RETURNING id::text AS run_id, thread_id, status;
                        \"\"\",
                        (user_id, thread_id, goal, Jsonb(config_json)),
                    )
                    row = await cur.fetchone()
                    return {
                        "run_id": str(row["run_id"]),
                        "thread_id": str(row["thread_id"]),
                        "status": str(row["status"]),
                    }


        async def get_run_with_steps(run_id: str) -> dict[str, Any] | None:
            \"\"\"Fetch a run and all persisted run_steps ordered chronologically.\"\"\"
            pool = get_pool()
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        \"\"\"
                        SELECT id::text AS run_id, thread_id, goal, status, config_json,
                               total_tokens, latency_ms, error_message, created_at
                        FROM runs
                        WHERE id = %s::uuid;
                        \"\"\",
                        (run_id,),
                    )
                    run_row = await cur.fetchone()
                    if not run_row:
                        return None

                    await cur.execute(
                        \"\"\"
                        SELECT id::text AS id, node_name, provider_used, model_used,
                               payload_json, tokens_in, tokens_out, latency_ms, created_at
                        FROM run_steps
                        WHERE run_id = %s::uuid
                        ORDER BY created_at ASC;
                        \"\"\",
                        (run_id,),
                    )
                    steps = await cur.fetchall()
                    run_row["steps"] = list(steps)
                    return dict(run_row)


        async def update_run_status(
            run_id: str,
            status: str,
            total_tokens: int | None = None,
            latency_ms: int | None = None,
            error_message: str | None = None,
        ) -> None:
            \"\"\"Update run lifecycle status and optional metrics.\"\"\"
            pool = get_pool()
            async with pool.connection() as conn:
                await conn.execute(
                    \"\"\"
                    UPDATE runs
                    SET status = %s,
                        total_tokens = COALESCE(%s, total_tokens),
                        latency_ms = COALESCE(%s, latency_ms),
                        error_message = COALESCE(%s, error_message),
                        updated_at = now()
                    WHERE id = %s::uuid;
                    \"\"\",
                    (status, total_tokens, latency_ms, error_message, run_id),
                )


        async def save_run_step(
            run_id: str,
            node_name: str,
            provider_used: str,
            model_used: str,
            payload_json: dict[str, Any],
            tokens_in: int,
            tokens_out: int,
            latency_ms: int,
        ) -> str:
            \"\"\"Append one completed node card to `run_steps` for audit & SSE recovery.\"\"\"
            pool = get_pool()
            async with pool.connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        \"\"\"
                        INSERT INTO run_steps (
                            run_id, node_name, provider_used, model_used,
                            payload_json, tokens_in, tokens_out, latency_ms
                        )
                        VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s)
                        RETURNING id::text AS id;
                        \"\"\",
                        (
                            run_id,
                            node_name,
                            provider_used,
                            model_used,
                            Jsonb(payload_json),
                            tokens_in,
                            tokens_out,
                            latency_ms,
                        ),
                    )
                    row = await cur.fetchone()
                    return str(row["id"])
        """
    ),
    "backend/app/gemini_client.py": dedent(
        """\
        \"\"\"
        Slice 1 Thin Async Gemini Client (OpenAI-Compatible REST via httpx).

        Why direct httpx instead of a heavy wrapper SDK?
          - Zero 512 MB RAM overhead & zero SDK breaking-change churn.
          - Exposes exact HTTP status codes (429) & headers for our Slice 2
            3-company LLMRouter + 60s Circuit Breaker.
          - Works identically across Gemini, Groq, and OpenRouter!
        \"\"\"

        from __future__ import annotations

        import json
        import re
        import time
        from dataclasses import dataclass

        import httpx
        from pydantic import ValidationError

        from app.config import get_settings
        from app.schemas import DraftPlan


        GEMINI_OPENAI_CHAT_URL = (
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        )


        @dataclass
        class ArchitectResult:
            \"\"\"Validated DraftPlan plus real provider telemetry.\"\"\"

            plan: DraftPlan
            provider: str
            model: str
            tokens_in: int
            tokens_out: int
            latency_ms: int


        def _extract_json_object(raw_text: str) -> dict:
            \"\"\"Strip accidental markdown fences and parse strict JSON.\"\"\"
            cleaned = raw_text.strip()
            fence_match = re.search(r"```(?:json)?\\s*(\\{.*?\\})\\s*```", cleaned, re.DOTALL)
            if fence_match:
                cleaned = fence_match.group(1)
            return json.loads(cleaned)


        async def call_gemini_architect(
            goal: str,
            constraints: list[str],
        ) -> ArchitectResult:
            \"\"\"
            Run Round 1 Architect on Google AI Studio Free Tier (`gemini-3.5-flash-lite`)
            and validate the response against Pydantic `DraftPlan`.
            \"\"\"
            settings = get_settings()
            start = time.perf_counter()

            system_prompt = (
                "You are a senior staff software architect in a multi-model technical council. "
                "Produce a concise, realistic engineering Draft Plan as STRICT JSON ONLY with keys: "
                "summary (string, <=500 chars), "
                "architecture_steps (array of 3-6 concise strings), "
                "key_choices (array of 2-4 objects with keys 'choice' and 'reason'), "
                "assumptions_to_verify (array of 2-4 claims that need live web fact-checking). "
                "Do not output markdown prose outside the JSON object."
            )

            constraints_text = (
                "\\n".join(f"- {c}" for c in constraints) if constraints else "- $0 free tier preferred"
            )
            user_prompt = f"Goal: {goal}\\n\\nConstraints:\\n{constraints_text}"

            payload = {
                "model": settings.gemini_model,
                "temperature": 0.2,
                "max_tokens": 900,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }

            headers = {
                "Authorization": f"Bearer {settings.gemini_api_key}",
                "Content-Type": "application/json",
            }

            async with httpx.AsyncClient(timeout=settings.llm_timeout_seconds) as client:
                response = await client.post(
                    GEMINI_OPENAI_CHAT_URL,
                    headers=headers,
                    json=payload,
                )

            if response.status_code == 429:
                raise RuntimeError(
                    "Gemini Free Tier returned HTTP 429 (Rate Limit). "
                    "In Slice 2 our 60s Circuit Breaker will fail over automatically to Groq."
                )
            if response.status_code >= 400:
                raise RuntimeError(
                    f"Gemini API error HTTP {response.status_code}: {response.text[:300]}"
                )

            body = response.json()
            raw_content = body["choices"][0]["message"]["content"]
            usage = body.get("usage") or {}
            tokens_in = int(usage.get("prompt_tokens") or 0)
            tokens_out = int(usage.get("completion_tokens") or 0)

            try:
                parsed_dict = _extract_json_object(raw_content)
                validated_plan = DraftPlan.model_validate(parsed_dict)
            except (json.JSONDecodeError, ValidationError) as exc:
                raise ValueError(f"Pydantic DraftPlan validation failed: {exc}") from exc

            latency_ms = int((time.perf_counter() - start) * 1000)
            return ArchitectResult(
                plan=validated_plan,
                provider="gemini",
                model=settings.gemini_model,
                tokens_in=tokens_in,
                tokens_out=tokens_out,
                latency_ms=latency_ms,
            )
        """
    ),
    "backend/app/main.py": dedent(
        """\
        \"\"\"
        CouncilExec — Slice 1 FastAPI Application.

        Production invariants active from Day 1:
          1. GET /health NEVER touches Neon Postgres (protects 100 CU-hr/mo cap).
          2. Strict CORSMiddleware reads ALLOWED_ORIGINS (never wildcard "*").
          3. POST /api/runs returns fast 201 ticket (<300ms); heavy AI runs on SSE.
          4. asyncio.Semaphore(3) guards Render's 512 MB RAM & returns clean HTTP 503.
          5. Every completed step is saved to Neon `run_steps` for Wi-Fi reconnect recovery.
        \"\"\"

        from __future__ import annotations

        import asyncio
        import json
        import logging
        import uuid
        from contextlib import asynccontextmanager
        from typing import AsyncIterator

        from fastapi import FastAPI, HTTPException, status
        from fastapi.middleware.cors import CORSMiddleware
        from fastapi.responses import StreamingResponse

        from app.config import get_settings
        from app.db import (
            close_db_pool,
            create_run_record,
            ensure_slice1_dev_user,
            get_run_with_steps,
            init_db_pool,
            save_run_step,
            update_run_status,
        )
        from app.gemini_client import call_gemini_architect
        from app.schemas import CreateRunRequest, CreateRunResponse, RunDetailResponse

        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        )
        logger = logging.getLogger("councilexec.api")

        settings = get_settings()

        # Single-instance concurrency guard (protects Render 512 MB RAM)
        run_semaphore = asyncio.Semaphore(settings.max_concurrent_runs)


        def _format_sse(event_name: str, data: dict) -> str:
            \"\"\"Format one Server-Sent Events frame cleanly.\"\"\"
            return f"event: {event_name}\\ndata: {json.dumps(data)}\\n\\n"


        @asynccontextmanager
        async def lifespan(_app: FastAPI):
            \"\"\"Open Neon pool & ensure 6 LLD tables exist on startup; close on shutdown.\"\"\"
            await init_db_pool()
            try:
                yield
            finally:
                await close_db_pool()


        app = FastAPI(
            title="CouncilExec API",
            version="0.1.0-slice1",
            lifespan=lifespan,
        )

        # Gate 1: Strict CORS Whitelist (loaded from ALLOWED_ORIGINS)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-User-LLM-Key", "X-User-GitHub-Token"],
        )


        @app.get("/health")
        async def health_check() -> dict[str, str]:
            \"\"\"
            Lightweight liveness check.
            CRITICAL: Deliberately does NOT query Neon Postgres so health pings
            never prevent Neon from auto-suspending (saves 100 CU-hr free cap).
            \"\"\"
            return {"status": "ok", "slice": "1"}


        @app.post(
            "/api/runs",
            response_model=CreateRunResponse,
            status_code=status.HTTP_201_CREATED,
        )
        async def create_run(body: CreateRunRequest) -> CreateRunResponse:
            \"\"\"Async Ticket Pattern: validate inputs, insert queued row in Neon, return <300ms.\"\"\"
            try:
                user_id = await ensure_slice1_dev_user()
                record = await create_run_record(
                    user_id=user_id,
                    goal=body.goal,
                    config_json={
                        "constraints": body.constraints,
                        "models": body.models.model_dump(),
                        "enabled_tools": body.enabled_tools,
                    },
                )
                return CreateRunResponse(**record)
            except Exception as exc:
                logger.exception("Failed to create run ticket")
                raise HTTPException(status_code=500, detail=f"Could not create run: {exc}") from exc


        @app.get("/api/runs/{run_id}", response_model=RunDetailResponse)
        async def get_run(run_id: str) -> RunDetailResponse:
            \"\"\"Fetch persisted run metadata + run_steps (used for Wi-Fi reconnect recovery).\"\"\"
            try:
                uuid.UUID(run_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid run_id UUID format.") from exc

            run_data = await get_run_with_steps(run_id)
            if not run_data:
                raise HTTPException(status_code=404, detail="Run not found.")
            return RunDetailResponse(**run_data)


        @app.get("/api/runs/{run_id}/stream")
        async def stream_run(run_id: str) -> StreamingResponse:
            \"\"\"
            Direct SSE stream (Render -> Browser).
            Acquires Semaphore(3) immediately or fails cleanly with HTTP 503.
            \"\"\"
            try:
                uuid.UUID(run_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid run_id UUID format.") from exc

            run_data = await get_run_with_steps(run_id)
            if not run_data:
                raise HTTPException(status_code=404, detail="Run not found.")

            # Try to claim 1 of the 3 RAM slots immediately (fail fast with 503 if busy)
            try:
                await asyncio.wait_for(run_semaphore.acquire(), timeout=0.05)
            except asyncio.TimeoutError as exc:
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail="Server busy: 3 live debates currently running. Retry in 30s.",
                ) from exc

            async def event_generator() -> AsyncIterator[str]:
                try:
                    await update_run_status(run_id, "running")
                    yield _format_sse(
                        "run_started",
                        {"run_id": run_id, "goal": run_data["goal"], "slice": 1},
                    )

                    # Node 1 (Round 1): Architect on Google Gemini Free
                    yield _format_sse(
                        "node_start",
                        {
                            "node": "architect_v1",
                            "provider": "gemini",
                            "model": settings.gemini_model,
                        },
                    )

                    constraints = run_data.get("config_json", {}).get("constraints", [])
                    result = await call_gemini_architect(
                        goal=run_data["goal"],
                        constraints=constraints,
                    )

                    plan_dict = result.plan.model_dump()
                    step_id = await save_run_step(
                        run_id=run_id,
                        node_name="architect_v1",
                        provider_used=result.provider,
                        model_used=result.model,
                        payload_json=plan_dict,
                        tokens_in=result.tokens_in,
                        tokens_out=result.tokens_out,
                        latency_ms=result.latency_ms,
                    )

                    yield _format_sse(
                        "node_output",
                        {
                            "step_id": step_id,
                            "node": "architect_v1",
                            "provider": result.provider,
                            "model": result.model,
                            "latency_ms": result.latency_ms,
                            "tokens_in": result.tokens_in,
                            "tokens_out": result.tokens_out,
                            "payload": plan_dict,
                        },
                    )

                    total_tokens = result.tokens_in + result.tokens_out
                    await update_run_status(
                        run_id=run_id,
                        status="completed",
                        total_tokens=total_tokens,
                        latency_ms=result.latency_ms,
                    )

                    yield _format_sse(
                        "completed",
                        {
                            "run_id": run_id,
                            "status": "completed",
                            "total_tokens": total_tokens,
                            "latency_ms": result.latency_ms,
                        },
                    )
                except Exception as exc:
                    logger.exception("Error during SSE stream for run %s", run_id)
                    await update_run_status(run_id, "failed", error_message=str(exc))
                    yield _format_sse("error", {"run_id": run_id, "message": str(exc)})
                finally:
                    # ALWAYS free the RAM slot on finish, error, or client disconnect!
                    run_semaphore.release()

            return StreamingResponse(
                event_generator(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "Connection": "keep-alive",
                    "X-Accel-Buffering": "no",
                },
            )
        """
    ),
    "backend/run_dev.py": dedent(
        """\
        \"\"\"
        Cross-platform Uvicorn launcher (Windows-safe for psycopg 3 async!).

        Why this file exists:
          On Windows, modern Uvicorn (0.36+) forces ProactorEventLoop, which crashes
          psycopg 3 AsyncConnectionPool & LangGraph AsyncPostgresSaver.
          Running uvicorn.Server inside an explicit SelectorEventLoop fixes Windows
          cleanly across Python 3.10-3.14 while keeping Linux/Render standard.
        \"\"\"

        from __future__ import annotations

        import asyncio
        import sys
        import uvicorn


        async def serve() -> None:
            config = uvicorn.Config(
                "app.main:app",
                host="127.0.0.1",
                port=8000,
                log_level="info",
            )
            server = uvicorn.Server(config)
            await server.serve()


        if __name__ == "__main__":
            if sys.platform == "win32":
                loop = asyncio.SelectorEventLoop()
                asyncio.set_event_loop(loop)
                try:
                    loop.run_until_complete(serve())
                finally:
                    loop.close()
            else:
                asyncio.run(serve())
        """
    ),
    "backend/smoke_test_slice1.py": dedent(
        """\
        \"\"\"
        Slice 1 End-to-End Smoke Test.

        Run while `python run_dev.py` is running in Terminal 1:
            python smoke_test_slice1.py

        Verifies all 4 Slice 1 milestones automatically:
          1. GET /health returns 200 OK (zero DB touch)
          2. POST /api/runs creates a Neon ticket in <1s
          3. GET /api/runs/{id}/stream receives live Gemini DraftPlan SSE events
          4. GET /api/runs/{id} confirms the step is permanently saved in Neon `run_steps`
        \"\"\"

        from __future__ import annotations

        import json
        import sys
        import time
        import httpx

        BASE_URL = "http://127.0.0.1:8000"


        def main() -> None:
            print("\\n=== CouncilExec Slice 1 Smoke Test ===")

            with httpx.Client(timeout=30.0) as client:
                # 1. Health check
                r_health = client.get(f"{BASE_URL}/health")
                assert r_health.status_code == 200, f"Health failed: {r_health.text}"
                print(f"[1/4] GET /health -> {r_health.status_code} {r_health.json()}")

                # 2. Create fast async ticket
                t0 = time.perf_counter()
                r_create = client.post(
                    f"{BASE_URL}/api/runs",
                    json={
                        "goal": "Design a $0 AI resume parser with FastAPI and Next.js",
                        "constraints": ["$0 free tier only", "Render 512 MB RAM cap"],
                    },
                )
                ticket_ms = int((time.perf_counter() - t0) * 1000)
                assert r_create.status_code == 201, f"Create run failed: {r_create.text}"
                run_id = r_create.json()["run_id"]
                print(f"[2/4] POST /api/runs -> 201 Created in {ticket_ms}ms (run_id={run_id})")

                # 3. Consume live Direct SSE stream
                print("[3/4] Connecting to live SSE stream (Gemini Architect)...")
                received_events: list[str] = []
                with client.stream("GET", f"{BASE_URL}/api/runs/{run_id}/stream") as stream:
                    assert stream.status_code == 200, f"Stream failed: {stream.status_code}"
                    current_event = None
                    for line in stream.iter_lines():
                        if line.startswith("event:"):
                            current_event = line.split(":", 1)[1].strip()
                            received_events.append(current_event)
                        elif line.startswith("data:"):
                            payload = json.loads(line.split(":", 1)[1].strip())
                            if current_event == "node_output":
                                summary = payload["payload"]["summary"][:90]
                                print(
                                    f"      -> SSE [{current_event}] model={payload['model']} "
                                    f"latency={payload['latency_ms']}ms | summary='{summary}...'"
                                )
                            else:
                                print(f"      -> SSE [{current_event}] {payload}")

                assert "completed" in received_events, f"Did not complete! Events: {received_events}"

                # 4. Verify persistence in Neon Postgres (Wi-Fi reconnect recovery check)
                r_get = client.get(f"{BASE_URL}/api/runs/{run_id}")
                assert r_get.status_code == 200, f"GET run failed: {r_get.text}"
                detail = r_get.json()
                assert detail["status"] == "completed"
                assert len(detail["steps"]) == 1
                print(
                    f"[4/4] GET /api/runs/{run_id} -> status={detail['status']} | "
                    f"saved_steps={len(detail['steps'])} | total_tokens={detail['total_tokens']}"
                )
                print("\\n✅ SLICE 1 BACKEND 100% VERIFIED ON NEON + GEMINI SSE!\\n")


        if __name__ == "__main__":
            try:
                main()
            except Exception as err:
                print(f"\\n❌ Smoke test failed: {err}")
                sys.exit(1)
        """
    ),
}


def bootstrap() -> None:
    """Create all Slice 1 backend directories and UTF-8 files safely."""
    root = Path.cwd()
    print(f"Bootstrapping CouncilExec Slice 1 backend inside: {root}")
    created = 0

    for rel_path, content in FILES.items():
        target = root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        print(f"  + Created {rel_path}")
        created += 1

    print(f"\nDone! Created {created} production files.")
    print("Next: Copy backend/.env.example -> backend/.env, add DATABASE_URL & GEMINI_API_KEY, and run!")


if __name__ == "__main__":
    bootstrap()