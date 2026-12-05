"""
Production 3-Company + BYOK Async LLMRouter with Per-(Provider, Model) Circuit Breaker.

Supported Providers:
  - gemini     : Google AI Studio Free (gemini-3.5-flash-lite)
  - groq       : Groq Free with multi-model rotation (openai/gpt-oss-120b -> fallbacks)
  - openrouter : OpenRouter Free Router (openrouter/free)
  - anthropic  : BYOK Anthropic Claude (/v1/messages, header-only key!)
  - openai     : BYOK OpenAI GPT (header-only key!)

Circuit Breaker States (per `(provider, model)`):
  CLOSED    -> Healthy, traffic routed normally.
  OPEN      -> Tripped on 429 (Retry-After 5-300s), 5xx/Timeout (60s), or 401/403/404 (600s);
               skipped in 0ms until cooldown expires.
  HALF-OPEN -> After cooldown, allows 1 probe to auto-recover.
"""

from __future__ import annotations

import asyncio
import email.utils
import json
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Sequence, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import get_settings

logger = logging.getLogger("councilexec.router")

T = TypeVar("T", bound=BaseModel)

PROVIDER_ENDPOINTS: dict[str, str] = {
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
    "openai": "https://api.openai.com/v1/chat/completions",
    "anthropic": "https://api.anthropic.com/v1/messages",
}

FREE_PROVIDER_ORDER: tuple[str, ...] = ("gemini", "groq", "openrouter")


class _TargetFailure(Exception):
    """Failure that should trip the `(provider, model)` circuit breaker."""

    def __init__(self, reason: str, cooldown_seconds: float) -> None:
        super().__init__(reason)
        self.reason = reason
        self.cooldown_seconds = cooldown_seconds


class _TruncatedOutputError(RuntimeError):
    """LLM stopped due to `finish_reason=length` — fail over without schema repair."""

    def __init__(self, reason: str, *, model: str, finish_reason: str = "length") -> None:
        super().__init__(reason)
        self.model = model
        self.finish_reason = finish_reason


@dataclass
class BreakerRecord:
    state: str = "CLOSED"  # CLOSED | OPEN | HALF-OPEN
    opened_at: float = 0.0
    cooldown_seconds: float = 60.0
    last_reason: str = ""


class CircuitBreaker:
    """In-memory per-(provider, model) Circuit Breaker."""

    def __init__(self, default_cooldown: float = 60.0) -> None:
        self.default_cooldown = default_cooldown
        self._records: dict[tuple[str, str], BreakerRecord] = {}

    @staticmethod
    def _key(provider: str, model: str = "*") -> tuple[str, str]:
        return (provider.lower().strip(), (model or "*").strip())

    def _rec(self, provider: str, model: str = "*") -> BreakerRecord:
        k = self._key(provider, model)
        if k not in self._records:
            self._records[k] = BreakerRecord(cooldown_seconds=self.default_cooldown)
        return self._records[k]

    def state_of(self, provider: str, model: str = "*") -> str:
        rec = self._rec(provider, model)
        if rec.state == "OPEN":
            if (time.monotonic() - rec.opened_at) >= rec.cooldown_seconds:
                rec.state = "HALF-OPEN"
        return rec.state

    def allow_request(self, provider: str, model: str = "*") -> bool:
        return self.state_of(provider, model) in ("CLOSED", "HALF-OPEN")

    def record_success(self, provider: str, model: str = "*") -> None:
        rec = self._rec(provider, model)
        rec.state = "CLOSED"
        rec.last_reason = ""

    def trip(
        self,
        provider: str,
        reason: str,
        cooldown_override: float | None = None,
        model: str = "*",
    ) -> None:
        rec = self._rec(provider, model)
        rec.state = "OPEN"
        rec.opened_at = time.monotonic()
        rec.cooldown_seconds = (
            cooldown_override if cooldown_override is not None else self.default_cooldown
        )
        rec.last_reason = reason
        logger.warning(
            "CircuitBreaker OPEN for %s/%s (%ss): %s",
            provider,
            model,
            rec.cooldown_seconds,
            reason,
        )

    def snapshot(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for (p, m), r in self._records.items():
            key = f"{p}:{m}" if m != "*" else p
            out[key] = {
                "provider": p,
                "model": m,
                "state": self.state_of(p, m),
                "cooldown_seconds": r.cooldown_seconds,
                "last_reason": r.last_reason,
            }
        return out


@dataclass
class LLMCallResult:
    parsed: Any
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    calls_made: int = 1
    fallback_used: bool = False
    fallback_reason: str | None = None
    fallback_events: list[str] = field(default_factory=list)
    fallback_event_records: list[dict[str, Any]] = field(default_factory=list)
    diversity_degraded: bool = False


def parse_retry_after(
    header_val: str | None,
    default_seconds: float = 60.0,
    min_seconds: float = 5.0,
    max_seconds: float = 300.0,
) -> float:
    """Parse HTTP Retry-After (integer/float seconds or HTTP-date) and clamp to [min, max]."""
    if not header_val or not header_val.strip():
        return default_seconds
    raw = header_val.strip()
    try:
        secs = float(raw)
        return max(min_seconds, min(max_seconds, secs))
    except ValueError:
        pass
    try:
        dt = email.utils.parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(min_seconds, min(max_seconds, secs))
    except Exception:
        return default_seconds


def extract_json_object(raw_text: str | None) -> dict[str, Any]:
    """Safely strip outer markdown fences / prose and parse strict JSON."""
    if not raw_text or not raw_text.strip():
        raise ValueError("Empty LLM response content.")

    cleaned = raw_text.strip()

    # Fast-path valid raw JSON so inner markdown code blocks inside string values are untouched
    if cleaned.startswith("{"):
        try:
            obj = json.loads(cleaned)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass

    # Strip outer ```json ... ``` wrapper if present
    outer_fence = re.match(r"^```(?:json)?\s*(\{.*\})\s*```$", cleaned, re.DOTALL)
    if outer_fence:
        cleaned = outer_fence.group(1)
    else:
        first_brace = cleaned.find("{")
        last_brace = cleaned.rfind("}")
        if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
            cleaned = cleaned[first_brace : last_brace + 1]

    obj = json.loads(cleaned)
    if not isinstance(obj, dict):
        raise ValueError("Extracted JSON value is not an object.")
    return obj


class LLMRouter:
    """Routes structured JSON requests across 3 companies + BYOK with per-model circuit breakers."""

    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._external_client = client
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._client_loop: asyncio.AbstractEventLoop | None = None
        self._breaker = breaker

    @property
    def breaker(self) -> CircuitBreaker:
        if self._breaker is None:
            settings = get_settings()
            self._breaker = CircuitBreaker(
                default_cooldown=float(settings.circuit_cooldown_seconds)
            )
        return self._breaker

    def _get_client(self, timeout_s: float) -> httpx.AsyncClient:
        if self._external_client is not None:
            return self._external_client
        loop = asyncio.get_running_loop()
        if (
            self._client is None
            or self._client.is_closed
            or self._client_loop is not loop
        ):
            limits = httpx.Limits(max_connections=20, max_keepalive_connections=10)
            kwargs: dict[str, Any] = {
                "limits": limits,
                "timeout": httpx.Timeout(timeout_s),
            }
            if self._transport is not None:
                kwargs["transport"] = self._transport
            self._client = httpx.AsyncClient(**kwargs)
            self._client_loop = loop
        return self._client

    async def aclose(self) -> None:
        """Close the shared pooled httpx client during FastAPI shutdown."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None
        self._client_loop = None

    @staticmethod
    def _resolve_provider_targets(
        provider: str,
        byok_provider: str | None = None,
        byok_key: str | None = None,
        byok_model: str | None = None,
    ) -> tuple[str, list[str]] | None:
        """Return (api_key, ordered_models) for a provider, or None if unconfigured."""
        settings = get_settings()
        p = provider.lower().strip()
        if p not in PROVIDER_ENDPOINTS:
            return None

        api_key: str = ""
        base_models = settings.models_for_provider(p)
        models = list(base_models)

        if byok_key and byok_key.strip() and byok_provider and byok_provider.lower().strip() == p:
            api_key = byok_key.strip()
            if byok_model and byok_model.strip():
                custom = byok_model.strip()
                models = [custom] + [m for m in base_models if m != custom]
        elif p == "gemini":
            api_key = settings.gemini_api_key.strip()
        elif p == "groq":
            api_key = settings.groq_api_key.strip()
        elif p == "openrouter":
            api_key = settings.openrouter_api_key.strip()

        if not api_key or not models:
            return None
        return (api_key, models)

    @staticmethod
    def _build_provider_order(
        preferred_provider: str,
        exclude_providers: set[str],
        strict_diversity: bool,
        byok_provider: str | None,
        byok_key: str | None,
        fallback_providers: Sequence[str] | None = None,
    ) -> list[str]:
        """Build provider failover order: respects explicit fallback_providers or diversity order."""
        pref = preferred_provider.lower().strip()
        byok_p = (
            byok_provider.lower().strip()
            if byok_provider and byok_key and byok_key.strip()
            else None
        )
        explicit_fb = [
            p.lower().strip()
            for p in (fallback_providers or ())
            if p and p.lower().strip() in PROVIDER_ENDPOINTS
        ]

        raw_candidates: list[str] = []
        for p in [pref, byok_p, *explicit_fb, *FREE_PROVIDER_ORDER]:
            if p and p in PROVIDER_ENDPOINTS and p not in raw_candidates:
                raw_candidates.append(p)

        if strict_diversity:
            return [p for p in raw_candidates if p not in exclude_providers]

        # OpenRouter failover always prioritizes Gemini before Groq unless caller overrides.
        if explicit_fb or pref == "openrouter":
            priority_fb = explicit_fb or ["gemini", "groq"]
            head = [p for p in [pref, byok_p] if p and p in raw_candidates]
            ordered: list[str] = []
            for p in head:
                if p not in ordered:
                    ordered.append(p)
            for p in [*priority_fb, *raw_candidates]:
                if p in raw_candidates and p not in ordered:
                    ordered.append(p)
            return ordered

        primary_diverse = [p for p in raw_candidates if p not in exclude_providers]
        excluded_fallback = [p for p in raw_candidates if p in exclude_providers]
        return primary_diverse + excluded_fallback

    async def _raw_chat(
        self,
        provider: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int,
        timeout_s: float,
        *,
        openrouter_models: list[str] | None = None,
    ) -> tuple[str, int, int, str]:
        """Execute one async HTTP LLM call wrapped in hard asyncio.wait_for wall-clock timeout."""
        settings = get_settings()
        url = PROVIDER_ENDPOINTS[provider]
        client = self._get_client(timeout_s)
        default_cd = float(settings.circuit_cooldown_seconds)
        auth_cd = float(settings.circuit_auth_cooldown_seconds)

        async def _send_request() -> httpx.Response:
            if provider == "anthropic":
                return await client.post(
                    url,
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json={
                        "model": model,
                        "max_tokens": max_tokens,
                        "temperature": 0.2,
                        "system": system_prompt,
                        "messages": [{"role": "user", "content": user_prompt}],
                    },
                    timeout=timeout_s,
                )

            headers = {
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            }
            if provider == "openrouter":
                headers["HTTP-Referer"] = "https://councilexec.local"
                headers["X-Title"] = "CouncilExec"

            payload: dict[str, Any] = {
                "model": model,
                "temperature": 0.2,
                "max_tokens": max_tokens,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if provider in ("gemini", "groq", "openai"):
                payload["response_format"] = {"type": "json_object"}
                if provider == "groq" and "gpt-oss-" in model.lower():
                    payload["reasoning_effort"] = "low"
            elif provider == "openrouter":
                payload["reasoning"] = {"effort": "minimal", "exclude": True}
                if openrouter_models:
                    payload["models"] = list(openrouter_models[:2])

            first_resp = await client.post(url, headers=headers, json=payload, timeout=timeout_s)
            if first_resp.status_code == 400 and (
                "reasoning" in payload or "reasoning_effort" in payload
            ):
                logger.info(
                    "Retrying %s/%s once without reasoning effort fields after HTTP 400.",
                    provider,
                    model,
                )
                payload_no_reasoning = {
                    k: v
                    for k, v in payload.items()
                    if k not in ("reasoning", "reasoning_effort")
                }
                return await client.post(
                    url, headers=headers, json=payload_no_reasoning, timeout=timeout_s
                )
            return first_resp

        try:
            resp = await asyncio.wait_for(_send_request(), timeout=timeout_s)
        except (asyncio.TimeoutError, TimeoutError, httpx.TimeoutException) as exc:
            raise _TargetFailure(
                f"{provider}/{model} timed out after {timeout_s}s",
                cooldown_seconds=default_cd,
            ) from exc
        except httpx.RequestError as exc:
            raise _TargetFailure(
                f"{provider}/{model} network error: {exc}",
                cooldown_seconds=default_cd,
            ) from exc

        if resp.status_code == 429:
            cooldown = parse_retry_after(
                resp.headers.get("retry-after"),
                default_seconds=default_cd,
                min_seconds=settings.retry_after_min_seconds,
                max_seconds=settings.retry_after_max_seconds,
            )
            raise _TargetFailure(
                f"{provider}/{model} HTTP 429 (cooldown {cooldown:.0f}s)",
                cooldown_seconds=cooldown,
            )
        if resp.status_code in (401, 403, 404):
            raise _TargetFailure(
                f"{provider}/{model} HTTP {resp.status_code} (auth/model unavailable, cooldown {auth_cd:.0f}s)",
                cooldown_seconds=auth_cd,
            )
        if resp.status_code == 503:
            raise _TargetFailure(
                f"{provider}/{model} HTTP 503 service unavailable (cooldown 15s)",
                cooldown_seconds=15.0,
            )
        if resp.status_code >= 500:
            raise _TargetFailure(
                f"{provider}/{model} HTTP {resp.status_code} server error",
                cooldown_seconds=default_cd,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"{provider}/{model} HTTP {resp.status_code}: {resp.text[:240]}")

        body = resp.json()
        if isinstance(body, dict) and body.get("error") and not body.get("choices") and not body.get("content"):
            raise RuntimeError(f"{provider}/{model} API error payload: {str(body['error'])[:200]}")

        if provider == "anthropic":
            blocks = body.get("content") or []
            text = "".join(
                str(b.get("text") or "")
                for b in blocks
                if isinstance(b, dict) and b.get("type") == "text"
            )
            usage = body.get("usage") or {}
            resolved_model = str(body.get("model") or model).strip() or model
            return text, int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0), resolved_model

        choices = body.get("choices") or []
        if not choices:
            raise ValueError(f"{provider}/{model} returned empty choices list.")
        resolved_model = str(body.get("model") or model).strip() or model
        finish_reason = str(choices[0].get("finish_reason") or "").lower().strip()
        if finish_reason == "length":
            raise _TruncatedOutputError(
                f"{provider}/{resolved_model} output truncated (finish_reason=length)",
                model=resolved_model,
                finish_reason="length",
            )
        message = choices[0].get("message") or {}
        raw_content = message.get("content")
        text = "" if raw_content is None else str(raw_content)
        usage = body.get("usage") or {}
        return text, int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0), resolved_model

    async def call_structured(
        self,
        preferred_provider: str,
        schema_cls: type[T],
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 1000,
        byok_provider: str | None = None,
        byok_key: str | None = None,
        byok_model: str | None = None,
        exclude_providers: set[str] | None = None,
        strict_diversity: bool = False,
        fallback_providers: Sequence[str] | None = None,
        timeout_s: float | None = None,
    ) -> LLMCallResult:
        """
        Call preferred provider/model with hard wall-clock timeouts, OpenRouter native
        single-attempt routing, circuit-breaker failover, and max 1 schema auto-repair.
        """
        settings = get_settings()
        start = time.perf_counter()
        pref_norm = preferred_provider.lower().strip()
        excluded_norm = {p.lower().strip() for p in (exclude_providers or set()) if p.strip()}

        provider_order = self._build_provider_order(
            preferred_provider=pref_norm,
            exclude_providers=excluded_norm,
            strict_diversity=strict_diversity,
            byok_provider=byok_provider,
            byok_key=byok_key,
            fallback_providers=fallback_providers,
        )

        fallback_events: list[str] = []
        fallback_event_records: list[dict[str, Any]] = []
        if pref_norm in excluded_norm:
            fallback_events.append(
                f"{pref_norm}: excluded for provider diversity (trying other companies first)"
            )
            fallback_event_records.append(
                {
                    "provider": pref_norm,
                    "model": None,
                    "error": "excluded for provider diversity",
                    "finish_reason": None,
                    "elapsed_ms": 0,
                }
            )

        calls_made = 0

        for provider in provider_order:
            resolved = self._resolve_provider_targets(
                provider=provider,
                byok_provider=byok_provider,
                byok_key=byok_key,
                byok_model=byok_model,
            )
            if not resolved:
                fallback_events.append(f"{provider}: not configured")
                fallback_event_records.append(
                    {
                        "provider": provider,
                        "model": None,
                        "error": "not configured",
                        "finish_reason": None,
                        "elapsed_ms": 0,
                    }
                )
                continue

            api_key, models = resolved
            if provider == "openrouter":
                openrouter_models = models[:2]
                target_models = [openrouter_models[0]]
            else:
                openrouter_models = None
                target_models = models

            for model in target_models:
                if not self.breaker.allow_request(provider, model):
                    rec = self.breaker._rec(provider, model)
                    fallback_events.append(
                        f"{provider}/{model}: circuit OPEN ({rec.last_reason}) — 0ms skip"
                    )
                    fallback_event_records.append(
                        {
                            "provider": provider,
                            "model": model,
                            "error": f"circuit OPEN ({rec.last_reason})",
                            "finish_reason": None,
                            "elapsed_ms": 0,
                        }
                    )
                    continue

                attempt_timeout = (
                    float(timeout_s)
                    if timeout_s is not None
                    else (
                        float(settings.openrouter_timeout_seconds)
                        if provider == "openrouter"
                        else float(settings.llm_timeout_seconds)
                    )
                )
                attempt_t0 = time.perf_counter()

                try:
                    raw_text, t_in, t_out, used_model = await self._raw_chat(
                        provider=provider,
                        api_key=api_key,
                        model=model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                        max_tokens=max_tokens,
                        timeout_s=attempt_timeout,
                        openrouter_models=openrouter_models,
                    )
                    calls_made += 1
                    self.breaker.record_success(provider, model)

                    try:
                        parsed = schema_cls.model_validate(extract_json_object(raw_text))
                    except (ValueError, json.JSONDecodeError, ValidationError) as parse_err:
                        logger.warning(
                            "Schema/content validation failed on %s/%s; running 1 targeted repair.",
                            provider,
                            used_model,
                        )
                        preview = (raw_text or "<empty response>")[:1200]
                        repair_prompt = (
                            f"Your previous output failed strict JSON/Pydantic validation:\n{parse_err}\n\n"
                            f"Previous output:\n{preview}\n\n"
                            f"Original task:\n{user_prompt[:1500]}\n\n"
                            "Return ONLY the corrected raw JSON object matching every required key."
                        )
                        raw_fix, fix_in, fix_out, used_model = await self._raw_chat(
                            provider=provider,
                            api_key=api_key,
                            model=used_model,
                            system_prompt=system_prompt,
                            user_prompt=repair_prompt,
                            max_tokens=max_tokens,
                            timeout_s=attempt_timeout,
                            openrouter_models=openrouter_models,
                        )
                        calls_made += 1
                        t_in += fix_in
                        t_out += fix_out
                        parsed = schema_cls.model_validate(extract_json_object(raw_fix))

                    latency_ms = int((time.perf_counter() - start) * 1000)
                    diversity_degraded = provider in excluded_norm
                    if diversity_degraded:
                        fallback_events.append(
                            f"{provider}/{used_model}: forced reuse (diversity degraded)"
                        )
                        fallback_event_records.append(
                            {
                                "provider": provider,
                                "model": used_model,
                                "error": "forced reuse (diversity degraded)",
                                "finish_reason": None,
                                "elapsed_ms": latency_ms,
                            }
                        )
                    fallback_used = bool(fallback_events) or (provider != pref_norm)
                    fallback_reason = "; ".join(fallback_events) if fallback_events else None

                    return LLMCallResult(
                        parsed=parsed,
                        provider=provider,
                        model=used_model,
                        tokens_in=t_in,
                        tokens_out=t_out,
                        latency_ms=latency_ms,
                        calls_made=calls_made,
                        fallback_used=fallback_used,
                        fallback_reason=fallback_reason,
                        fallback_events=fallback_events,
                        fallback_event_records=fallback_event_records,
                        diversity_degraded=diversity_degraded,
                    )

                except _TargetFailure as exc:
                    attempt_ms = int((time.perf_counter() - attempt_t0) * 1000)
                    self.breaker.trip(
                        provider,
                        exc.reason,
                        cooldown_override=exc.cooldown_seconds,
                        model=model,
                    )
                    fallback_events.append(f"{exc.reason} ({attempt_ms}ms)")
                    fallback_event_records.append(
                        {
                            "provider": provider,
                            "model": model,
                            "error": exc.reason,
                            "finish_reason": None,
                            "elapsed_ms": attempt_ms,
                        }
                    )
                    continue
                except Exception as exc:
                    attempt_ms = int((time.perf_counter() - attempt_t0) * 1000)
                    fin = getattr(exc, "finish_reason", None)
                    err_model = getattr(exc, "model", None) or model
                    err_msg = str(exc)[:180]
                    logger.warning("Target %s/%s failed (%s); trying next.", provider, err_model, exc)
                    fallback_events.append(f"{provider}/{err_model}: {err_msg} ({attempt_ms}ms)")
                    fallback_event_records.append(
                        {
                            "provider": provider,
                            "model": err_model,
                            "error": err_msg,
                            "finish_reason": fin,
                            "elapsed_ms": attempt_ms,
                        }
                    )
                    continue

        trail = "; ".join(fallback_events) if fallback_events else "No configured LLM providers available."
        raise RuntimeError(f"All LLM providers unavailable (graceful degradation). Trail: {trail}")


# Shared singleton router for the single Render container
llm_router = LLMRouter()
