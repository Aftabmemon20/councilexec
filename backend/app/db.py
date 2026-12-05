"""
Neon Postgres AsyncConnectionPool, 6 LLD tables, and LangGraph AsyncPostgresSaver.

Production safeguards:
  - prepare_threshold=0 prevents Neon serverless / PgBouncer prepared-statement errors.
  - max_idle=240 recycles connections cleanly before Neon auto-suspend disconnects them.
  - Shares a single lean pool (min=1, max=5) across app CRUD and LangGraph checkpoints.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from app.config import get_settings

logger = logging.getLogger("councilexec.db")
T = TypeVar("T")

_pool: AsyncConnectionPool | None = None
_checkpointer: AsyncPostgresSaver | None = None

VALID_RUN_STATUSES = (
    "queued",
    "running",
    "paused_steer",
    "waiting_steer",
    "paused_approve",
    "waiting_approve",
    "completed",
    "degraded",
    "rejected_out_of_scope",
    "failed",
)

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS users (
        id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        github_id   TEXT UNIQUE NOT NULL,
        username    TEXT NOT NULL,
        email       TEXT,
        created_at  TIMESTAMPTZ DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS runs (
        id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        thread_id     TEXT UNIQUE NOT NULL,
        goal          TEXT NOT NULL,
        config_json   JSONB NOT NULL,
        status        TEXT NOT NULL CHECK (status IN (
                        'queued', 'running', 'paused_steer', 'waiting_steer',
                        'paused_approve', 'waiting_approve', 'completed',
                        'degraded', 'rejected_out_of_scope', 'failed'
                      )),
        total_tokens  INT DEFAULT 0,
        latency_ms    INT DEFAULT 0,
        error_message TEXT,
        created_at    TIMESTAMPTZ DEFAULT now(),
        updated_at    TIMESTAMPTZ DEFAULT now()
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_runs_user_day ON runs (user_id, created_at DESC)",
    """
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
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_steps_run_time ON run_steps (run_id, created_at ASC)",
    """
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
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_reports_public_share
        ON reports (share_token) WHERE is_public = true
    """,
    """
    CREATE TABLE IF NOT EXISTS tool_cache (
        cache_key     TEXT PRIMARY KEY,
        tool_name     TEXT NOT NULL,
        response_json JSONB NOT NULL,
        expires_at    TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS idempotency_keys (
        key           TEXT PRIMARY KEY,
        user_id       UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        run_id        UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        response_json JSONB NOT NULL,
        created_at    TIMESTAMPTZ DEFAULT now()
    )
    """,
)

SCHEMA_DDL = ";\n\n".join(stmt.strip() for stmt in SCHEMA_STATEMENTS) + ";"

STATUS_CHECK_MIGRATION_SQL = """
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_schema = 'public'
          AND table_name = 'runs'
          AND column_name = 'status'
          AND data_type = 'USER-DEFINED'
    ) THEN
        ALTER TABLE runs ALTER COLUMN status DROP DEFAULT;
        ALTER TABLE runs ALTER COLUMN status TYPE TEXT USING status::text;
        ALTER TABLE runs ALTER COLUMN status SET DEFAULT 'queued';
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'runs_status_check'
          AND conrelid = 'runs'::regclass
    ) THEN
        ALTER TABLE runs DROP CONSTRAINT runs_status_check;
    END IF;
    ALTER TABLE runs ADD CONSTRAINT runs_status_check CHECK (
        status IN (
            'queued', 'running', 'paused_steer', 'waiting_steer',
            'paused_approve', 'waiting_approve', 'completed',
            'degraded', 'rejected_out_of_scope', 'failed'
        )
    );
END $$;
"""


async def init_db_and_checkpointer() -> AsyncPostgresSaver:
    """Open Neon pool, ensure 6 LLD tables + LangGraph checkpoint tables exist."""
    global _pool, _checkpointer
    settings = get_settings()
    if not settings.database_url.strip():
        raise RuntimeError("DATABASE_URL is not configured in backend/.env.")

    _pool = AsyncConnectionPool(
        conninfo=settings.database_url,
        min_size=1,
        max_size=5,
        max_idle=90,
        max_lifetime=1800,
        check=AsyncConnectionPool.check_connection,
        open=False,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            "prepare_threshold": 0,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 3,
        },
    )
    await _pool.open(wait=True)

    async with _pool.connection() as conn:
        for stmt in SCHEMA_STATEMENTS:
            await conn.execute(stmt)
        await conn.execute(STATUS_CHECK_MIGRATION_SQL)

    _checkpointer = AsyncPostgresSaver(_pool)
    await _checkpointer.setup()
    logger.info("Neon Postgres pool, 6 LLD tables & LangGraph AsyncPostgresSaver ready.")
    return _checkpointer


async def close_db_pool() -> None:
    global _pool, _checkpointer
    _checkpointer = None
    if _pool is not None:
        await _pool.close()
        _pool = None
        logger.info("Neon Postgres pool closed.")


def get_pool() -> AsyncConnectionPool:
    if _pool is None:
        raise RuntimeError("Database pool not initialized.")
    return _pool


def get_checkpointer() -> AsyncPostgresSaver:
    if _checkpointer is None:
        raise RuntimeError("LangGraph checkpointer not initialized.")
    return _checkpointer


async def _run_with_fresh_conn(
    op: Callable[[psycopg.AsyncConnection[Any]], Awaitable[T]],
) -> T:
    """Execute a DB operation with a 1x retry if Neon closed an idle SSL connection."""
    pool = get_pool()
    for attempt in range(2):
        try:
            async with pool.connection() as conn:
                return await op(conn)
        except (psycopg.OperationalError, psycopg.InterfaceError) as exc:
            if attempt == 0:
                logger.warning(
                    "Transient Neon connection reset (%s); retrying with fresh connection.",
                    exc,
                )
                continue
            raise
    raise RuntimeError("Unreachable DB retry termination.")


# ---------------------------------------------------------------------
# User & Quota Helpers
# ---------------------------------------------------------------------

async def upsert_user(github_id: str, username: str, email: str | None = None) -> str:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> str:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO users (github_id, username, email)
                VALUES (%s, %s, %s)
                ON CONFLICT (github_id)
                DO UPDATE SET username = EXCLUDED.username
                RETURNING id::text AS id;
                """,
                (github_id, username, email),
            )
            row = await cur.fetchone()
            return str(row["id"])

    return await _run_with_fresh_conn(_op)


async def count_user_runs_today(user_id: str) -> int:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> int:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT COUNT(*)::int AS cnt
                FROM runs
                WHERE user_id = %s::uuid
                  AND created_at >= date_trunc('day', now() AT TIME ZONE 'UTC');
                """,
                (user_id,),
            )
            row = await cur.fetchone()
            return int(row["cnt"])

    return await _run_with_fresh_conn(_op)


# ---------------------------------------------------------------------
# Runs & Steps CRUD
# ---------------------------------------------------------------------

async def create_run_record(
    user_id: str,
    goal: str,
    config_json: dict[str, Any],
) -> dict[str, str]:
    thread_id = f"thr_{uuid.uuid4().hex[:16]}"

    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, str]:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO runs (user_id, thread_id, goal, config_json, status)
                VALUES (%s::uuid, %s, %s, %s, 'queued')
                RETURNING id::text AS run_id, thread_id, status;
                """,
                (user_id, thread_id, goal, Jsonb(config_json)),
            )
            row = await cur.fetchone()
            return {
                "run_id": str(row["run_id"]),
                "thread_id": str(row["thread_id"]),
                "status": str(row["status"]),
            }

    return await _run_with_fresh_conn(_op)


async def list_user_runs(user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> list[dict[str, Any]]:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT id::text AS run_id, thread_id, goal, status,
                       total_tokens, latency_ms, created_at
                FROM runs
                WHERE user_id = %s::uuid
                ORDER BY created_at DESC
                LIMIT %s;
                """,
                (user_id, max(1, min(limit, 50))),
            )
            return [dict(r) for r in await cur.fetchall()]

    return await _run_with_fresh_conn(_op)


async def get_run_with_steps(run_id: str, user_id: str | None = None) -> dict[str, Any] | None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, Any] | None:
        async with conn.cursor() as cur:
            if user_id:
                await cur.execute(
                    """
                    SELECT id::text AS run_id, user_id::text AS user_id, thread_id, goal,
                           status, config_json, total_tokens, latency_ms, error_message, created_at
                    FROM runs
                    WHERE id = %s::uuid AND user_id = %s::uuid;
                    """,
                    (run_id, user_id),
                )
            else:
                await cur.execute(
                    """
                    SELECT id::text AS run_id, user_id::text AS user_id, thread_id, goal,
                           status, config_json, total_tokens, latency_ms, error_message, created_at
                    FROM runs
                    WHERE id = %s::uuid;
                    """,
                    (run_id,),
                )
            run_row = await cur.fetchone()
            if not run_row:
                return None

            await cur.execute(
                """
                SELECT id::text AS id, node_name, provider_used, model_used,
                       payload_json, tokens_in, tokens_out, latency_ms, created_at
                FROM run_steps
                WHERE run_id = %s::uuid
                ORDER BY created_at ASC;
                """,
                (run_id,),
            )
            run_row["steps"] = list(await cur.fetchall())

            await cur.execute(
                """
                SELECT id::text AS id, run_id::text AS run_id, share_token, is_public,
                       spec_markdown, mermaid_code, citations_json, verification_summary,
                       external_action_result, created_at
                FROM reports
                WHERE run_id = %s::uuid;
                """,
                (run_id,),
            )
            rep = await cur.fetchone()
            run_row["report"] = dict(rep) if rep else None
            return dict(run_row)

    return await _run_with_fresh_conn(_op)


async def update_run_status(
    run_id: str,
    status: str,
    add_tokens: int = 0,
    add_latency_ms: int = 0,
    error_message: str | None = None,
) -> None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> None:
        await conn.execute(
            """
            UPDATE runs
            SET status = %s,
                total_tokens = total_tokens + %s,
                latency_ms = latency_ms + %s,
                error_message = COALESCE(%s, error_message),
                updated_at = now()
            WHERE id = %s::uuid;
            """,
            (status, add_tokens, add_latency_ms, error_message, run_id),
        )

    await _run_with_fresh_conn(_op)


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
    async def _op(conn: psycopg.AsyncConnection[Any]) -> str:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO run_steps (
                    run_id, node_name, provider_used, model_used,
                    payload_json, tokens_in, tokens_out, latency_ms
                )
                VALUES (%s::uuid, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id::text AS id;
                """,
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

    return await _run_with_fresh_conn(_op)


# ---------------------------------------------------------------------
# Reports, Tool Cache, Idempotency & 7-Day Checkpoint Purge
# ---------------------------------------------------------------------

async def save_report(
    run_id: str,
    user_id: str,
    spec_markdown: str,
    mermaid_code: str,
    citations: list[str],
    verification_summary: dict[str, Any],
    external_action_result: dict[str, Any] | None = None,
) -> dict[str, Any]:
    share_token = secrets.token_urlsafe(12)[:16]

    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, Any]:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO reports (
                    run_id, user_id, share_token, is_public, spec_markdown,
                    mermaid_code, citations_json, verification_summary, external_action_result
                )
                VALUES (%s::uuid, %s::uuid, %s, false, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id) DO UPDATE SET
                    spec_markdown = EXCLUDED.spec_markdown,
                    mermaid_code = EXCLUDED.mermaid_code,
                    citations_json = EXCLUDED.citations_json,
                    verification_summary = EXCLUDED.verification_summary,
                    external_action_result = COALESCE(EXCLUDED.external_action_result, reports.external_action_result)
                RETURNING id::text AS id, run_id::text AS run_id, share_token, is_public,
                          spec_markdown, mermaid_code, citations_json, verification_summary,
                          external_action_result, created_at;
                """,
                (
                    run_id,
                    user_id,
                    share_token,
                    spec_markdown,
                    mermaid_code,
                    Jsonb(citations),
                    Jsonb(verification_summary),
                    Jsonb(external_action_result) if external_action_result else None,
                ),
            )
            return dict(await cur.fetchone())

    return await _run_with_fresh_conn(_op)


async def update_report_external_action(run_id: str, result_json: dict[str, Any]) -> None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> None:
        await conn.execute(
            """
            UPDATE reports SET external_action_result = %s WHERE run_id = %s::uuid;
            """,
            (Jsonb(result_json), run_id),
        )

    await _run_with_fresh_conn(_op)


async def toggle_report_share(report_id: str, user_id: str, is_public: bool) -> dict[str, Any] | None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, Any] | None:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                UPDATE reports
                SET is_public = %s
                WHERE id = %s::uuid AND user_id = %s::uuid
                RETURNING id::text AS id, share_token, is_public;
                """,
                (is_public, report_id, user_id),
            )
            row = await cur.fetchone()
            return dict(row) if row else None

    return await _run_with_fresh_conn(_op)


async def get_tool_cache(cache_key: str) -> dict[str, Any] | None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, Any] | None:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT response_json
                FROM tool_cache
                WHERE cache_key = %s AND expires_at > now();
                """,
                (cache_key,),
            )
            row = await cur.fetchone()
            return row["response_json"] if row else None

    return await _run_with_fresh_conn(_op)


async def set_tool_cache(cache_key: str, tool_name: str, response_json: dict[str, Any], ttl_hours: int = 24) -> None:
    expires = datetime.now(timezone.utc) + timedelta(hours=ttl_hours)

    async def _op(conn: psycopg.AsyncConnection[Any]) -> None:
        await conn.execute(
            """
            INSERT INTO tool_cache (cache_key, tool_name, response_json, expires_at)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (cache_key)
            DO UPDATE SET response_json = EXCLUDED.response_json, expires_at = EXCLUDED.expires_at;
            """,
            (cache_key, tool_name, Jsonb(response_json), expires),
        )

    await _run_with_fresh_conn(_op)


async def get_idempotency_record(key: str) -> dict[str, Any] | None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> dict[str, Any] | None:
        async with conn.cursor() as cur:
            await cur.execute(
                "SELECT response_json FROM idempotency_keys WHERE key = %s;",
                (key,),
            )
            row = await cur.fetchone()
            return row["response_json"] if row else None

    return await _run_with_fresh_conn(_op)


async def save_idempotency_record(
    key: str,
    user_id: str,
    run_id: str,
    response_json: dict[str, Any],
) -> bool:
    """Returns True if inserted newly, False if key already existed (race-safe UNIQUE)."""
    async def _op(conn: psycopg.AsyncConnection[Any]) -> bool:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                INSERT INTO idempotency_keys (key, user_id, run_id, response_json)
                VALUES (%s, %s::uuid, %s::uuid, %s)
                ON CONFLICT (key) DO NOTHING
                RETURNING key;
                """,
                (key, user_id, run_id, Jsonb(response_json)),
            )
            return (await cur.fetchone()) is not None

    return await _run_with_fresh_conn(_op)


async def update_idempotency_record(key: str, response_json: dict[str, Any]) -> None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> None:
        await conn.execute(
            "UPDATE idempotency_keys SET response_json = %s WHERE key = %s;",
            (Jsonb(response_json), key),
        )

    await _run_with_fresh_conn(_op)


async def delete_idempotency_record(key: str) -> None:
    async def _op(conn: psycopg.AsyncConnection[Any]) -> None:
        await conn.execute(
            "DELETE FROM idempotency_keys WHERE key = %s;",
            (key,),
        )

    await _run_with_fresh_conn(_op)


async def purge_expired_checkpoints(retention_days: int = 7) -> None:
    """Protect Neon's 1 GB free cap by pruning completed intermediate checkpoints >7d old."""
    pool = get_pool()
    try:
        async with pool.connection() as conn:
            for table in ("checkpoint_writes", "checkpoint_blobs", "checkpoints"):
                await conn.execute(
                    f"""
                    DELETE FROM {table}
                    WHERE thread_id IN (
                        SELECT thread_id FROM runs
                        WHERE status IN ('completed', 'rejected_out_of_scope', 'failed')
                          AND updated_at < now() - (%s || ' days')::interval
                    );
                    """,
                    (str(retention_days),),
                )
    except Exception as exc:
        logger.warning("Checkpoint retention sweep skipped: %s", exc)
