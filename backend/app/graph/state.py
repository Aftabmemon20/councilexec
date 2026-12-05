"""
Typed LangGraph CouncilState + Zero-Persistence ContextVar for BYOK & GitHub Tokens.

CRITICAL SECURITY DESIGN:
  User BYOK API keys and GitHub write tokens are held strictly in a Python
  ContextVar for the lifetime of a single HTTP request — NEVER placed inside
  CouncilState — so they can NEVER be serialized into Neon Postgres checkpoints!
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any, TypedDict


@dataclass
class EphemeralCredentials:
    byok_provider: str | None = None
    byok_key: str | None = None
    byok_model: str | None = None
    github_token: str | None = None


ephemeral_creds_var: ContextVar[EphemeralCredentials] = ContextVar(
    "councilexec_ephemeral_creds",
    default=EphemeralCredentials(),
)


class CouncilState(TypedDict, total=False):
    run_id: str
    user_id: str
    goal: str
    constraints: list[str]
    model_config: dict[str, str]
    enabled_tools: list[str]
    github_repo: str | None

    # Node 0: Intent Classification & Prompt Versioning
    intent_mode: str | None
    intent_reason: str | None
    refusal_message: str | None
    prompt_version: str | None
    degraded_error: dict[str, Any] | None

    # Diversity Tracking (Company 1 != Company 2 != Company 3)
    architect_provider: str | None
    critic_provider: str | None
    judge_provider: str | None
    diversity_degraded: bool

    # Round 1: Architect v1 -> Anonymized Critic -> Live Web Proof
    draft_plan: dict[str, Any] | None
    critic_review: dict[str, Any] | None
    fetched_tool_urls: list[str]
    verified_evidence: list[dict[str, Any]]

    # Round 2 (Bounded Iteration): Architect Rebuttal & Plan v2
    revised_plan: dict[str, Any] | None

    # Node 5: HITL Steering Decisions
    human_decisions: str | None

    # Node 6 + 6b: 3rd-Company Neutral Judge + Deterministic Verifiers
    final_spec: dict[str, Any] | None
    verification_report: dict[str, Any] | None
    report_record: dict[str, Any] | None
    repair_attempts: int

    # Node 7: Approval-Gated GitHub Write
    github_result: dict[str, Any] | None

    # Python-Enforced Guardrail Counters
    llm_calls_count: int
    search_calls_count: int
    fetch_calls_count: int

    # Latest UI Event Metadata (for clean SSE emission)
    last_step_meta: dict[str, Any] | None
