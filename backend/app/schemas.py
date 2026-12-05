"""
Strict Pydantic v2 schemas for all REST contracts and mode-aware LLM JSON outputs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal
from pydantic import BaseModel, Field, field_validator, model_validator


# ---------------------------------------------------------------------
# 1. REST API Request & Response Schemas
# ---------------------------------------------------------------------

class ModelSelection(BaseModel):
    architect: str = Field(default="gemini")
    critic: str = Field(default="groq")
    judge: str = Field(default="openrouter")


class CreateRunRequest(BaseModel):
    goal: str = Field(..., min_length=5, max_length=1000)
    constraints: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list,
        max_length=8,
    )
    models: ModelSelection = Field(default_factory=ModelSelection)
    enabled_tools: list[str] = Field(
        default_factory=lambda: ["web_search", "fetch_url", "github_read", "github_write"]
    )
    github_repo: str | None = Field(
        default=None,
        description="Optional public owner/repo for GitHub Read grounding",
    )

    @field_validator("goal", mode="before")
    @classmethod
    def _strip_goal(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("constraints", mode="before")
    @classmethod
    def _strip_constraints(cls, v: Any) -> Any:
        if isinstance(v, list):
            return [item.strip() for item in v if isinstance(item, str) and item.strip()]
        return v


class CreateRunResponse(BaseModel):
    run_id: str
    thread_id: str
    status: str


class SteerAnswer(BaseModel):
    """Single structured Gate 1 answer selected or customized by the human operator."""

    question_id: str = Field(..., min_length=1, max_length=32)
    topic: str | None = Field(default=None, max_length=120)
    question: str = Field(default="", max_length=500)
    selected_option: str | None = Field(default=None, max_length=240)
    custom_note: str | None = Field(default=None, max_length=1000)

    @field_validator("question_id", "topic", "selected_option", "custom_note", mode="before")
    @classmethod
    def _clean_opt_text(cls, v: Any) -> Any:
        if isinstance(v, str):
            stripped = v.strip()
            return stripped if stripped else None
        return v

    @field_validator("question", mode="before")
    @classmethod
    def _clean_question_str(cls, v: Any) -> str:
        return v.strip() if isinstance(v, str) else ""


class SteerRequest(BaseModel):
    """Human steering decisions submitted at HITL Gate 1 (structured wizard or legacy text)."""

    answers: list[SteerAnswer] = Field(default_factory=list, max_length=6)
    steering_text: str | None = Field(default=None, max_length=4000)
    decisions: str | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def _ensure_non_empty_steering(self) -> "SteerRequest":
        text = (self.steering_text or self.decisions or "").strip()
        if not self.answers and len(text) < 2:
            raise ValueError(
                "Provide structured 'answers' or steering text with at least 2 characters."
            )
        return self

    def to_resume_payload(self) -> dict[str, Any]:
        """Build canonical Command(resume=...) payload for hitl_steer_node."""
        answers_dicts = [a.model_dump() for a in self.answers]
        summary = (self.steering_text or self.decisions or "").strip()
        if answers_dicts and not summary:
            summary, _, _ = format_human_steering({"answers": answers_dicts}, None)
        return {
            "answers": answers_dicts,
            "steering_text": summary or "Proceed with balanced defaults",
        }


class ApproveRequest(BaseModel):
    """Human decision submitted at HITL Gate 2."""

    action: Literal["approve", "reject"]
    edited_title: str | None = None
    dry_run: bool = Field(
        default=False,
        description="If true, runs full idempotent approval gate without requiring a GitHub PAT",
    )


class ShareToggleRequest(BaseModel):
    is_public: bool


class RunStepOut(BaseModel):
    id: str
    node_name: str
    provider_used: str
    model_used: str
    payload_json: dict[str, Any]
    summary_bullets: list[str] = Field(default_factory=list)
    tokens_in: int
    tokens_out: int
    latency_ms: int
    created_at: datetime


class ReportOut(BaseModel):
    id: str
    run_id: str
    share_token: str
    is_public: bool
    spec_markdown: str
    mermaid_code: str
    citations_json: list[str]
    verification_summary: dict[str, Any]
    external_action_result: dict[str, Any] | None = None
    created_at: datetime


class RunSummaryOut(BaseModel):
    run_id: str
    thread_id: str
    goal: str
    status: str
    total_tokens: int
    latency_ms: int
    created_at: datetime


class RunDetailResponse(BaseModel):
    run_id: str
    thread_id: str
    goal: str
    status: str
    intent_mode: str | None = None
    diversity_degraded: bool = False
    config_json: dict[str, Any]
    total_tokens: int
    latency_ms: int
    error_message: str | None = None
    created_at: datetime
    steps: list[RunStepOut] = Field(default_factory=list)
    report: ReportOut | None = None
    pending_hitl: dict[str, Any] | None = None


# ---------------------------------------------------------------------
# 2. Intent Classification Schema (Node 0: intent_router)
# ---------------------------------------------------------------------

IntentMode = Literal["architecture_spec", "technical_comparison", "out_of_scope"]


class IntentDecision(BaseModel):
    """Fast structured intent classification before launching council debate."""

    mode: IntentMode
    reason: str = Field(..., min_length=4, max_length=350)
    refusal_message: str | None = Field(default=None, max_length=500)


# ---------------------------------------------------------------------
# 3. Mode-Aware LLM Structured JSON Schemas
# ---------------------------------------------------------------------

class KeyChoice(BaseModel):
    choice: str = Field(..., min_length=2)
    reason: str = Field(..., min_length=4)


class DraftPlan(BaseModel):
    """Node 1 (Round 1 - architecture_spec): Architect Draft Plan v1."""

    summary: str = Field(..., min_length=10, max_length=700)
    architecture_steps: list[str] = Field(..., min_length=2, max_length=8)
    key_choices: list[KeyChoice] = Field(..., min_length=1, max_length=6)
    assumptions_to_verify: list[str] = Field(default_factory=list, max_length=6)


class ComparisonOption(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    pros: list[str] = Field(..., min_length=1, max_length=6)
    cons: list[str] = Field(..., min_length=1, max_length=6)
    best_for: str = Field(..., min_length=3, max_length=250)


class ComparisonDraft(BaseModel):
    """Node 1 (Round 1 - technical_comparison): Architect Comparison Draft v1."""

    summary: str = Field(..., min_length=10, max_length=700)
    options: list[ComparisonOption] = Field(..., min_length=2, max_length=6)
    evaluation_criteria: list[str] = Field(..., min_length=2, max_length=8)
    initial_verdict: str = Field(..., min_length=10, max_length=500)
    assumptions_to_verify: list[str] = Field(default_factory=list, max_length=6)


class CriticReview(BaseModel):
    """Node 2 (Round 1 - Both Modes): Anonymized Adversarial Critic."""

    flaws: list[str] = Field(..., min_length=1, max_length=6)
    missing_constraints: list[str] = Field(default_factory=list, max_length=5)
    claims_to_search: list[str] = Field(default_factory=list, max_length=3)
    tradeoff_questions: list[str] = Field(..., min_length=1, max_length=4)


class TradeoffOption(BaseModel):
    """Concrete architectural/technical option for an unresolved Gate 1 tradeoff."""

    label: str = Field(..., min_length=2, max_length=140)
    rationale: str = Field(..., min_length=4, max_length=320)


class TradeoffQuestion(BaseModel):
    """Structured HITL Gate 1 question with 2-3 clickable choices (or [] for legacy checkpoints)."""

    id: str = Field(..., min_length=1, max_length=32)
    topic: str = Field(..., min_length=2, max_length=80)
    question: str = Field(..., min_length=4, max_length=400)
    options: list[TradeoffOption] = Field(default_factory=list, max_length=3)
    recommended_index: int | None = Field(default=None)

    @model_validator(mode="after")
    def _clamp_recommended_index(self) -> "TradeoffQuestion":
        if self.recommended_index is not None:
            if not (0 <= self.recommended_index < len(self.options)):
                self.recommended_index = None
        return self


def normalize_tradeoff_questions(
    raw_items: Any,
    *,
    fallback_default: bool = False,
    limit: int | None = None,
) -> list[TradeoffQuestion]:
    """Convert structured dicts OR legacy `list[str]` checkpoints into `TradeoffQuestion` objects."""
    if not isinstance(raw_items, list):
        raw_items = []

    items = raw_items[:limit] if limit is not None else raw_items
    normalized: list[TradeoffQuestion] = []

    for idx, item in enumerate(items):
        qid_default = f"q{idx + 1}"
        topic_default = f"Tradeoff {idx + 1}"
        if isinstance(item, TradeoffQuestion):
            normalized.append(item)
            continue
        if isinstance(item, str):
            text = item.strip()
            if not text:
                continue
            if len(text) < 4:
                text = f"Resolve tradeoff: {text}"
            normalized.append(
                TradeoffQuestion(
                    id=qid_default,
                    topic=topic_default,
                    question=text[:400],
                    options=[],
                    recommended_index=None,
                )
            )
            continue
        if isinstance(item, dict):
            raw_opts = item.get("options")
            clean_opts: list[TradeoffOption] = []
            if isinstance(raw_opts, list):
                for opt in raw_opts[:3]:
                    if isinstance(opt, TradeoffOption):
                        clean_opts.append(opt)
                    elif isinstance(opt, dict):
                        label = str(opt.get("label") or "").strip()
                        rationale = str(opt.get("rationale") or label or "").strip()
                        if len(label) >= 2 and len(rationale) >= 4:
                            clean_opts.append(
                                TradeoffOption(label=label[:140], rationale=rationale[:320])
                            )
                    elif isinstance(opt, str) and opt.strip():
                        s = opt.strip()
                        if len(s) >= 2:
                            clean_opts.append(
                                TradeoffOption(
                                    label=s[:140],
                                    rationale=(s if len(s) >= 4 else f"Select {s}")[:320],
                                )
                            )

            rec_raw = item.get("recommended_index")
            rec_idx: int | None = None
            if isinstance(rec_raw, bool):
                rec_idx = None
            elif isinstance(rec_raw, int):
                rec_idx = rec_raw
            elif isinstance(rec_raw, str) and rec_raw.strip().isdigit():
                rec_idx = int(rec_raw.strip())

            q_text = str(item.get("question") or "").strip()
            if not q_text:
                continue
            if len(q_text) < 4:
                q_text = f"Resolve tradeoff: {q_text}"

            raw_id = str(item.get("id") or qid_default).strip() or qid_default
            raw_topic = str(item.get("topic") or topic_default).strip() or topic_default
            if len(raw_topic) < 2:
                raw_topic = topic_default

            normalized.append(
                TradeoffQuestion(
                    id=raw_id[:32],
                    topic=raw_topic[:80],
                    question=q_text[:400],
                    options=clean_opts,
                    recommended_index=rec_idx,
                )
            )

    if not normalized and fallback_default:
        normalized.append(
            TradeoffQuestion(
                id="q1",
                topic="Tradeoff 1",
                question="Confirm preferred tradeoff direction.",
                options=[],
                recommended_index=None,
            )
        )
    return normalized


def format_human_steering(
    decision_payload: Any,
    questions: list[dict[str, Any]] | None = None,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """
    Format structured Gate 1 answers (or legacy string/steering_text) into:
      (human_decisions_text, normalized_answers, concise_bullets)
    """
    if isinstance(decision_payload, str):
        text = decision_payload.strip() or "Proceed with balanced defaults"
        return text, [], [text]

    q_by_id: dict[str, dict[str, Any]] = {}
    q_list = list(questions or [])
    for q in q_list:
        if isinstance(q, dict) and q.get("id"):
            q_by_id[str(q["id"]).strip().lower()] = q

    if isinstance(decision_payload, dict):
        raw_answers = decision_payload.get("answers")
        steering_text = str(
            decision_payload.get("steering_text") or decision_payload.get("decisions") or ""
        ).strip()

        if isinstance(raw_answers, list) and raw_answers:
            lines: list[str] = []
            bullets: list[str] = []
            norm_answers: list[dict[str, Any]] = []

            for idx, item in enumerate(raw_answers):
                if not isinstance(item, dict):
                    continue
                raw_qid = str(item.get("question_id") or f"q{idx + 1}").strip() or f"q{idx + 1}"
                q_meta = q_by_id.get(raw_qid.lower()) or (
                    q_list[idx] if idx < len(q_list) and isinstance(q_list[idx], dict) else {}
                )
                topic = str(
                    item.get("topic") or q_meta.get("topic") or f"Tradeoff {idx + 1}"
                ).strip()
                question_text = str(item.get("question") or q_meta.get("question") or "").strip()
                selected = str(item.get("selected_option") or "").strip() or None
                note = str(item.get("custom_note") or "").strip() or None

                if selected and note:
                    decision_val = f"{selected} — {note}"
                elif selected:
                    decision_val = selected
                elif note:
                    decision_val = note
                else:
                    decision_val = "Balanced default (skipped)"

                qid_upper = raw_qid.upper()
                lines.append(f"{qid_upper} -> {decision_val} [{topic}]")
                bullets.append(f"{topic} -> {decision_val}")
                norm_answers.append(
                    {
                        "question_id": raw_qid,
                        "topic": topic,
                        "question": question_text,
                        "selected_option": selected,
                        "custom_note": note,
                        "decision": decision_val,
                    }
                )

            if lines:
                return "\n".join(lines), norm_answers, bullets

        if steering_text:
            return steering_text, [], [steering_text]

    fallback = str(decision_payload).strip() if decision_payload else "Proceed with balanced defaults"
    return fallback, [], [fallback]


class _TradeoffSchemaMixin(BaseModel):
    """Shared validator normalizing legacy `list[str]` and structured `TradeoffQuestion` items."""

    unresolved_tradeoffs: list[TradeoffQuestion] = Field(..., min_length=1, max_length=3)

    @field_validator("unresolved_tradeoffs", mode="before")
    @classmethod
    def _coerce_unresolved_tradeoffs(cls, v: Any) -> Any:
        if not isinstance(v, list):
            return v
        # For pure legacy string lists (up to 4 in old prompts), cap to 3 cleanly so old payloads never fail.
        cap = 3 if (len(v) > 3 and all(isinstance(item, str) for item in v)) else None
        return normalize_tradeoff_questions(v, fallback_default=False, limit=cap)


class RevisedPlan(_TradeoffSchemaMixin):
    """Node 4 (Round 2 - architecture_spec): Architect Rebuttal & Plan v2."""

    accepted_fixes: list[str] = Field(default_factory=list, max_length=6)
    rebuttals: list[str] = Field(default_factory=list, max_length=5)
    updated_steps: list[str] = Field(..., min_length=2, max_length=8)


class RevisedComparison(_TradeoffSchemaMixin):
    """Node 4 (Round 2 - technical_comparison): Architect Rebuttal & Comparison v2."""

    accepted_fixes: list[str] = Field(default_factory=list, max_length=6)
    rebuttals: list[str] = Field(default_factory=list, max_length=5)
    updated_verdict: str = Field(..., min_length=10, max_length=600)
    updated_criteria_notes: list[str] = Field(..., min_length=2, max_length=8)


class FinalSpec(BaseModel):
    """Node 6 (architecture_spec): 3rd-Company Neutral Judge Final Spec + Mermaid."""

    title: str = Field(..., min_length=4, max_length=140)
    spec_markdown: str = Field(..., min_length=40)
    mermaid_code: str = Field(..., min_length=15)
    citations: list[str] = Field(default_factory=list)


class WinnerByUseCase(BaseModel):
    use_case: str = Field(..., min_length=2, max_length=180)
    winner: str = Field(..., min_length=1, max_length=120)
    rationale: str = Field(..., min_length=4, max_length=350)


class FinalComparison(BaseModel):
    """Node 6 (technical_comparison): 3rd-Company Neutral Judge Final Comparison."""

    title: str = Field(..., min_length=4, max_length=140)
    executive_verdict: str = Field(..., min_length=15, max_length=800)
    spec_markdown: str = Field(..., min_length=40)
    winner_by_use_case: list[WinnerByUseCase] = Field(..., min_length=1, max_length=6)
    mermaid_code: str | None = Field(default=None)
    citations: list[str] = Field(default_factory=list)


class MermaidRepair(BaseModel):
    """Targeted repair schema updating ONLY mermaid_code."""

    mermaid_code: str = Field(..., min_length=15)
