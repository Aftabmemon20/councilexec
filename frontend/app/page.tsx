"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { consumeSseStream } from "@/lib/sse";
import DeliberationFeed, { Gate2PublishCard } from "@/components/DeliberationFeed";
import TradeoffStepper from "@/components/TradeoffStepper";
import ArtifactCanvas from "@/components/ArtifactCanvas";
import type {
  ActiveNodeInfo,
  ArtifactState,
  DiscussionCard,
  FallbackNotice,
  RunHistoryItem,
  SteerSubmissionPayload,
  StepCard,
  ToolPill,
  TradeoffQuestion,
  UserBadge,
  VerificationState,
} from "@/lib/types";
import {
  extractEvidenceEntries,
  formatDurationMs,
  normalizeTradeoffQuestions,
} from "@/lib/types";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000"
).replace(/\/$/, "");

const DEFAULT_BYOK_MODELS: Record<string, string> = {
  anthropic: "claude-sonnet-4-5",
  openai: "gpt-4o-mini",
  gemini: "gemini-3.5-flash-lite",
  groq: "openai/gpt-oss-120b",
  openrouter: "openrouter/free",
};

const EXAMPLE_PROMPTS = [
  {
    label: "Architecture Spec",
    goal: "Design a $0 AI webhook processor with FastAPI, Render Free, and Neon Postgres",
    constraints: ["$0 free tier only", "Render 512 MB RAM cap", "Neon 100 CU-hr/mo"],
  },
  {
    label: "Tool Comparison",
    goal: "Which is best Cursor or Antigravity for multi-file software engineering?",
    constraints: ["$0 or free tier comparison", "Multi-file agent workflows"],
  },
  {
    label: "Out-of-Scope Test",
    goal: "Write me a romantic love poem about stars and oceans",
    constraints: [],
  },
];

function toolFamilyMatch(callTool: string, resultTool: string): boolean {
  const a = callTool.toLowerCase();
  const b = resultTool.toLowerCase();
  if (a === b) return true;
  if (
    a === "web_search" &&
    (b.includes("tavily") || b.includes("duckduckgo") || b.includes("search"))
  ) {
    return true;
  }
  if (a === "fetch_url" && (b.includes("jina") || b.includes("fetch"))) {
    return true;
  }
  return false;
}

function formatApiError(raw: string): {
  title: string;
  message: string;
  isQuota: boolean;
} {
  let msg = (raw || "").trim();
  if (msg.startsWith("{")) {
    try {
      const parsed = JSON.parse(msg) as { detail?: unknown; message?: unknown };
      if (typeof parsed.detail === "string" && parsed.detail.trim()) {
        msg = parsed.detail.trim();
      } else if (typeof parsed.message === "string" && parsed.message.trim()) {
        msg = parsed.message.trim();
      }
    } catch {
      // Keep original text if not valid JSON
    }
  }
  const lower = msg.toLowerCase();
  const isQuota =
    lower.includes("quota") ||
    lower.includes("x-byok-key") ||
    lower.includes("3/3 runs");
  return {
    title: isQuota ? "Daily Free Quota Reached" : "Request Error",
    message: msg || "An unexpected error occurred.",
    isQuota,
  };
}

function buildFallbackHeadline(nodeName: string, bullets: string[]): string {
  if (bullets.length > 0) return bullets[0];
  switch (nodeName) {
    case "architect_v1":
      return "Drafted initial council proposal.";
    case "anon_critic":
      return "Completed blinded adversarial review.";
    case "research_grounding":
      return "Grounded assumptions with live web evidence.";
    case "architect_rebuttal":
      return "Responded to critic objections and queued tradeoffs.";
    case "neutral_judge":
      return "Synthesized grounded final specification.";
    default:
      return `Completed ${nodeName}.`;
  }
}

export default function CouncilExecStudio() {
  const isProdEnv = process.env.NODE_ENV === "production";

  // Collapsible Composer Controls
  const [controlsOpen, setControlsOpen] = useState(true);
  const [goal, setGoal] = useState("");
  const [constraints, setConstraints] = useState<string[]>([]);
  const [constraintInput, setConstraintInput] = useState("");
  const [archModel, setArchModel] = useState("gemini");
  const [criticModel, setCriticModel] = useState("groq");
  const [judgeModel, setJudgeModel] = useState("openrouter");
  const [readTools, setReadTools] = useState({
    web_search: true,
    fetch_url: true,
    github_read: true,
  });
  const [enableWriteTool, setEnableWriteTool] = useState(true);
  const [githubRepo, setGithubRepo] = useState("");

  // Ephemeral BYOK & Auth (strictly React memory only — NEVER localStorage)
  const [showByok, setShowByok] = useState(false);
  const [byokProvider, setByokProvider] = useState("anthropic");
  const [byokKey, setByokKey] = useState("");
  const [byokModel, setByokModel] = useState(DEFAULT_BYOK_MODELS.anthropic);
  const [githubToken, setGithubToken] = useState("");
  const [authToken, setAuthToken] = useState("");
  const [githubOAuthEnabled, setGithubOAuthEnabled] = useState(false);

  // Server & Auth Header Metadata
  const [health, setHealth] = useState<"checking" | "online" | "offline">("checking");
  const [promptVersion, setPromptVersion] = useState<string | null>(null);
  const [userBadge, setUserBadge] = useState<UserBadge | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [runHistory, setRunHistory] = useState<RunHistoryItem[]>([]);

  // Active Deliberation State
  const [runId, setRunId] = useState<string | null>(null);
  const [runStatus, setRunStatus] = useState<string | null>(null);
  const [failedNode, setFailedNode] = useState<string | null>(null);
  const [isStreaming, setIsStreaming] = useState(false);
  const [activeNode, setActiveNode] = useState<ActiveNodeInfo | null>(null);
  const [fallbacks, setFallbacks] = useState<Record<string, FallbackNotice>>({});
  const [intentInfo, setIntentInfo] = useState<{
    mode: string;
    reason: string;
    refusal_message?: string | null;
  } | null>(null);
  const [steps, setSteps] = useState<StepCard[]>([]);
  const [toolPills, setToolPills] = useState<ToolPill[]>([]);
  const [statusText, setStatusText] = useState("Ready");
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // HITL Gates
  const [steerGate, setSteerGate] = useState<{ questions: TradeoffQuestion[] } | null>(null);
  const [approveGate, setApproveGate] = useState<{
    title: string;
    target: string;
    markdown_chars: number;
  } | null>(null);
  const [approveTitle, setApproveTitle] = useState("");
  const [idemKey, setIdemKey] = useState("");
  const [dryRunMode, setDryRunMode] = useState(true);
  const [isPublishing, setIsPublishing] = useState(false);
  const [publishResult, setPublishResult] = useState<Record<string, unknown> | null>(
    null
  );

  // Right Sticky Artifact Canvas
  const [artifact, setArtifact] = useState<ArtifactState | null>(null);
  const [verification, setVerification] = useState<VerificationState | null>(null);
  const [sharePath, setSharePath] = useState<string | null>(null);
  const [isPublic, setIsPublic] = useState(false);
  const [totals, setTotals] = useState({
    tokens: 0,
    latency_ms: 0,
    llm_calls: 0,
  });

  const abortRef = useRef<AbortController | null>(null);

  const authHeaders = useMemo((): Record<string, string> => {
    const h: Record<string, string> = {};
    if (authToken.trim()) h.Authorization = `Bearer ${authToken.trim()}`;
    return h;
  }, [authToken]);

  const buildByokHeaders = useCallback((): Record<string, string> => {
    const h: Record<string, string> = { ...authHeaders };
    if (byokKey.trim()) {
      h["X-BYOK-Key"] = byokKey.trim();
      h["X-BYOK-Provider"] = byokProvider;
      if (byokModel.trim()) h["X-BYOK-Model"] = byokModel.trim();
    }
    return h;
  }, [authHeaders, byokKey, byokModel, byokProvider]);

  const syncRunUrl = useCallback((id: string | null) => {
    if (typeof window === "undefined") return;
    const url = new URL(window.location.href);
    if (id) url.searchParams.set("run", id);
    else url.searchParams.delete("run");
    window.history.replaceState({}, "", url.toString());
  }, []);

  const fetchRunHistory = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/api/runs`, { headers: authHeaders });
      if (res.ok) {
        setRunHistory((await res.json()) as RunHistoryItem[]);
      }
    } catch {
      // Ignore offline history refresh errors
    }
  }, [authHeaders]);

  const extractToolPillsFromSteps = useCallback((stepList: StepCard[]): ToolPill[] => {
    const research = stepList.find((s) => s.node === "research_grounding");
    if (!research) return [];
    const items = Array.isArray(research.raw_payload.evidence_items)
      ? (research.raw_payload.evidence_items as Array<Record<string, unknown>>)
      : [];
    return items.map((item, idx) => {
      const tool = String(item.tool ?? "tool");
      const results = Array.isArray(item.results) ? item.results : [];
      const urlsFound =
        tool === "jina_fetch"
          ? item.content
            ? 1
            : 0
          : tool === "github_read"
            ? item.url
              ? 1
              : 0
            : results.length;
      return {
        id: `rec_tool_${idx}`,
        tool,
        query_or_url: String(item.query ?? item.url ?? item.repo ?? ""),
        status: "done",
        cache_hit: Boolean(item.cache_hit),
        urls_found: urlsFound,
      };
    });
  }, []);

  const applyRecoveredRun = useCallback(
    (targetRunId: string, d: Record<string, unknown>) => {
      setErrorMsg(null);
      setRunId(targetRunId);
      syncRunUrl(targetRunId);
      setControlsOpen(false);
      setGoal(String(d.goal ?? ""));
      setFallbacks({});

      const rawSteps = Array.isArray(d.steps)
        ? (d.steps as Array<Record<string, unknown>>)
        : [];
      const rebuilt: StepCard[] = rawSteps.map((s) => {
        const node = String(s.node_name ?? "");
        const provider = String(s.provider_used ?? "");
        const model = String(s.model_used ?? "");
        const payload = (s.payload_json ?? {}) as Record<string, unknown>;
        const bullets = Array.isArray(s.summary_bullets)
          ? (s.summary_bullets as string[])
          : [];
        const latencyMs = Number(s.latency_ms ?? 0);
        const tokensIn = Number(s.tokens_in ?? 0);
        const tokensOut = Number(s.tokens_out ?? 0);
        const recoveredCard = payload.discussion_card as DiscussionCard | undefined;
        return {
          step_id: String(s.id ?? ""),
          node,
          round:
            node === "architect_rebuttal" ? 2 : node === "neutral_judge" ? 3 : 1,
          provider,
          model,
          fallback_used: Boolean(payload.fallback_used),
          diversity_degraded: Boolean(d.diversity_degraded && node === "neutral_judge"),
          latency_ms: latencyMs,
          tokens_in: tokensIn,
          tokens_out: tokensOut,
          summary_bullets: bullets,
          discussion_card: recoveredCard ?? {
            agent_role: node,
            status: payload.degraded_error ? "degraded" : "completed",
            headline: buildFallbackHeadline(node, bullets),
            points: bullets,
            provider,
            model,
            tokens_in: tokensIn,
            tokens_out: tokensOut,
            latency_ms: latencyMs,
            fallback_used: Boolean(payload.fallback_used),
            diversity_degraded: Boolean(d.diversity_degraded && node === "neutral_judge"),
          },
          raw_payload: payload,
        };
      });
      setSteps(rebuilt);
      setToolPills(extractToolPillsFromSteps(rebuilt));

      const intentStep = rebuilt.find((s) => s.node === "intent_router");
      if (intentStep) {
        setIntentInfo({
          mode: String(
            intentStep.raw_payload.mode ?? d.intent_mode ?? "architecture_spec"
          ),
          reason: String(intentStep.raw_payload.reason ?? ""),
          refusal_message:
            (intentStep.raw_payload.refusal_message as string | null) ?? null,
        });
      }

      const verifyStep = rebuilt.find((s) => s.node === "deterministic_verify");
      if (verifyStep) {
        const vp = verifyStep.raw_payload;
        setVerification({
          grounding_ratio: Number(vp.grounding_ratio ?? 0),
          verified_urls: Array.isArray(vp.verified_urls)
            ? (vp.verified_urls as string[])
            : [],
          unverified_urls: Array.isArray(vp.unverified_urls)
            ? (vp.unverified_urls as string[])
            : [],
          mermaid_valid: (vp.mermaid_valid as boolean | null) ?? null,
          mermaid_skipped: Boolean(vp.mermaid_skipped),
          mermaid_repair_used: Boolean(vp.mermaid_repair_used),
        });
      } else {
        setVerification(null);
      }

      const rep = d.report as Record<string, unknown> | null;
      const judgeStep = rebuilt.find((s) => s.node === "neutral_judge");
      if (rep) {
        const jp = judgeStep?.raw_payload ?? {};
        const vs = (rep.verification_summary ?? {}) as Record<string, unknown>;
        setArtifact({
          report_id: String(rep.id ?? ""),
          share_token: String(rep.share_token ?? ""),
          mode: String(vs.mode ?? d.intent_mode ?? "architecture_spec"),
          title: String(jp.title ?? d.goal ?? "CouncilExec Specification"),
          executive_verdict: (jp.executive_verdict as string | null) ?? null,
          winner_by_use_case: Array.isArray(jp.winner_by_use_case)
            ? (jp.winner_by_use_case as Array<{
              use_case: string;
              winner: string;
              rationale: string;
            }>)
            : undefined,
          spec_markdown: String(rep.spec_markdown ?? ""),
          mermaid_code: String(rep.mermaid_code ?? "") || null,
          citations: Array.isArray(rep.citations_json)
            ? (rep.citations_json as string[])
            : [],
        });
        setIsPublic(Boolean(rep.is_public));
        setSharePath(rep.share_token ? `/share/${String(rep.share_token)}` : null);
        setPublishResult(
          (rep.external_action_result as Record<string, unknown> | null) ?? null
        );
      } else {
        setArtifact(null);
        setSharePath(null);
        setIsPublic(false);
      }

      const pending = d.pending_hitl as Record<string, unknown> | null;
      setSteerGate(null);
      setApproveGate(null);
      if (pending?.gate === "steer") {
        const qs = normalizeTradeoffQuestions(
          pending.questions ?? pending.unresolved_tradeoffs,
          true
        );
        setSteerGate({ questions: qs });
      } else if (pending?.gate === "approve") {
        const prev = (pending.preview ?? {}) as Record<string, unknown>;
        const t = String(prev.title ?? "CouncilExec Report");
        setApproveGate({
          title: t,
          target: String(prev.target ?? "GitHub Secret Gist"),
          markdown_chars: Number(prev.markdown_chars ?? 0),
        });
        setApproveTitle(t);
        setIdemKey(`idem_${Math.random().toString(36).slice(2, 10)}`);
      }

      const recStatus = String(d.status ?? "");
      setRunStatus(recStatus || null);
      if (d.error_message) {
        const errStr = String(d.error_message);
        setErrorMsg(errStr);
        const m = errStr.match(/^([a-z0-9_]+)\s+\(/i);
        setFailedNode(m ? m[1] : null);
      } else {
        setFailedNode(null);
      }
      setTotals({
        tokens: Number(d.total_tokens ?? 0),
        latency_ms: Number(d.latency_ms ?? 0),
        llm_calls: rebuilt.filter((s) =>
          [
            "intent_router",
            "architect_v1",
            "anon_critic",
            "architect_rebuttal",
            "neutral_judge",
          ].includes(s.node)
        ).length,
      });
      setStatusText(`Restored · ${recStatus}`);
      setHistoryOpen(false);
    },
    [extractToolPillsFromSteps, syncRunUrl]
  );

  const recoverRunById = useCallback(
    async (targetRunId: string) => {
      setErrorMsg(null);
      setStatusText("Restoring checkpoint…");
      const res = await fetch(`${API_BASE}/api/runs/${targetRunId}`, {
        headers: authHeaders,
      });
      if (!res.ok) {
        setErrorMsg(`Unable to load run ${targetRunId}: HTTP ${res.status}`);
        return;
      }
      applyRecoveredRun(targetRunId, (await res.json()) as Record<string, unknown>);
    },
    [applyRecoveredRun, authHeaders]
  );

  useEffect(() => {
    let alive = true;
    fetch("/api/auth/session")
      .then((r) => (r.ok ? r.json() : null))
      .then(
        (
          d: {
            authenticated?: boolean;
            token?: string;
            github_configured?: boolean;
          } | null
        ) => {
          if (!alive || !d) return;
          setGithubOAuthEnabled(Boolean(d.github_configured));
          if (d.authenticated && d.token) {
            setAuthToken(d.token);
          }
        }
      )
      .catch(() => { });
    return () => {
      alive = false;
    };
  }, []);

  useEffect(() => {
    let alive = true;
    fetch(`${API_BASE}/health`)
      .then(async (r) => {
        if (!alive) return;
        setHealth(r.ok ? "online" : "offline");
        if (r.ok) {
          const payload = (await r.json().catch(() => null)) as {
            prompt_version?: string;
          } | null;
          if (payload?.prompt_version) setPromptVersion(payload.prompt_version);
        }
      })
      .catch(() => {
        if (alive) setHealth("offline");
      });

    fetch(`${API_BASE}/api/auth/me`, { headers: authHeaders })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        if (alive && d?.username) setUserBadge(d as UserBadge);
        else if (alive) setUserBadge(null);
      })
      .catch(() => {
        if (alive) setUserBadge(null);
      });

    if (typeof window !== "undefined") {
      const initialRun = new URLSearchParams(window.location.search).get("run");
      if (initialRun) {
        fetch(`${API_BASE}/api/runs/${initialRun}`, { headers: authHeaders })
          .then(async (r) => {
            if (!alive || !r.ok) return;
            applyRecoveredRun(initialRun, (await r.json()) as Record<string, unknown>);
          })
          .catch(() => { });
      }
    }

    return () => {
      alive = false;
      abortRef.current?.abort();
    };
  }, [applyRecoveredRun, authHeaders]);

  function handleByokProviderChange(nextProvider: string) {
    setByokProvider(nextProvider);
    setByokModel(DEFAULT_BYOK_MODELS[nextProvider] ?? "");
  }

  function handleByokKeyChange(nextKey: string) {
    setByokKey(nextKey);
    const trimmed = nextKey.trim();
    if (!trimmed) return;
    if (trimmed.startsWith("AIza") || trimmed.startsWith("AQ.")) {
      if (byokProvider !== "gemini") {
        setByokProvider("gemini");
        setByokModel(DEFAULT_BYOK_MODELS.gemini);
      }
    } else if (trimmed.startsWith("gsk_")) {
      if (byokProvider !== "groq") {
        setByokProvider("groq");
        setByokModel(DEFAULT_BYOK_MODELS.groq);
      }
    } else if (trimmed.startsWith("sk-or-")) {
      if (byokProvider !== "openrouter") {
        setByokProvider("openrouter");
        setByokModel(DEFAULT_BYOK_MODELS.openrouter);
      }
    } else if (trimmed.startsWith("sk-ant-")) {
      if (byokProvider !== "anthropic") {
        setByokProvider("anthropic");
        setByokModel(DEFAULT_BYOK_MODELS.anthropic);
      }
    } else if (trimmed.startsWith("sk-") && byokProvider !== "openai") {
      setByokProvider("openai");
      setByokModel(DEFAULT_BYOK_MODELS.openai);
    }
    if (errorMsg && formatApiError(errorMsg).isQuota) {
      setErrorMsg(null);
    }
  }

  function addConstraintTag() {
    const trimmed = constraintInput.trim().slice(0, 120);
    if (trimmed && constraints.length < 8 && !constraints.includes(trimmed)) {
      setConstraints((prev) => [...prev, trimmed]);
    }
    setConstraintInput("");
  }

  async function handleDevSignIn() {
    try {
      const res = await fetch(
        `${API_BASE}/api/auth/dev-token?username=council_builder`,
        { method: "POST" }
      );
      if (res.ok) {
        const d = (await res.json()) as { access_token: string };
        setAuthToken(d.access_token);
      }
    } catch {
      // Ignore if dev-token disabled in jwt prod mode
    }
  }

  async function handleSignOut() {
    await fetch("/api/auth/logout", { method: "POST" }).catch(() => { });
    setAuthToken("");
    setUserBadge(null);
  }

  function handleSseFrame(frame: { event: string; data: Record<string, unknown> }) {
    const { event, data } = frame;

    if (event === "run_started") {
      if (data.prompt_version) setPromptVersion(String(data.prompt_version));
      setRunStatus("running");
      setFailedNode(null);
      setStatusText(
        data.resumed_gate ? "Resuming council…" : "Classifying intent…"
      );
    } else if (event === "intent_classified") {
      const mode = String(data.mode ?? "architecture_spec");
      setIntentInfo({
        mode,
        reason: String(data.reason ?? ""),
        refusal_message: (data.refusal_message as string | null) ?? null,
      });
      setStatusText(
        mode === "out_of_scope"
          ? "Declined · Out of scope"
          : `Intent · ${mode.replaceAll("_", " ")}`
      );
    } else if (event === "node_started") {
      const actionLabel = String(
        data.action_label ?? `Running ${String(data.role ?? data.node)}…`
      );
      setActiveNode({
        node: String(data.node ?? ""),
        agent_role: String(data.agent_role ?? data.node ?? ""),
        role: String(data.role ?? data.node ?? ""),
        target_provider: String(data.target_provider ?? ""),
        target_model: String(data.target_model ?? ""),
        action_label: actionLabel,
        startedAt: Date.now(),
      });
      setStatusText(actionLabel);
    } else if (event === "tool_call") {
      setToolPills((prev) => [
        ...prev,
        {
          id: `tp_${Date.now()}_${prev.length}`,
          tool: String(data.tool ?? "tool"),
          query_or_url: String(data.query_or_url ?? ""),
          status: "running",
        },
      ]);
    } else if (event === "tool_result") {
      const resultTool = String(data.tool ?? "tool");
      setToolPills((prev) => {
        const copy = [...prev];
        let matchedIdx = copy.findIndex(
          (item) =>
            item.status === "running" && toolFamilyMatch(item.tool, resultTool)
        );
        if (matchedIdx < 0) {
          matchedIdx = copy.findIndex((item) => item.status === "running");
        }
        if (matchedIdx >= 0) {
          copy[matchedIdx] = {
            ...copy[matchedIdx],
            tool: resultTool,
            status: "done",
            cache_hit: Boolean(data.cache_hit),
            urls_found: Number(data.urls_found ?? 0),
            latency_ms: Number(data.latency_ms ?? 0),
          };
        }
        return copy;
      });
    } else if (event === "provider_fallback") {
      const nodeKey = String(data.node ?? "");
      setFallbacks((prev) => ({
        ...prev,
        [nodeKey]: {
          node: nodeKey,
          from_target: String(data.from_target ?? ""),
          to_target: String(data.to_target ?? ""),
          reason: String(data.reason ?? "Provider failover activated"),
          diversity_degraded: Boolean(data.diversity_degraded),
        },
      }));
    } else if (event === "node_completed") {
      setActiveNode(null);
      const cardData = data.discussion_card as DiscussionCard | undefined;
      const stepStatus =
        (data.status as StepCard["status"] | undefined) ?? cardData?.status;
      const cardFailedNode =
        (data.failed_node as string | null | undefined) ??
        cardData?.failed_node ??
        null;
      const stepCard: StepCard = {
        step_id: String(data.step_id ?? ""),
        node: String(data.node ?? ""),
        agent_role: String(data.agent_role ?? cardData?.agent_role ?? ""),
        status: stepStatus,
        failed_node: cardFailedNode,
        display_title:
          (data.display_title as string | null | undefined) ??
          cardData?.display_title ??
          null,
        round: Number(data.round ?? 0),
        provider: String(data.provider ?? ""),
        model: String(data.model ?? ""),
        fallback_used: Boolean(data.fallback_used || cardData?.fallback_used),
        fallback_reason: cardData?.fallback_reason ?? null,
        diversity_degraded: Boolean(
          data.diversity_degraded || cardData?.diversity_degraded
        ),
        latency_ms: Number(data.latency_ms ?? 0),
        tokens_in: Number(data.tokens_in ?? 0),
        tokens_out: Number(data.tokens_out ?? 0),
        summary_bullets: Array.isArray(data.summary_bullets)
          ? (data.summary_bullets as string[])
          : cardData?.points ?? [],
        discussion_card: cardData,
        raw_payload: (data.raw_payload ?? {}) as Record<string, unknown>,
      };
      if (stepStatus === "failed") {
        setRunStatus("failed");
        if (cardFailedNode) setFailedNode(cardFailedNode);
      }
      if (stepCard.node === "hitl_steer") {
        setSteps((prev) =>
          prev.some((s) => s.node === "hitl_steer")
            ? prev.map((s) => (s.node === "hitl_steer" ? stepCard : s))
            : [...prev, stepCard]
        );
      } else {
        setSteps((prev) => [...prev, stepCard]);
      }
    } else if (event === "hitl_required") {
      setActiveNode(null);
      const gate = String(data.gate ?? "steer");
      const p = (data.payload ?? {}) as Record<string, unknown>;
      if (gate === "steer") {
        const qs = normalizeTradeoffQuestions(
          p.questions ?? p.unresolved_tradeoffs,
          true
        );
        setSteerGate({ questions: qs });
        setStatusText("Paused · Gate 1 Steer");
      } else {
        const prev = (p.preview ?? {}) as Record<string, unknown>;
        const title = String(prev.title ?? "CouncilExec Report");
        setApproveGate({
          title,
          target: String(prev.target ?? "GitHub Secret Gist"),
          markdown_chars: Number(prev.markdown_chars ?? 0),
        });
        setApproveTitle(title);
        setIdemKey(`idem_${Math.random().toString(36).slice(2, 10)}`);
        setStatusText("Paused · Gate 2 Approve");
      }
    } else if (event === "verification_result") {
      setVerification({
        grounding_ratio: Number(data.grounding_ratio ?? 0),
        verified_urls: Array.isArray(data.verified_urls)
          ? (data.verified_urls as string[])
          : [],
        unverified_urls: Array.isArray(data.unverified_urls)
          ? (data.unverified_urls as string[])
          : [],
        mermaid_valid: (data.mermaid_valid as boolean | null) ?? null,
        mermaid_skipped: Boolean(data.mermaid_skipped),
        mermaid_repair_used: Boolean(data.mermaid_repair_used),
      });
    } else if (event === "artifact_ready") {
      const nextArtifact: ArtifactState = {
        report_id: (data.report_id as string | null) ?? null,
        share_token: (data.share_token as string | null) ?? null,
        mode: String(data.mode ?? "architecture_spec"),
        title: String(data.title ?? "CouncilExec Report"),
        executive_verdict: (data.executive_verdict as string | null) ?? null,
        winner_by_use_case: Array.isArray(data.winner_by_use_case)
          ? (data.winner_by_use_case as Array<{
            use_case: string;
            winner: string;
            rationale: string;
          }>)
          : undefined,
        spec_markdown: String(data.spec_markdown ?? ""),
        mermaid_code: (data.mermaid_code as string | null) ?? null,
        citations: Array.isArray(data.citations) ? (data.citations as string[]) : [],
      };
      setArtifact(nextArtifact);
      if (nextArtifact.share_token) setSharePath(`/share/${nextArtifact.share_token}`);
    } else if (event === "run_completed") {
      setActiveNode(null);
      const st = String(data.status ?? "completed");
      setRunStatus(st);
      if (data.failed_node) setFailedNode(String(data.failed_node));
      setTotals({
        tokens: Number(data.total_tokens ?? 0),
        latency_ms: Number(data.total_latency_ms ?? 0),
        llm_calls: Number(data.llm_calls_count ?? 0),
      });
      setStatusText(
        st === "rejected_out_of_scope"
          ? "Completed · Out-of-scope"
          : st === "failed"
            ? "Halted"
            : st === "degraded"
              ? "Completed · Degraded"
              : "Completed"
      );
    } else if (event === "run_error") {
      const crashedNode = activeNode?.node || null;
      setActiveNode(null);
      setRunStatus("failed");
      if (crashedNode) setFailedNode((prev) => prev || crashedNode);
      setErrorMsg(
        `${String(data.code ?? "Error")}: ${String(data.message ?? "Stream failed")}`
      );
      setStatusText("Halted");
    }
  }

  async function handleLaunch(e: React.FormEvent) {
    e.preventDefault();
    if (isStreaming) return;
    setErrorMsg(null);
    setRunStatus("queued");
    setFailedNode(null);
    setIsStreaming(true);
    setControlsOpen(false);
    setSteps([]);
    setToolPills([]);
    setFallbacks({});
    setIntentInfo(null);
    setSteerGate(null);
    setApproveGate(null);
    setPublishResult(null);
    setArtifact(null);
    setVerification(null);
    setSharePath(null);
    setIsPublic(false);
    setTotals({ tokens: 0, latency_ms: 0, llm_calls: 0 });
    setStatusText("Creating run…");

    const enabledTools = [
      ...(readTools.web_search ? ["web_search"] : []),
      ...(readTools.fetch_url ? ["fetch_url"] : []),
      ...(readTools.github_read ? ["github_read"] : []),
      ...(enableWriteTool ? ["github_write"] : []),
    ];

    try {
      const res = await fetch(`${API_BASE}/api/runs`, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...buildByokHeaders() },
        body: JSON.stringify({
          goal: goal.trim(),
          constraints,
          models: {
            architect: archModel,
            critic: criticModel,
            judge: byokKey.trim() ? byokProvider : judgeModel,
          },
          enabled_tools: enabledTools,
          github_repo: githubRepo.trim() || null,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const ticket = (await res.json()) as { run_id: string };
      setRunId(ticket.run_id);
      syncRunUrl(ticket.run_id);

      const ctrl = new AbortController();
      abortRef.current = ctrl;
      await consumeSseStream(
        `${API_BASE}/api/runs/${ticket.run_id}/stream`,
        handleSseFrame,
        {
          method: "GET",
          headers: buildByokHeaders(),
          signal: ctrl.signal,
        }
      );
      void fetchRunHistory();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
      setStatusText("Failed");
      setControlsOpen(true);
    } finally {
      setIsStreaming(false);
      setActiveNode(null);
    }
  }

  async function handleSubmitSteer(steerPayload: SteerSubmissionPayload) {
    if (!runId || isStreaming) return;
    const previousSteerGate = steerGate;
    let receivedServerFrame = false;
    setErrorMsg(null);
    setIsStreaming(true);
    setSteerGate(null);
    setStatusText("Resuming Neutral Judge…");

    const optimisticBullets = steerPayload.answers.map((a) => {
      const topic = a.topic || a.question_id;
      const decision =
        a.decision || a.selected_option || a.custom_note || "Balanced default (skipped)";
      return `${topic} -> ${decision}`;
    });
    const optimisticStepId = `local-hitl-steer-${Date.now()}`;
    const optimisticCard: StepCard = {
      step_id: optimisticStepId,
      node: "hitl_steer",
      agent_role: "steer",
      status: "completed",
      display_title: "Human Steering Applied",
      round: 2,
      provider: "",
      model: "",
      latency_ms: 0,
      tokens_in: 0,
      tokens_out: 0,
      summary_bullets: optimisticBullets,
      raw_payload: {
        answers: steerPayload.answers,
        steering_text: steerPayload.steering_text,
      },
    };
    setSteps((prev) => [
      ...prev.filter((s) => s.node !== "hitl_steer"),
      optimisticCard,
    ]);

    try {
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      await consumeSseStream(
        `${API_BASE}/api/runs/${runId}/steer`,
        (frame) => {
          receivedServerFrame = true;
          handleSseFrame(frame);
        },
        {
          method: "POST",
          body: {
            answers: steerPayload.answers,
            steering_text: steerPayload.steering_text,
          },
          headers: buildByokHeaders(),
          signal: ctrl.signal,
        }
      );
      void fetchRunHistory();
    } catch (err) {
      if (!receivedServerFrame && previousSteerGate) {
        setSteerGate(previousSteerGate);
        setSteps((prev) => prev.filter((s) => s.step_id !== optimisticStepId));
      }
      setErrorMsg(err instanceof Error ? err.message : String(err));
      setStatusText("Resume failed");
    } finally {
      setIsStreaming(false);
      setActiveNode(null);
    }
  }

  async function handleGate2(action: "approve" | "reject") {
    if (!runId || isPublishing) return;
    setErrorMsg(null);
    setIsPublishing(true);
    try {
      const headers: Record<string, string> = {
        ...authHeaders,
        "Content-Type": "application/json",
        "X-Idempotency-Key": idemKey,
      };
      if (!dryRunMode && githubToken.trim()) {
        headers["X-User-GitHub-Token"] = githubToken.trim();
      }
      const res = await fetch(`${API_BASE}/api/runs/${runId}/approve`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          action,
          edited_title: approveTitle.trim() || approveGate?.title,
          dry_run: dryRunMode,
        }),
      });
      if (!res.ok) throw new Error(await res.text());
      const data = (await res.json()) as Record<string, unknown>;
      setPublishResult(data);
      setStatusText(
        data.idempotent_replay ? "Completed · Idempotent Replay" : "Completed"
      );
      void fetchRunHistory();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setIsPublishing(false);
    }
  }

  async function handleToggleShare() {
    if (!artifact?.report_id) return;
    const res = await fetch(
      `${API_BASE}/api/reports/${artifact.report_id}/share`,
      {
        method: "PATCH",
        headers: { ...authHeaders, "Content-Type": "application/json" },
        body: JSON.stringify({ is_public: !isPublic }),
      }
    );
    if (res.ok) {
      const d = (await res.json()) as { is_public: boolean; share_path: string };
      setIsPublic(Boolean(d.is_public));
      setSharePath(String(d.share_path));
    }
  }

  const evidenceEntries = useMemo(() => extractEvidenceEntries(steps), [steps]);
  const effectiveJudgeProvider = byokKey.trim() ? byokProvider : judgeModel;

  const [showIdleConstraints, setShowIdleConstraints] = useState(false);
  const [promptExpanded, setPromptExpanded] = useState(false);

  const gate2Ref = useRef<HTMLDivElement | null>(null);

  function handleNewRun() {
    abortRef.current?.abort();
    setRunId(null);
    syncRunUrl(null);
    setRunStatus(null);
    setFailedNode(null);
    setIsStreaming(false);
    setActiveNode(null);
    setFallbacks({});
    setIntentInfo(null);
    setSteps([]);
    setToolPills([]);
    setSteerGate(null);
    setApproveGate(null);
    setPublishResult(null);
    setArtifact(null);
    setVerification(null);
    setSharePath(null);
    setIsPublic(false);
    setErrorMsg(null);
    setTotals({ tokens: 0, latency_ms: 0, llm_calls: 0 });
    setStatusText("Ready");
    setControlsOpen(true);
    setPromptExpanded(false);
  }

  function handleRetryCheckpoint() {
    if (!runId) return;
    void recoverRunById(runId);
  }

  const activeJudgeFallback =
    Boolean(fallbacks["neutral_judge"]) || Object.keys(fallbacks).length > 0;
  const activeRunTitle =
    artifact?.title ||
    (goal.trim() ? goal.trim() : null);

  const spotlightNodeLabel = activeNode
    ? activeNode.node === "architect_v1"
      ? "ARCHITECT · DRAFTING PROPOSAL"
      : activeNode.node === "anon_critic"
        ? "BLINDED CRITIC · STRESS-TESTING"
        : activeNode.node === "research_grounding"
          ? "PARALLEL GROUNDING · VERIFYING CLAIMS"
          : activeNode.node === "architect_rebuttal"
            ? "ARCHITECT · REBUTTAL & TRADEOFFS"
            : activeNode.node === "neutral_judge"
              ? "NEUTRAL JUDGE · SYNTHESIZING"
              : activeNode.node === "deterministic_verify"
                ? "PYTHON VERIFIER · AUDITING"
                : activeNode.node.toUpperCase()
    : statusText.toUpperCase();

  const latestStepBullets = useMemo(() => {
    for (let idx = steps.length - 1; idx >= 0; idx -= 1) {
      if (steps[idx].summary_bullets.length > 0) {
        return {
          title: steps[idx].display_title || steps[idx].node,
          bullets: steps[idx].summary_bullets.slice(0, 4),
        };
      }
    }
    return null;
  }, [steps]);

  const canFocusPublishGist = Boolean(approveGate || artifact);

  return (
    <div
      className={
        runId
          ? "min-h-screen lg:h-screen lg:overflow-hidden flex flex-col p-4 gap-4"
          : "min-h-screen flex flex-col p-4 gap-4"
      }
    >
      {/* 1. UNIFIED FLOATING TOP HEADER CAPSULE */}
      <header className="relative z-40 shrink-0 w-full max-w-[1440px] mx-auto h-[50px] floating-frost rounded-full px-5 flex items-center justify-between gap-3">
        {/* Left: Brand, Active Run Title & Health Dot */}
        <div className="flex items-center gap-2.5 min-w-0">
          <button
            type="button"
            onClick={handleNewRun}
            className="flex items-center gap-2 shrink-0 cursor-pointer"
          >
            <span className="w-6 h-6 rounded-full bg-[#FAFAFA] text-[#06070B] flex items-center justify-center font-mono text-[10.5px] font-bold">
              CE
            </span>
            <span className="text-[13px] font-semibold tracking-tight text-[#FAFAFA]">
              CouncilExec
            </span>
          </button>

          {runId && activeRunTitle && (
            <>
              <span className="text-[#71717A] shrink-0">/</span>
              <span className="text-xs text-[#A1A1AA] truncate max-w-[240px] sm:max-w-[320px]">
                {activeRunTitle}
              </span>
            </>
          )}

          <span
            title={
              health === "online"
                ? `API Online${promptVersion ? ` · Prompt v${promptVersion}` : ""}`
                : health === "checking"
                  ? "Checking backend health"
                  : "API Offline"
            }
            className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-full bg-white/[0.04] border border-white/[0.08] font-mono text-[10px] text-[#71717A] shrink-0"
          >
            <span
              className={`w-1.5 h-1.5 rounded-full ${health === "online"
                ? "bg-sem-emerald"
                : health === "checking"
                  ? "bg-zinc-500 animate-pulse"
                  : "bg-rose-500"
                }`}
            />
            <span className="hidden md:inline">
              {health === "online"
                ? "Online"
                : health === "checking"
                  ? "Checking"
                  : "Offline"}
            </span>
          </span>
        </div>

        {/* Center (xl+ when run is active): 3 Tinted Provider Pills */}
        {runId && (
          <div className="hidden xl:flex items-center gap-1.5 shrink-0">
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-sem-indigo/10 border border-sem-indigo/25 font-mono text-[10.5px] text-indigo-200 capitalize">
              <span className="w-1.5 h-1.5 rounded-full bg-sem-indigo" />
              {archModel} · Architect
            </span>
            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-sem-amber/10 border border-sem-amber/25 font-mono text-[10.5px] text-amber-200 capitalize">
              <span className="w-1.5 h-1.5 rounded-full bg-sem-amber" />
              {criticModel} · Critic
            </span>
            <span
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full font-mono text-[10.5px] capitalize border ${activeJudgeFallback
                ? "bg-sem-amber/15 border-sem-amber/40 text-amber-200"
                : "bg-sem-violet/10 border-sem-violet/25 text-purple-200"
                }`}
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${activeJudgeFallback ? "bg-sem-amber" : "bg-sem-violet"
                  }`}
              />
              {effectiveJudgeProvider} · Judge
              {activeJudgeFallback ? " (Failover)" : ""}
            </span>
          </div>
        )}

        {/* Right: Rounded-Full Ghost Pills & Publish Gist CTA */}
        <div className="flex items-center gap-1.5 shrink-0">
          {runId && (
            <button
              type="button"
              onClick={handleNewRun}
              className="px-3 py-1.5 rounded-full bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.08] text-[11.5px] font-medium text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
            >
              New Run
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              setHistoryOpen(true);
              void fetchRunHistory();
            }}
            className="px-3 py-1.5 rounded-full bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.08] text-[11.5px] font-medium text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
          >
            History
          </button>

          <button
            type="button"
            onClick={() => setShowByok(true)}
            className={`px-3 py-1.5 rounded-full border text-[11.5px] font-medium transition-colors cursor-pointer ${byokKey.trim()
              ? "bg-sem-indigo/15 border-sem-indigo/40 text-indigo-200"
              : "bg-white/[0.04] hover:bg-white/[0.09] border-white/[0.08] text-[#A1A1AA] hover:text-[#FAFAFA]"
              }`}
          >
            API Keys
          </button>

          {userBadge && (!userBadge.is_dev_fallback || !isProdEnv) ? (
            <div className="hidden sm:flex items-center gap-1.5 pl-1.5 border-l border-white/[0.08]">
              <span className="font-mono text-[10.5px] text-[#A1A1AA]">
                @{userBadge.username}
              </span>
              {!isProdEnv &&
                userBadge.auth_mode === "dev" &&
                userBadge.is_dev_fallback && (
                  githubOAuthEnabled ? (
                    <a
                      href="/api/auth/github"
                      className="px-2.5 py-1 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-[11px] font-medium text-[#FAFAFA] transition-colors"
                    >
                      Sign in with GitHub
                    </a>
                  ) : (
                    <button
                      type="button"
                      onClick={() => void handleDevSignIn()}
                      className="px-2.5 py-1 rounded-full bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.08] font-mono text-[10.5px] text-[#A1A1AA] hover:text-[#FAFAFA] cursor-pointer"
                    >
                      Use JWT
                    </button>
                  )
                )}
              <button
                type="button"
                onClick={() => void handleSignOut()}
                className="px-2.5 py-1 rounded-full bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.08] text-[11px] text-[#71717A] hover:text-[#FAFAFA] transition-colors cursor-pointer"
              >
                Sign Out
              </button>
            </div>
          ) : githubOAuthEnabled || isProdEnv ? (
            <a
              href="/api/auth/github"
              className="px-3 py-1.5 rounded-full bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#06070B] text-[11.5px] font-semibold transition-colors"
            >
              Sign in with GitHub
            </a>
          ) : (
            <button
              type="button"
              onClick={() => void handleDevSignIn()}
              className="px-3 py-1.5 rounded-full bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-[11.5px] font-medium text-[#FAFAFA] transition-colors cursor-pointer"
            >
              Sign In
            </button>
          )}

          {runId && (
            <button
              type="button"
              disabled={!canFocusPublishGist}
              onClick={() => {
                if (approveGate) {
                  gate2Ref.current?.scrollIntoView({
                    behavior: "smooth",
                    block: "center",
                  });
                } else if (artifact?.report_id) {
                  void handleToggleShare();
                }
              }}
              className={`px-3.5 py-1.5 rounded-full text-[11.5px] font-semibold transition-colors ${canFocusPublishGist
                ? "bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#06070B] cursor-pointer"
                : "bg-white/[0.06] text-[#71717A] border border-white/[0.06] cursor-not-allowed"
                }`}
            >
              Publish Gist
            </button>
          )}
        </div>
      </header>

      {/* RUN HISTORY SLIDE-OVER DRAWER */}
      <AnimatePresence>
        {historyOpen && (
          <>
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setHistoryOpen(false)}
              className="fixed inset-0 z-40 bg-black/60 backdrop-blur-[2px]"
            />
            <motion.aside
              initial={{ x: "100%" }}
              animate={{ x: 0 }}
              exit={{ x: "100%" }}
              transition={{ type: "spring", stiffness: 360, damping: 34 }}
              className="fixed inset-y-3 right-3 z-50 w-full max-w-md floating-frost rounded-2xl flex flex-col overflow-hidden"
            >
              <div className="px-5 py-4 border-b border-white/[0.08] flex items-center justify-between">
                <div>
                  <h2 className="text-sm font-semibold text-[#FAFAFA]">
                    Run History
                  </h2>
                  <p className="text-[11px] text-[#71717A]">
                    Zero-token checkpoint recovery from Neon Postgres
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => setHistoryOpen(false)}
                  className="px-3 py-1 rounded-full bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs text-[#A1A1AA] hover:text-[#FAFAFA] cursor-pointer"
                >
                  Close
                </button>
              </div>

              <div className="flex-1 overflow-y-auto p-4 space-y-2">
                {runHistory.length === 0 ? (
                  <p className="text-xs text-[#71717A] py-8 text-center">
                    No saved runs found yet.
                  </p>
                ) : (
                  runHistory.map((item) => {
                    const isCurrent = item.run_id === runId;
                    return (
                      <button
                        key={item.run_id}
                        type="button"
                        onClick={() => void recoverRunById(item.run_id)}
                        className={`w-full text-left p-3.5 rounded-xl border transition-colors cursor-pointer space-y-1.5 ${isCurrent
                          ? "bg-sem-indigo/10 border-sem-indigo/40"
                          : "bg-white/[0.02] border-white/[0.07] hover:border-white/[0.16]"
                          }`}
                      >
                        <div className="flex items-center justify-between gap-2 font-mono text-[10px]">
                          <span className="px-2 py-0.5 rounded-full bg-white/[0.05] border border-white/[0.08] uppercase text-[#A1A1AA]">
                            {item.status}
                          </span>
                          <span className="text-[#71717A] tabular-nums">
                            {item.total_tokens} tok ·{" "}
                            {formatDurationMs(item.latency_ms)}
                          </span>
                        </div>
                        <p className="text-xs text-[#FAFAFA] line-clamp-2 leading-relaxed">
                          {item.goal}
                        </p>
                      </button>
                    );
                  })
                )}
              </div>
            </motion.aside>
          </>
        )}
      </AnimatePresence>

      {/* API KEYS / BYOK & MODEL SEATS MODAL */}
      <AnimatePresence>
        {showByok && (
          <>
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              onClick={() => setShowByok(false)}
              className="fixed inset-0 z-40 bg-black/65 backdrop-blur-[2px]"
            />
            <motion.div
              initial={{ opacity: 0, scale: 0.96, y: 10 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.96, y: 10 }}
              transition={{ duration: 0.18 }}
              className="fixed inset-0 z-50 flex items-center justify-center p-4 pointer-events-none"
            >
              <div className="pointer-events-auto floating-frost rounded-2xl max-w-lg w-full p-6 space-y-5">
                <div className="flex items-center justify-between gap-3">
                  <div>
                    <h2 className="text-sm font-semibold text-[#FAFAFA]">
                      API Keys &amp; Council Seat Configuration
                    </h2>
                    <p className="text-[11px] text-[#71717A]">
                      Keys remain strictly in React memory and are never persisted.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      if (byokKey.trim() && errorMsg && formatApiError(errorMsg).isQuota) {
                        setErrorMsg(null);
                      }
                      setShowByok(false);
                    }}
                    className="px-3 py-1 rounded-full bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-xs text-[#A1A1AA] hover:text-[#FAFAFA] cursor-pointer"
                  >
                    Done
                  </button>
                </div>

                {/* 3-Company Seat Selection */}
                <div className="grid grid-cols-3 gap-2.5">
                  <label className="space-y-1">
                    <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-[#71717A]">
                      <span className="w-1.5 h-1.5 rounded-full bg-sem-indigo" />
                      Architect
                    </span>
                    <select
                      value={archModel}
                      onChange={(e) => setArchModel(e.target.value)}
                      className="w-full rounded-xl bg-canvas-base/80 border border-white/[0.1] px-2.5 py-2 font-mono text-[11px] text-[#FAFAFA] focus:outline-none"
                    >
                      <option value="gemini">gemini</option>
                      <option value="groq">groq</option>
                      <option value="openrouter">openrouter</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-[#71717A]">
                      <span className="w-1.5 h-1.5 rounded-full bg-sem-amber" />
                      Critic
                    </span>
                    <select
                      value={criticModel}
                      onChange={(e) => setCriticModel(e.target.value)}
                      className="w-full rounded-xl bg-canvas-base/80 border border-white/[0.1] px-2.5 py-2 font-mono text-[11px] text-[#FAFAFA] focus:outline-none"
                    >
                      <option value="groq">groq</option>
                      <option value="gemini">gemini</option>
                      <option value="openrouter">openrouter</option>
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-wider text-[#71717A]">
                      <span className="w-1.5 h-1.5 rounded-full bg-sem-violet" />
                      Judge
                    </span>
                    <select
                      value={judgeModel}
                      onChange={(e) => setJudgeModel(e.target.value)}
                      className="w-full rounded-xl bg-canvas-base/80 border border-white/[0.1] px-2.5 py-2 font-mono text-[11px] text-[#FAFAFA] focus:outline-none"
                    >
                      <option value="openrouter">openrouter</option>
                      <option value="gemini">gemini</option>
                      <option value="groq">groq</option>
                    </select>
                  </label>
                </div>

                {/* Ephemeral BYOK Inputs */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-xs">
                  <select
                    value={byokProvider}
                    onChange={(e) => handleByokProviderChange(e.target.value)}
                    className="bg-canvas-base/80 border border-white/[0.1] rounded-xl px-3 py-2 font-mono text-[11px] text-[#FAFAFA]"
                  >
                    <option value="anthropic">Anthropic</option>
                    <option value="openai">OpenAI</option>
                    <option value="gemini">Google Gemini</option>
                    <option value="groq">Groq</option>
                    <option value="openrouter">OpenRouter</option>
                  </select>
                  <input
                    type="text"
                    value={byokModel}
                    onChange={(e) => setByokModel(e.target.value)}
                    placeholder="Model ID"
                    className="bg-canvas-base/80 border border-white/[0.1] rounded-xl px-3 py-2 font-mono text-[11px] text-[#FAFAFA]"
                  />
                  <input
                    type="password"
                    value={byokKey}
                    onChange={(e) => handleByokKeyChange(e.target.value)}
                    placeholder="X-BYOK-Key (memory only)"
                    className="bg-canvas-base/80 border border-white/[0.1] rounded-xl px-3 py-2 font-mono text-[11px] text-[#FAFAFA]"
                  />
                  <input
                    type="password"
                    value={githubToken}
                    onChange={(e) => setGithubToken(e.target.value)}
                    placeholder="Optional X-User-GitHub-Token"
                    className="bg-canvas-base/80 border border-white/[0.1] rounded-xl px-3 py-2 font-mono text-[11px] text-[#FAFAFA]"
                  />
                </div>

                {/* Repo Context & github_read */}
                <div className="flex flex-wrap items-center gap-3 pt-1">
                  <input
                    type="text"
                    value={githubRepo}
                    onChange={(e) => setGithubRepo(e.target.value)}
                    placeholder="Optional owner/repo context…"
                    className="flex-1 min-w-[200px] rounded-xl bg-canvas-base/80 border border-white/[0.1] px-3 py-2 font-mono text-[11px] text-[#FAFAFA] placeholder:text-[#71717A]"
                  />
                  <label className="inline-flex items-center gap-1.5 font-mono text-[11px] text-[#A1A1AA] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={readTools.github_read}
                      onChange={(e) =>
                        setReadTools((prev) => ({
                          ...prev,
                          github_read: e.target.checked,
                        }))
                      }
                      className="accent-sem-indigo"
                    />
                    github_read
                  </label>
                </div>
              </div>
            </motion.div>
          </>
        )}
      </AnimatePresence>

      {/* 2. IDLE / NEW RUN VIEW (NO ACTIVE RUN) */}
      {!runId ? (
        <main className="max-w-[680px] mx-auto pt-[11vh] pb-16 space-y-6">
          <h1 className="text-[26px] font-semibold tracking-[-0.025em] leading-[1.2] text-center text-[#FAFAFA] max-w-[540px] mx-auto">
            Stress-test technical architecture with 3 competing AI models.
          </h1>

          <motion.form
            layoutId="council-composer"
            onSubmit={handleLaunch}
            className="floating-frost rounded-2xl p-4 space-y-3"
          >
            <textarea
              rows={3}
              value={goal}
              onChange={(e) => setGoal(e.target.value)}
              placeholder="Describe a system design goal, scaling constraint, or architectural tradeoff..."
              className="w-full resize-none bg-transparent border-0 focus:outline-none p-1 text-[14px] text-[#FAFAFA] placeholder:text-[#71717A] leading-relaxed"
            />

            {/* Inline Expandable Constraint Chips & Input */}
            <AnimatePresence initial={false}>
              {(showIdleConstraints || constraints.length > 0) && (
                <motion.div
                  initial={{ opacity: 0, height: 0 }}
                  animate={{ opacity: 1, height: "auto" }}
                  exit={{ opacity: 0, height: 0 }}
                  className="overflow-hidden pt-2 border-t border-white/[0.07] space-y-2"
                >
                  <div className="flex flex-wrap items-center gap-1.5">
                    {constraints.map((c) => (
                      <span
                        key={c}
                        className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-white/[0.06] border border-white/[0.08] font-mono text-[11px] text-[#D4D4D8]"
                      >
                        {c}
                        <button
                          type="button"
                          onClick={() =>
                            setConstraints((prev) =>
                              prev.filter((item) => item !== c)
                            )
                          }
                          className="text-[#71717A] hover:text-rose-400 cursor-pointer"
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                  {showIdleConstraints && (
                    <div className="flex items-center gap-2">
                      <input
                        type="text"
                        value={constraintInput}
                        onChange={(e) => setConstraintInput(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            addConstraintTag();
                          }
                        }}
                        placeholder="Add constraint (e.g. $0/mo, Render 512MB)…"
                        className="flex-1 rounded-xl bg-canvas-base/70 border border-white/[0.09] focus:border-sem-indigo/50 focus:outline-none px-3 py-1.5 text-xs text-[#FAFAFA] placeholder:text-[#71717A]"
                      />
                      <button
                        type="button"
                        onClick={addConstraintTag}
                        className="px-3 py-1.5 rounded-xl bg-white/[0.06] hover:bg-white/[0.1] border border-white/[0.08] font-mono text-xs text-[#FAFAFA] cursor-pointer"
                      >
                        +
                      </button>
                    </div>
                  )}
                </motion.div>
              )}
            </AnimatePresence>

            {/* Bottom Toolbar */}
            <div className="pt-2 flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => setShowIdleConstraints((p) => !p)}
                  className={`px-3 py-1.5 rounded-full font-mono text-[11px] border transition-colors cursor-pointer ${showIdleConstraints || constraints.length > 0
                    ? "bg-white/[0.09] border-white/[0.18] text-[#FAFAFA]"
                    : "bg-white/[0.03] hover:bg-white/[0.07] border-white/[0.08] text-[#A1A1AA]"
                    }`}
                >
                  + Constraints
                  {constraints.length > 0 ? ` (${constraints.length})` : ""}
                </button>

                <button
                  type="button"
                  onClick={() =>
                    setReadTools((prev) => {
                      const next = !(prev.web_search && prev.fetch_url);
                      return { ...prev, web_search: next, fetch_url: next };
                    })
                  }
                  className={`px-3 py-1.5 rounded-full font-mono text-[11px] border transition-colors cursor-pointer ${readTools.web_search || readTools.fetch_url
                    ? "bg-sem-cyan/15 border-sem-cyan/40 text-sem-cyan"
                    : "bg-white/[0.03] hover:bg-white/[0.07] border-white/[0.08] text-[#A1A1AA]"
                    }`}
                >
                  Web Grounding
                </button>

                <button
                  type="button"
                  onClick={() => setEnableWriteTool((p) => !p)}
                  className={`px-3 py-1.5 rounded-full font-mono text-[11px] border transition-colors cursor-pointer ${enableWriteTool
                    ? "bg-sem-amber/15 border-sem-amber/40 text-amber-200"
                    : "bg-white/[0.03] hover:bg-white/[0.07] border-white/[0.08] text-[#A1A1AA]"
                    }`}
                >
                  GitHub Gist
                </button>
              </div>

              <button
                type="submit"
                disabled={
                  isStreaming ||
                  health !== "online" ||
                  goal.trim().length < 5 ||
                  goal.trim().length > 1000
                }
                className="px-5 py-2 rounded-full text-xs font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] disabled:bg-white/[0.08] disabled:text-[#71717A] text-[#06070B] transition-colors cursor-pointer shrink-0 shadow-[0_8px_24px_-8px_rgba(255,255,255,0.35)]"
              >
                {isStreaming ? "Starting…" : "Start Council ↵"}
              </button>
            </div>
          </motion.form>

          {errorMsg && (() => {
            const err = formatApiError(errorMsg);
            return (
              <div
                role="alert"
                className={`floating-frost rounded-2xl px-4 py-3.5 flex items-start justify-between gap-3 border ${
                  err.isQuota
                    ? "border-sem-amber/35 bg-sem-amber/[0.06]"
                    : "border-rose-500/35 bg-rose-500/[0.06]"
                }`}
              >
                <div className="flex items-start gap-3 min-w-0">
                  <span
                    className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${
                      err.isQuota ? "bg-sem-amber" : "bg-rose-400"
                    }`}
                  />
                  <div className="space-y-1 min-w-0">
                    <div className="text-xs font-semibold text-[#FAFAFA]">
                      {err.title}
                    </div>
                    <p className="text-[12.5px] text-[#D4D4D8] leading-relaxed">
                      {err.message}
                    </p>
                  </div>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  {err.isQuota && (
                    <button
                      type="button"
                      onClick={() => setShowByok(true)}
                      className="px-3 py-1.5 rounded-full text-[11px] font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#06070B] transition-colors cursor-pointer"
                    >
                      Add API Key
                    </button>
                  )}
                  <button
                    type="button"
                    aria-label="Dismiss error"
                    onClick={() => setErrorMsg(null)}
                    className="px-2 py-1 rounded-full text-xs text-[#71717A] hover:text-[#FAFAFA] transition-colors cursor-pointer"
                  >
                    ×
                  </button>
                </div>
              </div>
            );
          })()}

          {/* 3 Quiet Clickable Example Prompt Chips */}
          <div className="flex flex-wrap items-center justify-center gap-2">
            {EXAMPLE_PROMPTS.map((ex) => (
              <button
                key={ex.label}
                type="button"
                onClick={() => {
                  setGoal(ex.goal);
                  setConstraints(ex.constraints);
                }}
                className="px-3.5 py-1.5 rounded-full bg-white/[0.03] hover:bg-white/[0.07] border border-white/[0.08] text-[11.5px] text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
              >
                {ex.label}
              </button>
            ))}
          </div>
        </main>
      ) : (
        /* 3. ACTIVE / PAUSED / COMPLETED WORKSPACE */
        <main className="w-full max-w-[1440px] mx-auto flex-1 min-h-0 grid grid-cols-1 lg:grid-cols-[440px_1fr] gap-6 lg:overflow-hidden">
          {/* A) LEFT COLUMN — FLOATING GLASSY AGENT DOCK */}
          <aside className="floating-frost rounded-2xl p-5 space-y-4 min-h-0 lg:h-full lg:overflow-y-auto scrollbar-thin">
            {/* Top Prompt Summary Block */}
            <motion.div
              layoutId="council-composer"
              className="rounded-xl bg-white/[0.03] border border-white/[0.07] p-3.5 space-y-2.5"
            >
              {controlsOpen ? (
                <form onSubmit={handleLaunch} className="space-y-2.5">
                  <textarea
                    rows={3}
                    value={goal}
                    onChange={(e) => setGoal(e.target.value)}
                    className="w-full rounded-lg bg-canvas-base/80 border border-white/[0.1] p-2.5 text-xs text-[#FAFAFA] focus:outline-none"
                  />
                  <div className="flex items-center justify-end gap-2">
                    <button
                      type="button"
                      onClick={() => setControlsOpen(false)}
                      className="px-3 py-1 rounded-full text-[11px] text-[#A1A1AA] hover:text-[#FAFAFA] cursor-pointer"
                    >
                      Cancel
                    </button>
                    <button
                      type="submit"
                      disabled={isStreaming || goal.trim().length < 5}
                      className="px-3.5 py-1 rounded-full text-[11px] font-semibold bg-[#FAFAFA] text-[#06070B] cursor-pointer"
                    >
                      Re-Run
                    </button>
                  </div>
                </form>
              ) : (
                <>
                  <div className="flex items-start justify-between gap-2">
                    <p
                      onClick={() => setPromptExpanded((p) => !p)}
                      title="Click to expand/collapse prompt"
                      className={`text-[13px] font-medium text-[#FAFAFA] leading-snug cursor-pointer ${promptExpanded ? "" : "line-clamp-2"
                        }`}
                    >
                      {goal}
                    </p>
                    <button
                      type="button"
                      onClick={() => setControlsOpen(true)}
                      className="shrink-0 px-2.5 py-0.5 rounded-full bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.08] text-[10.5px] font-mono text-[#A1A1AA] hover:text-[#FAFAFA] cursor-pointer"
                    >
                      Edit
                    </button>
                  </div>

                  {constraints.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {constraints.map((c) => (
                        <span
                          key={c}
                          className="px-2 py-0.5 rounded-full font-mono text-[10px] bg-sem-emerald/10 border border-sem-emerald/25 text-emerald-200"
                        >
                          {c}
                        </span>
                      ))}
                    </div>
                  )}
                </>
              )}
            </motion.div>

            {errorMsg && (() => {
              const err = formatApiError(errorMsg);
              return (
                <div
                  role="alert"
                  className={`rounded-xl px-3.5 py-2.5 flex items-start justify-between gap-2.5 border ${
                    err.isQuota
                      ? "border-sem-amber/35 bg-sem-amber/[0.06]"
                      : "border-rose-500/35 bg-rose-500/[0.06]"
                  }`}
                >
                  <div className="space-y-0.5 min-w-0">
                    <div className="text-[11.5px] font-semibold text-[#FAFAFA]">
                      {err.title}
                    </div>
                    <p className="text-[11.5px] text-[#D4D4D8] leading-relaxed">
                      {err.message}
                    </p>
                  </div>
                  {err.isQuota && (
                    <button
                      type="button"
                      onClick={() => setShowByok(true)}
                      className="shrink-0 px-2.5 py-1 rounded-full text-[10.5px] font-semibold bg-[#FAFAFA] text-[#06070B] cursor-pointer"
                    >
                      Add Key
                    </button>
                  )}
                </div>
              );
            })()}

            {/* Vertical Collapsible Step Timeline */}
            <DeliberationFeed
              steps={steps}
              activeNode={activeNode}
              toolPills={toolPills}
              intentInfo={intentInfo}
              steerGate={steerGate}
              steerRunId={runId}
              onSubmitSteer={(payload) => void handleSubmitSteer(payload)}
              isStreaming={isStreaming}
              approveGate={approveGate}
              publishResult={publishResult}
              fallbacks={fallbacks}
              verification={verification}
            />
          </aside>

          {/* B) RIGHT COLUMN — PRESENTATION STAGE */}
          <section className="flex-1 flex flex-col items-center gap-5 min-w-0 min-h-0 lg:h-full lg:overflow-y-auto scrollbar-thin pb-12">
            {/* Phase 2: Paused at Gate 1 Decision Theater */}
            {steerGate ? (
              <TradeoffStepper
                key={runId || "gate1"}
                questions={steerGate.questions}
                isStreaming={isStreaming}
                onSubmit={(payload) => void handleSubmitSteer(payload)}
              />
            ) : (
              <>
                {/* Phase 3: Paused at Gate 2 External Publish Preview */}
                {approveGate && (
                  <div ref={gate2Ref} className="w-full flex justify-center">
                    <Gate2PublishCard
                      approveGate={approveGate}
                      approveTitle={approveTitle}
                      onApproveTitleChange={setApproveTitle}
                      dryRunMode={dryRunMode}
                      onDryRunChange={setDryRunMode}
                      githubToken={githubToken}
                      onGithubTokenChange={setGithubToken}
                      idemKey={idemKey}
                      onApproveGate={(action) => void handleGate2(action)}
                      isPublishing={isPublishing}
                      publishResult={publishResult}
                    />
                  </div>
                )}

                {/* Phase 4 (Halted) or Phase 5 (Report Ready) */}
                {artifact || runStatus === "failed" || failedNode ? (
                  <ArtifactCanvas
                    artifact={artifact}
                    verification={verification}
                    evidenceEntries={evidenceEntries}
                    steps={steps}
                    totals={totals}
                    isPublic={isPublic}
                    sharePath={sharePath}
                    onToggleShare={() => void handleToggleShare()}
                    runStatus={runStatus}
                    failedNode={failedNode}
                    errorDetail={errorMsg}
                    isStreaming={isStreaming}
                    onRetryCheckpoint={handleRetryCheckpoint}
                  />
                ) : (
                  /* Phase 1: Running Live Agent Spotlight */
                  <motion.div
                    initial={{ opacity: 0, y: 12 }}
                    animate={{ opacity: 1, y: 0 }}
                    className="floating-frost rounded-2xl max-w-[680px] w-full p-8 prism-active space-y-5"
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="flex items-center gap-2.5">
                        <span className="w-2 h-2 rounded-full bg-sem-cyan animate-pulse" />
                        <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-sem-cyan font-semibold">
                          ✦ {spotlightNodeLabel}
                        </span>
                      </div>
                      {activeNode?.target_model && (
                        <span className="px-2.5 py-0.5 rounded-full font-mono text-[10.5px] bg-white/[0.05] border border-white/[0.08] text-[#A1A1AA]">
                          {activeNode.target_model}
                        </span>
                      )}
                    </div>

                    <div className="space-y-2">
                      <h2 className="text-[20px] font-semibold tracking-tight text-[#FAFAFA]">
                        {activeNode?.action_label ||
                          "Council deliberation in progress…"}
                      </h2>
                      <p className="text-[13.5px] text-[#A1A1AA] leading-relaxed">
                        {latestStepBullets
                          ? `Latest completed stage: ${latestStepBullets.title}`
                          : "Initializing multi-provider deliberation and checkpointing state to Neon Postgres."}
                      </p>
                    </div>

                    {latestStepBullets && (
                      <ul className="space-y-2 pt-2 border-t border-white/[0.08] text-[13px] text-[#D4D4D8]">
                        {latestStepBullets.bullets.map((b, idx) => (
                          <li key={idx} className="flex items-start gap-2.5">
                            <span className="text-sem-indigo mt-1">•</span>
                            <span className="leading-relaxed">{b}</span>
                          </li>
                        ))}
                      </ul>
                    )}

                    <div className="relative h-1 rounded-full bg-white/[0.06] overflow-hidden">
                      <div className="absolute inset-y-0 w-1/3 bg-gradient-to-r from-transparent via-sem-cyan/70 to-transparent animate-shimmer-line" />
                    </div>
                  </motion.div>
                )}
              </>
            )}
          </section>
        </main>
      )}
    </div>
  );
}
