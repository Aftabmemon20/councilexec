"""
Slice 1 Thin Async Gemini Client (OpenAI-Compatible REST via httpx).

Why direct httpx instead of a heavy wrapper SDK?
  - Zero 512 MB RAM overhead & zero SDK breaking-change churn.
  - Exposes exact HTTP status codes (429) & headers for our Slice 2
    3-company LLMRouter + 60s Circuit Breaker.
  - Works identically across Gemini, Groq, and OpenRouter!
"""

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
    """Validated DraftPlan plus real provider telemetry."""

    plan: DraftPlan
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    latency_ms: int


def _extract_json_object(raw_text: str) -> dict:
    """Strip accidental markdown fences and parse strict JSON."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, re.DOTALL)
    if fence_match:
        cleaned = fence_match.group(1)
    return json.loads(cleaned)


async def call_gemini_architect(
    goal: str,
    constraints: list[str],
) -> ArchitectResult:
    """
    Run Round 1 Architect on Google AI Studio Free Tier (`gemini-3.5-flash-lite`)
    and validate the response against Pydantic `DraftPlan`.
    """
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
        "\n".join(f"- {c}" for c in constraints) if constraints else "- $0 free tier preferred"
    )
    user_prompt = f"Goal: {goal}\n\nConstraints:\n{constraints_text}"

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
