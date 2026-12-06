"use client";

import React, { useMemo, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import type {
  ActiveNodeInfo,
  FallbackNotice,
  SteerSubmissionPayload,
  StepCard,
  ToolPill,
  TradeoffQuestion,
  VerificationState,
} from "@/lib/types";
import { formatDurationMs, getDomain } from "@/lib/types";

interface DeliberationFeedProps {
  steps: StepCard[];
  activeNode: ActiveNodeInfo | null;
  toolPills: ToolPill[];
  intentInfo: {
    mode: string;
    reason: string;
    refusal_message?: string | null;
  } | null;
  steerGate: { questions: TradeoffQuestion[] } | null;
  steerRunId?: string | null;
  onSubmitSteer?: (payload: SteerSubmissionPayload) => void;
  isStreaming: boolean;
  approveGate: {
    title: string;
    target: string;
    markdown_chars: number;
  } | null;
  publishResult: Record<string, unknown> | null;
  fallbacks?: Record<string, FallbackNotice>;
  verification?: VerificationState | null;
}

export interface Gate2PublishCardProps {
  approveGate: {
    title: string;
    target: string;
    markdown_chars: number;
  };
  approveTitle: string;
  onApproveTitleChange: (val: string) => void;
  dryRunMode: boolean;
  onDryRunChange: (val: boolean) => void;
  githubToken: string;
  onGithubTokenChange: (val: string) => void;
  idemKey: string;
  onApproveGate: (action: "approve" | "reject") => void;
  isPublishing: boolean;
  publishResult: Record<string, unknown> | null;
}

export function Gate2PublishCard({
  approveGate,
  approveTitle,
  onApproveTitleChange,
  dryRunMode,
  onDryRunChange,
  githubToken,
  onGithubTokenChange,
  idemKey,
  onApproveGate,
  isPublishing,
  publishResult,
}: Gate2PublishCardProps) {
  const resultUrl = publishResult?.url ? String(publishResult.url) : null;
  const resultStatus = publishResult?.status ? String(publishResult.status) : null;
  const isReplay = Boolean(publishResult?.idempotent_replay);

  return (
    <motion.section
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={{ type: "spring", stiffness: 320, damping: 28 }}
      className={`floating-frost rounded-2xl max-w-[760px] w-full p-6 space-y-4 ${publishResult ? "border-sem-emerald/35" : "border-sem-amber/35 animate-amber-pulse"
        }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span
            className={`w-2 h-2 rounded-full ${publishResult ? "bg-sem-emerald" : "bg-sem-amber animate-pulse"
              }`}
          />
          <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-[#FAFAFA] font-medium">
            {publishResult
              ? "GATE 2 · EXTERNAL PUBLISH RESOLVED"
              : "GATE 2 · APPROVE EXTERNAL GIST PUBLISH"}
          </span>
        </div>

        <span className="px-2.5 py-0.5 rounded-full font-mono text-[10.5px] bg-white/[0.05] border border-white/[0.08] text-[#A1A1AA]">
          X-Idempotency-Key: {idemKey || "pending"}
        </span>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
        <div className="space-y-1">
          <label className="block font-mono text-[10.5px] uppercase tracking-wider text-[#71717A]">
            Target · {approveGate.target} ({approveGate.markdown_chars.toLocaleString()} chars)
          </label>
          <input
            type="text"
            value={approveTitle}
            onChange={(e) => onApproveTitleChange(e.target.value)}
            disabled={Boolean(publishResult)}
            placeholder="Gist Title"
            className="w-full rounded-xl bg-canvas-base/70 border border-white/[0.1] focus:border-sem-indigo/60 focus:outline-none px-3.5 py-2 text-xs text-[#FAFAFA] disabled:opacity-60"
          />
        </div>

        <div className="space-y-1">
          <label className="block font-mono text-[10.5px] uppercase tracking-wider text-[#71717A]">
            GitHub Token (Memory Only · Required for Live Gist)
          </label>
          <input
            type="password"
            value={githubToken}
            onChange={(e) => onGithubTokenChange(e.target.value)}
            disabled={dryRunMode || Boolean(publishResult)}
            placeholder={
              dryRunMode
                ? "Disabled in Dry Run mode"
                : "ghp_... (X-User-GitHub-Token)"
            }
            className="w-full rounded-xl bg-canvas-base/70 border border-white/[0.1] focus:border-sem-indigo/60 focus:outline-none px-3.5 py-2 font-mono text-xs text-[#FAFAFA] disabled:opacity-50"
          />
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 pt-1">
        <label className="inline-flex items-center gap-2 text-xs text-[#A1A1AA] cursor-pointer">
          <input
            type="checkbox"
            checked={dryRunMode}
            onChange={(e) => onDryRunChange(e.target.checked)}
            disabled={Boolean(publishResult)}
            className="accent-sem-indigo"
          />
          <span className="font-mono text-[11px]">
            Dry Run (simulate without writing to GitHub)
          </span>
        </label>

        {!publishResult && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={isPublishing}
              onClick={() => onApproveGate("reject")}
              className="px-4 py-2 rounded-full text-xs font-medium bg-white/[0.04] hover:bg-white/[0.09] border border-white/[0.1] text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
            >
              Keep Local
            </button>
            <button
              type="button"
              disabled={isPublishing}
              onClick={() => onApproveGate("approve")}
              className="px-5 py-2 rounded-full text-xs font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] disabled:bg-zinc-800 disabled:text-zinc-500 text-[#06070B] transition-colors cursor-pointer"
            >
              {isPublishing ? "Publishing…" : "Approve & Publish"}
            </button>
          </div>
        )}
      </div>

      {publishResult && (
        <div className="rounded-xl bg-canvas-base/70 border border-white/[0.08] p-3.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-2">
            <span className="font-mono text-sem-emerald uppercase text-[11px]">
              {resultStatus || "completed"}
            </span>
            {isReplay && (
              <span className="px-2 py-0.5 rounded-full font-mono text-[10px] bg-sem-cyan/15 border border-sem-cyan/30 text-sem-cyan">
                Idempotent Replay
              </span>
            )}
          </div>
          {resultUrl && (
            <a
              href={resultUrl}
              target="_blank"
              rel="noreferrer"
              className="font-mono text-[11px] text-sem-cyan hover:underline break-all"
            >
              {resultUrl} ↗
            </a>
          )}
        </div>
      )}
    </motion.section>
  );
}

function RawPayloadToggle({ payload }: { payload: Record<string, unknown> }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="pt-2 border-t border-white/[0.06]">
      <button
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          setOpen((p) => !p);
        }}
        className="font-mono text-[10.5px] text-[#71717A] hover:text-[#FAFAFA] transition-colors cursor-pointer"
      >
        {open ? "▾ Hide raw payload" : "▸ Raw payload"}
      </button>
      {open && (
        <pre className="mt-2 p-3 rounded-lg bg-canvas-base/80 border border-white/[0.08] font-mono text-[11px] text-[#A1A1AA] overflow-x-auto max-h-56 leading-relaxed">
          {JSON.stringify(payload, null, 2)}
        </pre>
      )}
    </div>
  );
}

const NODE_META: Record<
  string,
  {
    title: string;
    activeVerb: string;
    dotClass: string;
  }
> = {
  architect_v1: {
    title: "Architect Proposal (R1)",
    activeVerb: "ARCHITECT · DRAFTING PROPOSAL...",
    dotClass: "bg-sem-indigo",
  },
  anon_critic: {
    title: "Blinded Critic (R1)",
    activeVerb: "BLINDED CRITIC · STRESS-TESTING...",
    dotClass: "bg-sem-amber",
  },
  research_grounding: {
    title: "Parallel Grounding",
    activeVerb: "WEB GROUNDING · VERIFYING CLAIMS...",
    dotClass: "bg-sem-cyan",
  },
  architect_rebuttal: {
    title: "Architect Rebuttal (R2)",
    activeVerb: "ARCHITECT · REBUTTAL & TRADEOFFS...",
    dotClass: "bg-sem-indigo",
  },
  hitl_steer: {
    title: "Gate 1 · Steering",
    activeVerb: "GATE 1 · APPLYING STEERING...",
    dotClass: "bg-sem-emerald",
  },
  neutral_judge: {
    title: "Neutral Judge",
    activeVerb: "NEUTRAL JUDGE · SYNTHESIZING...",
    dotClass: "bg-sem-violet",
  },
  deterministic_verify: {
    title: "Python Verifier",
    activeVerb: "PYTHON VERIFIER · AUDITING...",
    dotClass: "bg-sem-emerald",
  },
};

function shortModelName(model?: string, provider?: string): string {
  const raw = (model || provider || "").trim();
  if (!raw) return "";
  const parts = raw.split("/");
  return parts[parts.length - 1] || raw;
}

function countGroundingSources(raw: Record<string, unknown>): number {
  const urls = new Set<string>();
  const evidenceItems = Array.isArray(raw.evidence_items)
    ? (raw.evidence_items as Array<Record<string, unknown>>)
    : [];
  for (const item of evidenceItems) {
    if (typeof item.url === "string" && item.url.trim()) {
      urls.add(item.url.trim());
    }
    if (Array.isArray(item.results)) {
      for (const r of item.results as Array<Record<string, unknown>>) {
        if (typeof r?.url === "string" && r.url.trim()) {
          urls.add(r.url.trim());
        }
      }
    }
  }
  if (Array.isArray(raw.results)) {
    for (const r of raw.results as Array<Record<string, unknown>>) {
      if (typeof r?.url === "string" && r.url.trim()) {
        urls.add(r.url.trim());
      }
    }
  }
  if (Array.isArray(raw.cited_urls)) {
    for (const u of raw.cited_urls) {
      if (typeof u === "string" && u.trim()) urls.add(u.trim());
    }
  }
  if (urls.size > 0) return urls.size;
  if (evidenceItems.length > 0) return evidenceItems.length;
  const queries = Array.isArray(raw.queries) ? raw.queries : [];
  return queries.length;
}

function getRightMetaSummary(
  step: StepCard,
  verification?: VerificationState | null
): { badge?: string; metric: string } {
  const raw = step.raw_payload || {};
  const modelLabel = shortModelName(step.model, step.provider);
  if (step.node === "anon_critic") {
    return {
      badge: "BLINDED",
      metric: `${modelLabel || "critic"} · ${formatDurationMs(step.latency_ms)}`,
    };
  }
  if (step.node === "research_grounding") {
    const srcCount = countGroundingSources(raw);
    return {
      badge: `${srcCount} src`,
      metric: formatDurationMs(step.latency_ms),
    };
  }
  if (step.node === "architect_rebuttal") {
    const accepted = Array.isArray(raw.accepted_fixes) ? raw.accepted_fixes.length : 0;
    const pushbacks = Array.isArray(raw.pushbacks) ? raw.pushbacks.length : 0;
    return {
      badge: `${accepted} acc · ${pushbacks} push`,
      metric: formatDurationMs(step.latency_ms),
    };
  }
  if (step.node === "hitl_steer") {
    const tags = step.summary_bullets
      .slice(0, 3)
      .map((b) => {
        const parts = b.split("->");
        return (parts[1] || parts[0]).trim().split(" ")[0];
      })
      .filter(Boolean)
      .join(" · ");
    return {
      metric: tags || "Applied",
    };
  }
  if (step.node === "neutral_judge") {
    const totalTok = step.tokens_in + step.tokens_out;
    return {
      metric: `${formatDurationMs(step.latency_ms)} · ${totalTok.toLocaleString()} tok`,
    };
  }
  if (step.node === "deterministic_verify") {
    const verCount = verification?.verified_urls?.length ?? 0;
    const totalCount =
      (verification?.verified_urls?.length ?? 0) +
      (verification?.unverified_urls?.length ?? 0);
    const pct = verification ? Math.round(verification.grounding_ratio * 100) : 100;
    return {
      metric:
        totalCount > 0
          ? `${pct}% Grounded (${verCount}/${totalCount}) · ${formatDurationMs(step.latency_ms)}`
          : `${formatDurationMs(step.latency_ms)}`,
    };
  }
  return {
    metric: `${modelLabel ? `${modelLabel} · ` : ""}${formatDurationMs(step.latency_ms)}`,
  };
}

export default function DeliberationFeed({
  steps,
  activeNode,
  toolPills,
  intentInfo,
  steerGate,
  approveGate,
  publishResult,
  fallbacks = {},
  verification,
}: DeliberationFeedProps) {
  const [expandedSteps, setExpandedSteps] = useState<Record<string, boolean>>({});

  function toggleStep(stepId: string, defaultOpen: boolean) {
    setExpandedSteps((prev) => ({
      ...prev,
      [stepId]: prev[stepId] !== undefined ? !prev[stepId] : !defaultOpen,
    }));
  }

  const orderedSteps = useMemo(() => {
    const seen = new Map<string, StepCard>();
    for (const s of steps) {
      if (s.node === "intent_router") continue;
      seen.set(s.node, s);
    }
    return Array.from(seen.values());
  }, [steps]);

  const activeNodeNotYetDone =
    activeNode && !orderedSteps.some((s) => s.node === activeNode.node)
      ? activeNode
      : null;

  const hasJudgeCompleted = orderedSteps.some((s) => s.node === "neutral_judge");

  return (
    <div className="space-y-2.5">
      {/* Intent Classification Micro-Row */}
      {intentInfo && (
        <div className="px-3 py-2 rounded-xl bg-white/[0.03] border border-white/[0.06] flex items-center justify-between gap-2 text-[11px]">
          <div className="flex items-center gap-2 min-w-0">
            <span
              className={`w-1.5 h-1.5 rounded-full shrink-0 ${intentInfo.mode === "out_of_scope" ? "bg-rose-400" : "bg-[#71717A]"
                }`}
            />
            <span className="text-[#A1A1AA] truncate">
              Intent ·{" "}
              <span className="font-mono text-[#FAFAFA]">{intentInfo.mode}</span>
            </span>
          </div>
          {intentInfo.reason && (
            <span className="font-mono text-[10px] text-[#71717A] truncate max-w-[180px]">
              {intentInfo.reason}
            </span>
          )}
        </div>
      )}

      {intentInfo?.mode === "out_of_scope" && intentInfo.refusal_message && (
        <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 p-3.5 text-xs text-rose-200 leading-relaxed">
          {intentInfo.refusal_message}
        </div>
      )}

      {/* Timeline Steps */}
      <AnimatePresence initial={false}>
        {orderedSteps.map((step) => {
          const meta = NODE_META[step.node] ?? {
            title: step.display_title || step.node,
            activeVerb: `${step.node.toUpperCase()}...`,
            dotClass: "bg-[#A1A1AA]",
          };
          const isFailed = step.status === "failed";
          const isJudge = step.node === "neutral_judge";
          const isVerifier = step.node === "deterministic_verify";
          const isExecutingThis = activeNode?.node === step.node;

          // Only active node or Neutral Judge stays expanded by default
          const defaultExpanded =
            isExecutingThis || (isJudge && hasJudgeCompleted) || isFailed;
          const isExpanded =
            expandedSteps[step.step_id] !== undefined
              ? expandedSteps[step.step_id]
              : defaultExpanded;

          const rightSummary = getRightMetaSummary(step, verification);
          const hasFallback =
            Boolean(fallbacks[step.node]) ||
            (Array.isArray(step.raw_payload?.fallback_events) &&
              step.raw_payload.fallback_events.length > 0);

          // Special Footer Styling for Python Verifier when collapsed
          if (isVerifier && !isExpanded) {
            return (
              <motion.div
                key={step.step_id}
                layout
                initial={{ opacity: 0, y: 6 }}
                animate={{ opacity: 1, y: 0 }}
                onClick={() => toggleStep(step.step_id, defaultExpanded)}
                className="px-3.5 py-2.5 rounded-xl bg-sem-emerald/[0.07] border border-sem-emerald/30 flex items-center justify-between gap-2 cursor-pointer hover:bg-sem-emerald/[0.11] transition-colors"
              >
                <span className="text-xs font-medium text-[#FAFAFA] flex items-center gap-2">
                  <span className="w-1.5 h-1.5 rounded-full bg-sem-emerald" />
                  {meta.title}
                </span>
                <span className="font-mono text-[11px] text-sem-emerald tabular-nums">
                  {rightSummary.metric}
                </span>
              </motion.div>
            );
          }

          return (
            <motion.div
              key={step.step_id}
              layout
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.18 }}
              className={`rounded-xl border transition-colors overflow-hidden ${isFailed
                ? "bg-rose-500/10 border-rose-500/40"
                : isExecutingThis && isJudge
                  ? "bg-white/[0.04] prism-active"
                  : isExpanded && isJudge
                    ? "bg-white/[0.04] border-sem-violet/40"
                    : isExpanded
                      ? "bg-white/[0.04] border-white/[0.12]"
                      : "bg-white/[0.03] border-white/[0.06] hover:border-white/[0.14]"
                }`}
            >
              <button
                type="button"
                onClick={() => toggleStep(step.step_id, defaultExpanded)}
                className="w-full px-3 py-2 flex flex-col gap-1 text-left cursor-pointer"
              >
                <div className="w-full flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <span
                      className={`w-1.5 h-1.5 rounded-full shrink-0 ${isFailed ? "bg-rose-400" : meta.dotClass
                        }`}
                    />
                    {isExpanded && isJudge ? (
                      <span className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-sem-violet font-semibold shrink-0">
                        ✦ NEUTRAL JUDGE · {isExecutingThis ? "SYNTHESIZING..." : "ACTIVE"}
                      </span>
                    ) : (
                      <span className="text-xs font-medium text-[#FAFAFA] shrink-0">
                        {meta.title}
                      </span>
                    )}

                    {!hasFallback && rightSummary.badge && (
                      <span className="px-1.5 py-0.5 rounded font-mono text-[9.5px] uppercase tracking-wider bg-white/[0.06] border border-white/[0.08] text-[#A1A1AA] shrink-0">
                        {rightSummary.badge}
                      </span>
                    )}
                  </div>

                  <span className="font-mono text-[10.5px] text-[#71717A] tabular-nums truncate max-w-[165px] text-right">
                    {rightSummary.metric}
                  </span>
                </div>

                {hasFallback && (
                  <div className="flex items-center gap-1.5 pl-3.5">
                    {rightSummary.badge && (
                      <span className="px-1.5 py-0.5 rounded font-mono text-[9.5px] uppercase tracking-wider bg-white/[0.06] border border-white/[0.08] text-[#A1A1AA]">
                        {rightSummary.badge}
                      </span>
                    )}
                    <span className="px-1.5 py-0.5 rounded font-mono text-[9.5px] uppercase tracking-wider bg-sem-amber/15 border border-sem-amber/35 text-sem-amber">
                      Failover
                    </span>
                  </div>
                )}
              </button>

              <AnimatePresence initial={false}>
                {isExpanded && (
                  <motion.div
                    initial={{ opacity: 0, height: 0 }}
                    animate={{ opacity: 1, height: "auto" }}
                    exit={{ opacity: 0, height: 0 }}
                    transition={{ duration: 0.16 }}
                    className="px-3.5 pb-3 pt-1 space-y-2.5 border-t border-white/[0.06]"
                  >
                    {step.summary_bullets.length > 0 && (
                      <ul className="space-y-1.5 text-[12px] text-[#D4D4D8] leading-relaxed">
                        {step.summary_bullets.slice(0, 4).map((b, bIdx) => (
                          <li key={bIdx} className="flex items-start gap-2">
                            <span className="text-[#71717A] mt-1">•</span>
                            <span>{b}</span>
                          </li>
                        ))}
                      </ul>
                    )}

                    {/* Grounding Domains */}
                    {step.node === "research_grounding" &&
                      Array.isArray(step.raw_payload?.results) && (
                        <div className="flex flex-wrap gap-1.5 pt-1">
                          {(
                            step.raw_payload.results as Array<{
                              url?: string;
                              cached?: boolean;
                            }>
                          )
                            .slice(0, 5)
                            .map((r, idx) => (
                              <span
                                key={idx}
                                className="px-2 py-0.5 rounded-full font-mono text-[10px] bg-sem-cyan/10 border border-sem-cyan/25 text-sem-cyan"
                              >
                                {r.url ? getDomain(r.url) : "source"}
                                {r.cached ? " · cached" : ""}
                              </span>
                            ))}
                        </div>
                      )}

                    <RawPayloadToggle payload={step.raw_payload} />
                  </motion.div>
                )}
              </AnimatePresence>
            </motion.div>
          );
        })}

        {/* Paused Gate 1 Card inside Left Dock */}
        {steerGate && (
          <motion.div
            key="dock-gate-1-paused"
            layout
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="rounded-xl p-3.5 bg-sem-amber/[0.07] border border-sem-amber/40 animate-amber-pulse space-y-1.5"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-[#FAFAFA] flex items-center gap-2">
                <span className="w-1.5 h-1.5 rounded-full bg-sem-amber animate-pulse" />
                Gate 1 · Human Steering
              </span>
              <span className="font-mono text-[10px] uppercase tracking-wider text-sem-amber font-semibold">
                PAUSED
              </span>
            </div>
            <p className="text-[11.5px] text-[#D4D4D8] leading-relaxed">
              Awaiting {steerGate.questions.length} architectural tradeoff
              decision{steerGate.questions.length === 1 ? "" : "s"} before
              Neutral Judge synthesis.
            </p>
          </motion.div>
        )}

        {/* Paused Gate 2 Card inside Left Dock */}
        {approveGate && !publishResult && (
          <motion.div
            key="dock-gate-2-paused"
            layout
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="rounded-xl p-3.5 bg-sem-amber/[0.07] border border-sem-amber/40 animate-amber-pulse space-y-1"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="text-xs font-medium text-[#FAFAFA] flex items-center gap-2">
                <span className="w-1.5 h-1.5 rounded-full bg-sem-amber animate-pulse" />
                Gate 2 · External Publish
              </span>
              <span className="font-mono text-[10px] uppercase tracking-wider text-sem-amber font-semibold">
                PAUSED
              </span>
            </div>
            <p className="text-[11.5px] text-[#D4D4D8] leading-relaxed">
              Review title &amp; Dry Run settings on the right stage to publish.
            </p>
          </motion.div>
        )}

        {/* Currently Executing Node Card */}
        {activeNodeNotYetDone && (
          <motion.div
            key={`active-${activeNodeNotYetDone.node}`}
            layout
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="rounded-xl p-3.5 bg-white/[0.04] prism-active space-y-2"
          >
            <div className="flex items-center justify-between gap-2">
              <span className="font-mono text-[10.5px] uppercase tracking-[0.06em] text-sem-cyan font-semibold">
                ✦{" "}
                {NODE_META[activeNodeNotYetDone.node]?.activeVerb ||
                  activeNodeNotYetDone.action_label ||
                  `${activeNodeNotYetDone.node.toUpperCase()}...`}
              </span>
              {activeNodeNotYetDone.target_model && (
                <span className="font-mono text-[10px] text-[#A1A1AA]">
                  {activeNodeNotYetDone.target_model}
                </span>
              )}
            </div>

            {toolPills.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {toolPills.slice(-4).map((tp) => (
                  <span
                    key={tp.id}
                    className={`px-2 py-0.5 rounded-full font-mono text-[10px] border ${tp.status === "running"
                      ? "bg-sem-cyan/10 border-sem-cyan/35 text-sem-cyan"
                      : "bg-white/[0.04] border-white/[0.08] text-[#A1A1AA]"
                      }`}
                  >
                    {tp.tool}
                    {tp.status === "done" && tp.latency_ms
                      ? ` · ${formatDurationMs(tp.latency_ms)}`
                      : "…"}
                  </span>
                ))}
              </div>
            )}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
