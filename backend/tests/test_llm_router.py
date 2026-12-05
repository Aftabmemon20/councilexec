"""
Phase 1 Automated Tests for LLMRouter, Per-(Provider, Model) CircuitBreaker & Diversity.
All tests run deterministically offline via httpx.MockTransport ($0 cost).
"""

from __future__ import annotations

import asyncio
import json
import httpx
import pytest
from pydantic import BaseModel, Field

from app.llm_router import CircuitBreaker, LLMRouter


class SampleOutput(BaseModel):
    answer: str = Field(..., min_length=2)


def _openai_ok(payload_obj: dict) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": json.dumps(payload_obj)}}],
            "usage": {"prompt_tokens": 12, "completion_tokens": 8},
        },
    )


@pytest.mark.asyncio
async def test_429_retry_after_trips_only_that_model_and_rotates_groq(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "openai/gpt-oss-20b,qwen/qwen3.8-27b")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")

    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body["model"]
        seen_models.append(model)
        if model == "openai/gpt-oss-120b":
            return httpx.Response(429, headers={"Retry-After": "42"}, text="rate limited")
        return _openai_ok({"answer": f"ok from {model}"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res = await router.call_structured(
            preferred_provider="groq",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Test rotation",
        )
        assert res.provider == "groq"
        assert res.model == "openai/gpt-oss-20b"
        assert res.parsed.answer == "ok from openai/gpt-oss-20b"
        assert res.calls_made == 1
        assert res.fallback_used is True
        assert any("HTTP 429" in e and "42s" in e for e in res.fallback_events)

        # Only the 429'd model is OPEN with ~42s cooldown; second Groq model remains CLOSED
        assert router.breaker.state_of("groq", "openai/gpt-oss-120b") == "OPEN"
        assert router.breaker._rec("groq", "openai/gpt-oss-120b").cooldown_seconds == 42.0
        assert router.breaker.state_of("groq", "openai/gpt-oss-20b") == "CLOSED"

        # Next call skips openai/gpt-oss-120b in 0ms without sending an HTTP request to it
        seen_models.clear()
        res2 = await router.call_structured(
            preferred_provider="groq",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Second call",
        )
        assert seen_models == ["openai/gpt-oss-20b"]
        assert res2.model == "openai/gpt-oss-20b"
    finally:
        await router.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 404])
async def test_401_404_trips_600s_cooldown_and_skips_in_0ms(monkeypatch, status_code):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_bad")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_ok")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "")

    http_calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        http_calls.append(host)
        if "googleapis.com" in host:
            return httpx.Response(status_code, text="auth/model error")
        return _openai_ok({"answer": "groq backup"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res1 = await router.call_structured(
            preferred_provider="gemini",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="First call",
        )
        assert res1.provider == "groq"
        assert router.breaker.state_of("gemini", "gemini-3.5-flash-lite") == "OPEN"
        assert router.breaker._rec("gemini", "gemini-3.5-flash-lite").cooldown_seconds == 600.0
        assert len(http_calls) == 2

        # Second call skips Gemini completely in 0ms (only 1 HTTP call to Groq)
        http_calls.clear()
        res2 = await router.call_structured(
            preferred_provider="gemini",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Second call",
        )
        assert res2.provider == "groq"
        assert http_calls == ["api.groq.com"]
        assert any("0ms skip" in e for e in res2.fallback_events)
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_503_and_read_timeout_fail_over_with_full_fallback_events(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "")
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "googleapis.com" in host:
            return httpx.Response(503, text="service unavailable")
        if "api.groq.com" in host:
            raise httpx.ReadTimeout("read timed out", request=request)
        return _openai_ok({"answer": "openrouter saved the day"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res = await router.call_structured(
            preferred_provider="gemini",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Timeout + 503 test",
        )
        assert res.provider == "openrouter"
        assert res.parsed.answer == "openrouter saved the day"
        assert res.calls_made == 1
        assert res.fallback_used is True
        assert len(res.fallback_events) == 2
        assert "HTTP 503" in res.fallback_events[0]
        assert "timed out" in res.fallback_events[1]
        assert router.breaker.state_of("gemini", "gemini-3.5-flash-lite") == "OPEN"
        assert router.breaker._rec("gemini", "gemini-3.5-flash-lite").cooldown_seconds == 15.0
        assert router.breaker.state_of("groq", "openai/gpt-oss-120b") == "OPEN"
    finally:
        await router.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize("bad_content", [None, "{not valid json", '{"answer": ""}'])
async def test_null_content_and_malformed_json_trigger_single_repair_calls_made_2(
    monkeypatch, bad_content
):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    call_idx = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        if call_idx == 1:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": bad_content}}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2},
                },
            )
        return _openai_ok({"answer": "repaired output"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res = await router.call_structured(
            preferred_provider="gemini",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Repair test",
        )
        assert call_idx == 2
        assert res.calls_made == 2
        assert res.parsed.answer == "repaired output"
        assert res.tokens_in == 22
        assert res.tokens_out == 10
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_exclude_providers_routes_critic_to_different_company_and_flags_degraded_only_on_reuse(
    monkeypatch,
):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "")
    monkeypatch.setenv("OPENROUTER_API_KEY", "")

    def healthy_handler(request: httpx.Request) -> httpx.Response:
        if "googleapis.com" in request.url.host:
            return _openai_ok({"answer": "gemini"})
        return _openai_ok({"answer": "groq"})

    router = LLMRouter(transport=httpx.MockTransport(healthy_handler))
    try:
        # Even if preferred_provider="gemini" is passed, exclude_providers={"gemini"} picks Groq
        res_diverse = await router.call_structured(
            preferred_provider="gemini",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Diverse critic",
            exclude_providers={"gemini"},
        )
        assert res_diverse.provider == "groq"
        assert res_diverse.diversity_degraded is False
    finally:
        await router.aclose()

    # Now Groq is unavailable -> forced fallback to Gemini sets diversity_degraded=True
    def forced_reuse_handler(request: httpx.Request) -> httpx.Response:
        if "api.groq.com" in request.url.host:
            return httpx.Response(503, text="groq down")
        return _openai_ok({"answer": "gemini fallback"})

    router2 = LLMRouter(transport=httpx.MockTransport(forced_reuse_handler))
    try:
        res_degraded = await router2.call_structured(
            preferred_provider="groq",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Degraded diversity",
            exclude_providers={"gemini"},
        )
        assert res_degraded.provider == "gemini"
        assert res_degraded.diversity_degraded is True
        assert any("diversity degraded" in e for e in res_degraded.fallback_events)
    finally:
        await router2.aclose()


@pytest.mark.asyncio
async def test_byok_anthropic_and_openai_supported_and_aclose_cleans_client(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.anthropic.com":
            assert request.headers["x-api-key"] == "sk-ant-test"
            return httpx.Response(
                200,
                json={
                    "content": [{"type": "text", "text": '{"answer": "claude ok"}'}],
                    "usage": {"input_tokens": 15, "output_tokens": 5},
                },
            )
        if request.url.host == "api.openai.com":
            assert request.headers["authorization"] == "Bearer sk-openai-test"
            return _openai_ok({"answer": "openai ok"})
        raise AssertionError(f"Unexpected host: {request.url.host}")

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        r_ant = await router.call_structured(
            preferred_provider="anthropic",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="BYOK anthropic",
            byok_provider="anthropic",
            byok_key="sk-ant-test",
            byok_model="claude-sonnet-4-5",
        )
        assert r_ant.provider == "anthropic"
        assert r_ant.parsed.answer == "claude ok"
        assert router._client is not None and not router._client.is_closed

        r_oai = await router.call_structured(
            preferred_provider="openai",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="BYOK openai",
            byok_provider="openai",
            byok_key="sk-openai-test",
            byok_model="gpt-4o-mini",
        )
        assert r_oai.provider == "openai"
        assert r_oai.parsed.answer == "openai ok"
    finally:
        await router.aclose()
        assert router._client is None


@pytest.mark.asyncio
async def test_retry_after_clamping_403_connect_error_and_strict_diversity(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    monkeypatch.setenv("GROQ_FALLBACK_MODELS", "openai/gpt-oss-20b")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv("OPENROUTER_FALLBACK_MODELS", "")

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "googleapis.com" in host:
            return httpx.Response(403, text="forbidden")
        if "api.groq.com" in host:
            model = json.loads(request.content.decode("utf-8"))["model"]
            if model == "openai/gpt-oss-120b":
                return httpx.Response(429, headers={"Retry-After": "1"}, text="short clamp")
            return httpx.Response(429, headers={"Retry-After": "999"}, text="max clamp")
        raise httpx.ConnectError("dns down", request=request)

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(RuntimeError, match="All LLM providers unavailable"):
            await router.call_structured(
                preferred_provider="groq",
                schema_cls=SampleOutput,
                system_prompt="Return JSON",
                user_prompt="Clamp + strict diversity",
                exclude_providers={"gemini"},
                strict_diversity=True,
            )
        assert router.breaker._rec("groq", "openai/gpt-oss-120b").cooldown_seconds == 5.0
        assert router.breaker._rec("groq", "openai/gpt-oss-20b").cooldown_seconds == 300.0
        assert router.breaker.state_of("openrouter", "openrouter/free") == "OPEN"
        # Because strict_diversity=True, gemini (excluded) was never called
        assert router.breaker.state_of("gemini", "gemini-3.5-flash-lite") == "CLOSED"
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_finish_reason_length_skips_repair_and_fails_over(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv(
        "OPENROUTER_FALLBACK_MODELS",
        "nvidia/nemotron-3-ultra-550b-a55b:free,baidu/ernie-5.5-flash-preview:free",
    )
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")

    calls: list[tuple[str, str, list[str] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        model = body.get("model", "")
        calls.append((request.url.host, model, body.get("models")))
        if "openrouter.ai" in request.url.host:
            assert body.get("reasoning") == {"effort": "minimal", "exclude": True}
            assert body.get("models") == [
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                "baidu/ernie-5.5-flash-preview:free",
            ]
            # First OpenRouter call hits length truncation -> no repair, fail over immediately to Gemini!
            return httpx.Response(
                200,
                json={
                    "model": model,
                    "choices": [
                        {
                            "message": {"content": '{"partial": '},
                            "finish_reason": "length",
                        }
                    ],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 4096},
                },
            )
        if "googleapis.com" in request.url.host:
            return _openai_ok({"answer": "gemini backup succeeded"})
        return _openai_ok({"answer": "groq should not run before gemini"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res = await router.call_structured(
            preferred_provider="openrouter",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Truncation test",
            max_tokens=8192,
            exclude_providers={"gemini"},
            fallback_providers=("gemini", "groq"),
        )
        # Exactly 1 OpenRouter attempt (native models array, zero repair/loop) -> fails over to Gemini before Groq
        assert calls == [
            (
                "openrouter.ai",
                "nvidia/nemotron-3-ultra-550b-a55b:free",
                [
                    "nvidia/nemotron-3-ultra-550b-a55b:free",
                    "baidu/ernie-5.5-flash-preview:free",
                ],
            ),
            ("generativelanguage.googleapis.com", "gemini-3.5-flash-lite", None),
        ]
        assert res.provider == "gemini"
        assert res.parsed.answer == "gemini backup succeeded"
        assert res.fallback_used is True
        assert "output truncated (finish_reason=length)" in (res.fallback_reason or "")
        assert res.fallback_event_records[0]["provider"] == "openrouter"
        assert res.fallback_event_records[0]["finish_reason"] == "length"
        assert isinstance(res.fallback_event_records[0]["elapsed_ms"], int)
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_openrouter_reasoning_400_retry_and_single_native_attempt_cap(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv(
        "OPENROUTER_FALLBACK_MODELS",
        "nvidia/nemotron-3-ultra-550b-a55b:free,baidu/ernie-5.5-flash-preview:free,nvidia/nemotron-3.5-lightning:free",
    )
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GROQ_API_KEY", "")

    openrouter_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        if "openrouter.ai" in request.url.host:
            openrouter_payloads.append(body)
            # First request rejects reasoning with 400 -> retry once without reasoning, then 429 exits OpenRouter immediately
            if "reasoning" in body:
                return httpx.Response(400, text="Unsupported parameter: reasoning")
            return httpx.Response(429, headers={"Retry-After": "10"}, text="rate limited")
        return _openai_ok({"answer": "gemini rescued after 1 openrouter attempt"})

    router = LLMRouter(transport=httpx.MockTransport(handler))
    try:
        res = await router.call_structured(
            preferred_provider="openrouter",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Cap test",
        )
        assert res.provider == "gemini"
        assert res.parsed.answer == "gemini rescued after 1 openrouter attempt"
        # Single primary OpenRouter target (retried once without reasoning on 400), passing native models[:2]
        assert len(openrouter_payloads) == 2
        assert openrouter_payloads[0]["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
        assert openrouter_payloads[0]["models"] == [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "baidu/ernie-5.5-flash-preview:free",
        ]
        assert openrouter_payloads[0]["reasoning"] == {"effort": "minimal", "exclude": True}
        assert "reasoning" not in openrouter_payloads[1]
    finally:
        await router.aclose()


@pytest.mark.asyncio
async def test_stalled_openrouter_hits_wait_for_and_fails_over_to_gemini_before_groq(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setenv(
        "OPENROUTER_FALLBACK_MODELS",
        "nvidia/nemotron-3-ultra-550b-a55b:free,baidu/ernie-5.5-flash-preview:free",
    )
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    monkeypatch.setenv("OPENROUTER_TIMEOUT_SECONDS", "0.06")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza_test")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setenv("GEMINI_FALLBACK_MODELS", "")
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")

    hosts_called: list[str] = []

    class SlowOpenRouterTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            hosts_called.append(request.url.host)
            if "openrouter.ai" in request.url.host:
                # Simulate slow trickling stream that stalls past OpenRouter's 0.06s wait_for cap
                await asyncio.sleep(0.35)
                return _openai_ok({"answer": "too late"})
            if "googleapis.com" in request.url.host:
                return _openai_ok({"answer": "gemini fast failover"})
            return _openai_ok({"answer": "groq backup"})

    router = LLMRouter(transport=SlowOpenRouterTransport())
    try:
        res = await router.call_structured(
            preferred_provider="openrouter",
            schema_cls=SampleOutput,
            system_prompt="Return JSON",
            user_prompt="Stall timeout failover test",
            max_tokens=8192,
            exclude_providers={"gemini"},
            fallback_providers=("gemini", "groq"),
        )
        assert res.provider == "gemini"
        assert res.parsed.answer == "gemini fast failover"
        assert hosts_called == [
            "openrouter.ai",
            "generativelanguage.googleapis.com",
        ]
        assert res.fallback_used is True
        assert any("timed out" in e for e in res.fallback_events)
        or_rec = next(r for r in res.fallback_event_records if r["provider"] == "openrouter")
        assert or_rec["model"] == "nvidia/nemotron-3-ultra-550b-a55b:free"
        assert "timed out" in (or_rec["error"] or "")
        assert or_rec["elapsed_ms"] >= 40
    finally:
        await router.aclose()
