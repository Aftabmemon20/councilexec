"""
Async Langfuse (OpenTelemetry-native SDK v4) Observability Wrapper.

Degrades cleanly to a zero-overhead no-op when LANGFUSE_PUBLIC_KEY or
LANGFUSE_SECRET_KEY is missing, so requests never block or fail.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import get_settings

logger = logging.getLogger("councilexec.observability")


class _NoOpObservation:
    """Zero-overhead span/generation stub when Langfuse keys are not configured."""

    def update(self, **_kwargs: Any) -> None:
        return None


class ObservabilityTracer:
    """Lazy OTel-backed Langfuse tracer with non-blocking shutdown/flush."""

    def __init__(self) -> None:
        self._client: Any | None = None
        self._init_attempted = False

    @property
    def enabled(self) -> bool:
        settings = get_settings()
        return bool(
            settings.langfuse_enabled
            and settings.langfuse_public_key.strip()
            and settings.langfuse_secret_key.strip()
        )

    def _get_client(self) -> Any | None:
        if not self.enabled:
            return None
        if self._client is not None:
            return self._client
        if self._init_attempted:
            return None
        self._init_attempted = True
        try:
            from langfuse import Langfuse

            settings = get_settings()
            self._client = Langfuse(
                public_key=settings.langfuse_public_key.strip(),
                secret_key=settings.langfuse_secret_key.strip(),
                host=settings.langfuse_host.strip() or "https://cloud.langfuse.com",
            )
            return self._client
        except Exception as exc:
            logger.warning("Langfuse initialization failed; tracing degraded to no-op: %s", exc)
            return None

    @contextmanager
    def trace_run(
        self,
        run_id: str,
        intent_mode: str | None = None,
        prompt_version: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        client = self._get_client()
        if client is None:
            yield _NoOpObservation()
            return
        try:
            from langfuse import propagate_attributes

            meta = {
                "run_id": run_id,
                "intent_mode": intent_mode or "unknown",
                "prompt_version": prompt_version,
                **(metadata or {}),
            }
            with client.start_as_current_observation(
                as_type="span",
                name="councilexec.run",
                metadata=meta,
                version=prompt_version or None,
            ) as span:
                with propagate_attributes(
                    session_id=run_id,
                    metadata=meta,
                    version=prompt_version or None,
                    trace_name="councilexec-council",
                ):
                    yield span
        except Exception as exc:
            logger.warning("Langfuse trace_run degraded to no-op: %s", exc)
            yield _NoOpObservation()

    @contextmanager
    def trace_node(
        self,
        node_name: str,
        agent_role: str,
        provider: str = "",
        model: str = "",
        prompt_version: str = "",
        prompt_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> Iterator[Any]:
        client = self._get_client()
        if client is None:
            yield _NoOpObservation()
            return
        try:
            as_type = "tool" if agent_role == "research" else "generation"
            meta = {
                "node": node_name,
                "agent_role": agent_role,
                "prompt_id": prompt_id,
                "prompt_version": prompt_version,
                **(metadata or {}),
            }
            with client.start_as_current_observation(
                as_type=as_type,
                name=f"node.{node_name}",
                model=model or None,
                version=prompt_version or None,
                metadata=meta,
            ) as obs:
                yield obs
        except Exception as exc:
            logger.warning("Langfuse trace_node degraded to no-op: %s", exc)
            yield _NoOpObservation()

    @staticmethod
    def record_node_result(
        observation: Any,
        *,
        provider: str,
        model: str,
        tokens_in: int = 0,
        tokens_out: int = 0,
        latency_ms: int = 0,
        fallback_used: bool = False,
        fallback_reason: str | None = None,
        diversity_degraded: bool = False,
        output: Any = None,
    ) -> None:
        if isinstance(observation, _NoOpObservation):
            return
        try:
            kwargs: dict[str, Any] = {
                "model": f"{provider}/{model}" if provider else model,
                "usage_details": {"input": int(tokens_in), "output": int(tokens_out)},
                "metadata": {
                    "provider": provider,
                    "model": model,
                    "latency_ms": int(latency_ms),
                    "fallback_used": bool(fallback_used),
                    "fallback_reason": fallback_reason,
                    "diversity_degraded": bool(diversity_degraded),
                },
                "level": "WARNING" if (fallback_used or diversity_degraded) else "DEFAULT",
            }
            if output is not None:
                kwargs["output"] = output
            observation.update(**kwargs)
        except Exception as exc:
            logger.debug("Langfuse record_node_result skipped: %s", exc)

    async def aflush(self) -> None:
        if self._client is None:
            return
        try:
            await asyncio.wait_for(asyncio.to_thread(self._client.flush), timeout=2.0)
        except Exception as exc:
            logger.warning("Langfuse flush timed out/skipped: %s", exc)

    async def ashutdown(self) -> None:
        if self._client is None:
            return
        try:
            await asyncio.wait_for(asyncio.to_thread(self._client.shutdown), timeout=3.0)
        except Exception as exc:
            logger.warning("Langfuse shutdown skipped: %s", exc)
        finally:
            self._client = None
            self._init_attempted = False


observability = ObservabilityTracer()
