"use client";

import React, { useEffect, useMemo, useState } from "react";
import { motion } from "motion/react";
import type {
  ActiveNodeInfo,
  FallbackNotice,
  StepCard,
  ToolPill,
} from "@/lib/types";
import { formatDurationMs } from "@/lib/types";

interface CouncilStageProps {
  steps: StepCard[];
  activeNode: ActiveNodeInfo | null;
  toolPills: ToolPill[];
  fallbacks: Record<string, FallbackNotice>;
  steerPaused: boolean;
  approvePaused: boolean;
  failedNode?: string | null;
  configuredProviders: { architect: string; critic: string; judge: string };
}

type SeatVisualStatus = "waiting" | "working" | "paused" | "done" | "degraded" | "failed";

interface SeatDescriptor {
  id: "architect" | "critic" | "judge";
  title: string;
  subtitle: string;
  accentHex: string;
  dotClass: string;
  defaultProvider: string;
  status: SeatVisualStatus;
  actionLabel: string;
  provider?: string;
  model?: string;
  latencyMs?: number;
  tokens?: number;
  fallbackUsed: boolean;
  fallbackReason?: string | null;
  diversityDegraded: boolean;
  roundTag?: string;
}

function summarizeSeatSteps(matchingSteps: StepCard[]): {
  provider: string;
  model: string;
  latencyMs: number;
  tokens: number;
  fallbackUsed: boolean;
  fallbackReason: string | null;
  diversityDegraded: boolean;
} | null {
  if (matchingSteps.length === 0) return null;
  const latest = matchingSteps[matchingSteps.length - 1];
  const latencyMs = matchingSteps.reduce((acc, s) => acc + (s.latency_ms || 0), 0);
  const tokens = matchingSteps.reduce(
    (acc, s) => acc + (s.tokens_in || 0) + (s.tokens_out || 0),
    0
  );
  const fallbackUsed = matchingSteps.some((s) => Boolean(s.fallback_used));
  const diversityDegraded = matchingSteps.some((s) => Boolean(s.diversity_degraded));
  const reasonStep = matchingSteps.find((s) => s.fallback_reason);
  return {
    provider: latest.provider,
    model: latest.model,
    latencyMs,
    tokens,
    fallbackUsed,
    fallbackReason: reasonStep?.fallback_reason ?? null,
    diversityDegraded,
  };
}

function shortenModel(provider: string, model: string): string {
  const m = (model || provider || "").trim();
  if (!m) return provider;
  return m.length > 26 ? `${m.slice(0, 23)}…` : m;
}

export default function CouncilStage({
  steps,
  activeNode,
  toolPills,
  fallbacks,
  steerPaused,
  approvePaused,
  failedNode = null,
  configuredProviders,
}: CouncilStageProps) {
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    if (!activeNode) return;
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 100);
    return () => window.clearInterval(timer);
  }, [activeNode]);

  const elapsedSeconds = activeNode
    ? Math.max(0.1, (nowMs - activeNode.startedAt) / 1000).toFixed(1)
    : null;

  const effectiveFailedNode = useMemo(() => {
    if (failedNode) return failedNode;
    const failedStep = steps.find(
      (s) => s.status === "failed" || s.discussion_card?.status === "failed"
    );
    return (
      failedStep?.failed_node ??
      failedStep?.discussion_card?.failed_node ??
      null
    );
  }, [failedNode, steps]);

  const seats = useMemo<SeatDescriptor[]>(() => {
    const isNormalStep = (s: StepCard) =>
      s.status !== "failed" &&
      s.discussion_card?.status !== "failed" &&
      s.agent_role !== "system";

    const archSteps = steps.filter(
      (s) =>
        isNormalStep(s) &&
        (s.node === "architect_v1" || s.node === "architect_rebuttal")
    );
    const criticSteps = steps.filter(
      (s) => isNormalStep(s) && s.node === "anon_critic"
    );
    const judgeSteps = steps.filter(
      (s) => isNormalStep(s) && s.node === "neutral_judge"
    );

    const isArchWorking =
      activeNode?.node === "architect_v1" ||
      activeNode?.node === "architect_rebuttal";
    const isCriticWorking = activeNode?.node === "anon_critic";
    const isJudgeWorking = activeNode?.node === "neutral_judge";

    const isArchFailed =
      effectiveFailedNode === "architect_v1" ||
      effectiveFailedNode === "architect_rebuttal";
    const isCriticFailed = effectiveFailedNode === "anon_critic";
    const isJudgeFailed = effectiveFailedNode === "neutral_judge";

    const buildSeat = (
      id: "architect" | "critic" | "judge",
      title: string,
      subtitle: string,
      accentHex: string,
      dotClass: string,
      defaultProvider: string,
      seatSteps: StepCard[],
      working: boolean,
      paused: boolean,
      failed: boolean,
      defaultAction: string
    ): SeatDescriptor => {
      const summary = summarizeSeatSteps(seatSteps);
      const fbNotice =
        fallbacks[id === "architect" ? "architect_rebuttal" : id === "critic" ? "anon_critic" : "neutral_judge"] ||
        fallbacks[id === "architect" ? "architect_v1" : ""];
      const hasDegradedCard = seatSteps.some(
        (s) => s.discussion_card?.status === "degraded"
      );

      let status: SeatVisualStatus = "waiting";
      if (working) status = "working";
      else if (failed) status = "failed";
      else if (paused) status = "paused";
      else if (summary && hasDegradedCard && seatSteps[seatSteps.length - 1]?.raw_payload?.degraded_error)
        status = "degraded";
      else if (summary) status = "done";

      const isRebuttal = activeNode?.node === "architect_rebuttal";
      const roundTag =
        id === "architect" && seatSteps.some((s) => s.node === "architect_rebuttal")
          ? "R1+R2"
          : id === "architect" && (seatSteps.length > 0 || activeNode?.node === "architect_v1")
            ? isRebuttal
              ? "R2"
              : "R1"
            : undefined;

      return {
        id,
        title,
        subtitle,
        accentHex,
        dotClass,
        defaultProvider,
        status,
        actionLabel: working
          ? activeNode?.action_label || defaultAction
          : failed
            ? "Timed out / Halted"
            : paused
              ? "Awaiting your decision"
              : summary
                ? id === "architect" && seatSteps.length === 2
                  ? "Rebuttal complete"
                  : "Verified handoff"
                : "Waiting for handoff",
        provider: working ? activeNode?.target_provider : summary?.provider,
        model: working ? activeNode?.target_model : summary?.model,
        latencyMs: summary?.latencyMs,
        tokens: summary?.tokens,
        fallbackUsed: Boolean(summary?.fallbackUsed || fbNotice),
        fallbackReason: summary?.fallbackReason ?? fbNotice?.reason ?? null,
        diversityDegraded: Boolean(
          summary?.diversityDegraded || fbNotice?.diversity_degraded
        ),
        roundTag,
      };
    };

    return [
      buildSeat(
        "architect",
        "Architect",
        "Company 1",
        "#10B981",
        "bg-emerald-500",
        configuredProviders.architect,
        archSteps,
        isArchWorking,
        false,
        isArchFailed,
        "Drafting technical architecture..."
      ),
      buildSeat(
        "critic",
        "Anonymized Critic",
        "Company 2",
        "#F59E0B",
        "bg-amber-500",
        configuredProviders.critic,
        criticSteps,
        isCriticWorking,
        false,
        isCriticFailed,
        "Auditing anonymous draft for traps..."
      ),
      buildSeat(
        "judge",
        "Neutral Judge",
        "Company 3",
        "#8B5CF6",
        "bg-violet-500",
        configuredProviders.judge,
        judgeSteps,
        isJudgeWorking,
        steerPaused || approvePaused,
        isJudgeFailed,
        "Synthesizing grounded verdict..."
      ),
    ];
  }, [
    steps,
    activeNode,
    effectiveFailedNode,
    fallbacks,
    steerPaused,
    approvePaused,
    configuredProviders,
  ]);

  const researchStep = steps.find(
    (s) => s.node === "research_grounding" && s.status !== "failed" && s.discussion_card?.status !== "failed"
  );
  const isResearchWorking = activeNode?.node === "research_grounding";
  const isResearchFailed = effectiveFailedNode === "research_grounding";
  const researchUrlsCount = Array.isArray(researchStep?.raw_payload?.fetched_urls)
    ? (researchStep?.raw_payload?.fetched_urls as unknown[]).length
    : toolPills.reduce((sum, p) => sum + (p.urls_found ?? 0), 0);

  const verifyStep = steps.find(
    (s) => s.node === "deterministic_verify" && s.status !== "failed" && s.discussion_card?.status !== "failed"
  );
  const isVerifyWorking = activeNode?.node === "deterministic_verify";
  const isVerifyFailed = effectiveFailedNode === "deterministic_verify";
  const verifyVerified = Number(verifyStep?.raw_payload?.verified_urls_count ?? 0);
  const verifyUnverified = Number(verifyStep?.raw_payload?.unverified_urls_count ?? 0);
  const verifyTotal = verifyVerified + verifyUnverified;

  const isConnector12Active =
    seats[0].status === "done" &&
    (seats[1].status === "working" || isResearchWorking);
  const isConnector23Active =
    seats[1].status === "done" &&
    (seats[2].status === "working" ||
      activeNode?.node === "architect_rebuttal" ||
      steerPaused);

  return (
    <section
      aria-label="Live 3-Agent Council Stage"
      className="rounded-xl bg-[#111114] border border-white/[0.08] p-3.5 space-y-3"
    >
      {/* Stage Top Line */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-[11px] font-medium uppercase tracking-[0.08em] text-[#71717A]">
            Council Stage
          </span>
          {activeNode && (
            <span className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md bg-[#18181B] border border-white/[0.08] font-mono text-[10px] text-[#A1A1AA] tabular-nums">
              <span className="w-1.5 h-1.5 rounded-full bg-sky-400 animate-pulse" />
              {activeNode.action_label}
              {elapsedSeconds ? ` · ${elapsedSeconds}s` : ""}
            </span>
          )}
        </div>

        {/* Bridge & Verifier Micro-Pills */}
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Research Grounding Pill (Critic -> Round 2 Bridge) */}
          <div
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-mono transition-colors ${
              isResearchFailed
                ? "bg-[#141012] border-rose-500/35 text-rose-300"
                : isResearchWorking
                  ? "bg-[#18181B] border-sky-400/35 text-[#FAFAFA]"
                  : researchStep
                    ? "bg-[#18181B] border-white/[0.1] text-[#A1A1AA]"
                    : "bg-[#09090B]/60 border-white/[0.06] text-[#71717A]"
            }`}
            title="Web search & URL grounding bridge between Anonymized Critic and Round 2"
          >
            {isResearchWorking ? (
              <motion.svg
                width="12"
                height="12"
                viewBox="0 0 16 16"
                fill="none"
                animate={{ rotate: 360 }}
                transition={{ duration: 1.1, repeat: Infinity, ease: "linear" }}
                className="shrink-0"
              >
                <circle
                  cx="8"
                  cy="8"
                  r="6"
                  stroke="rgba(56,189,248,0.22)"
                  strokeWidth="2"
                />
                <path
                  d="M8 2a6 6 0 0 1 6 6"
                  stroke="#38BDF8"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </motion.svg>
            ) : (
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  isResearchFailed
                    ? "bg-rose-500"
                    : researchStep
                      ? "bg-sky-400"
                      : "bg-zinc-600"
                }`}
              />
            )}
            <span>Research</span>
            {isResearchFailed ? (
              <span className="text-rose-300">Halted</span>
            ) : isResearchWorking ? (
              <span className="text-sky-400">
                {toolPills.length > 0 ? `${toolPills.length} calls` : "probing…"}
              </span>
            ) : researchStep ? (
              <span className="text-[#FAFAFA] tabular-nums">
                {researchUrlsCount} src
              </span>
            ) : (
              <span>idle</span>
            )}
          </div>

          {/* Deterministic Verifier Compact Pill */}
          {(verifyStep || isVerifyWorking || isVerifyFailed) && (
            <div
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-[11px] font-mono tabular-nums transition-colors ${
                isVerifyFailed
                  ? "bg-[#141012] border-rose-500/35 text-rose-300"
                  : isVerifyWorking
                    ? "bg-[#18181B] border-emerald-400/35 text-[#FAFAFA]"
                    : verifyUnverified > 0
                      ? "bg-[#18181B] border-amber-500/30 text-amber-300"
                      : "bg-[#18181B] border-white/[0.1] text-[#A1A1AA]"
              }`}
              title="Python deterministic citation & Mermaid syntax verification"
            >
              <span
                className={`w-1.5 h-1.5 rounded-full ${
                  isVerifyFailed
                    ? "bg-rose-500"
                    : isVerifyWorking
                      ? "bg-emerald-400 animate-pulse"
                      : verifyUnverified > 0
                        ? "bg-amber-400"
                        : "bg-emerald-500"
                }`}
              />
              {isVerifyFailed ? (
                <span>Verifier Halted</span>
              ) : isVerifyWorking ? (
                <span>Verifying…</span>
              ) : (
                <span>
                  {verifyVerified}/{verifyTotal} verified ·{" "}
                  {formatDurationMs(verifyStep?.latency_ms ?? 0)}
                </span>
              )}
            </div>
          )}
        </div>
      </div>

      {/* 3 Horizontal Seats + Directional Handoff Connectors */}
      <div className="grid grid-cols-1 sm:grid-cols-[1fr_auto_1fr_auto_1fr] gap-2 sm:gap-1.5 items-stretch">
        {seats.map((seat, idx) => {
          const isWorking = seat.status === "working";
          const isPaused = seat.status === "paused";
          const isDone = seat.status === "done";
          const isFailed = seat.status === "failed";
          const isDegraded = seat.status === "degraded";
          const providerLabel =
            seat.provider && seat.provider !== seat.defaultProvider
              ? `Failover → ${seat.provider}`
              : seat.fallbackUsed
                ? `Failover → ${seat.provider || "fallback"}`
                : null;

          return (
            <React.Fragment key={seat.id}>
              <motion.div
                layout
                animate={{
                  scale: isWorking ? 1.015 : 1,
                }}
                transition={{ type: "spring", stiffness: 360, damping: 28 }}
                className={`relative overflow-hidden rounded-lg border px-3 py-2.5 flex flex-col justify-between gap-2 transition-colors ${
                  isWorking
                    ? "bg-[#18181B] border-white/[0.18]"
                    : isFailed
                      ? "bg-[#141012] border-rose-500/35"
                      : isPaused
                        ? "bg-[#141310] border-amber-500/30"
                        : isDone
                          ? "bg-[#111114] border-white/[0.1]"
                          : "bg-[#09090B]/70 border-white/[0.06]"
                }`}
              >
                {/* Top shimmer line while active */}
                {isWorking && (
                  <div className="pointer-events-none absolute inset-x-0 top-0 h-px overflow-hidden">
                    <div
                      className="h-full w-1/2 animate-shimmer-line"
                      style={{
                        background: `linear-gradient(90deg, transparent, ${seat.accentHex}, transparent)`,
                      }}
                    />
                  </div>
                )}

                {/* Card Header: Status glyph + Name + Round/Fallback */}
                <div className="flex items-start justify-between gap-1.5">
                  <div className="flex items-center gap-2 min-w-0">
                    {isWorking ? (
                      <motion.svg
                        width="14"
                        height="14"
                        viewBox="0 0 16 16"
                        fill="none"
                        animate={{ rotate: 360 }}
                        transition={{
                          duration: 1.0,
                          repeat: Infinity,
                          ease: "linear",
                        }}
                        className="shrink-0"
                      >
                        <circle
                          cx="8"
                          cy="8"
                          r="6"
                          stroke="rgba(255,255,255,0.12)"
                          strokeWidth="2"
                        />
                        <path
                          d="M8 2a6 6 0 0 1 6 6"
                          stroke={seat.accentHex}
                          strokeWidth="2"
                          strokeLinecap="round"
                        />
                      </motion.svg>
                    ) : isPaused ? (
                      <motion.span
                        animate={{
                          scale: [1, 1.35, 1],
                          opacity: [0.55, 1, 0.55],
                        }}
                        transition={{
                          duration: 1.8,
                          repeat: Infinity,
                          ease: "easeInOut",
                        }}
                        className="w-2 h-2 rounded-full bg-amber-500 shrink-0"
                      />
                    ) : isDone ? (
                      <span
                        className="w-4 h-4 rounded-full flex items-center justify-center shrink-0"
                        style={{
                          backgroundColor: `${seat.accentHex}1F`,
                          border: `1px solid ${seat.accentHex}55`,
                        }}
                      >
                        <svg width="10" height="10" viewBox="0 0 12 12" fill="none">
                          <motion.path
                            d="M2.5 6.2L5 8.7L9.5 3.5"
                            stroke={seat.accentHex}
                            strokeWidth="1.6"
                            strokeLinecap="round"
                            strokeLinejoin="round"
                            initial={{ pathLength: 0 }}
                            animate={{ pathLength: 1 }}
                            transition={{ duration: 0.3, ease: "easeOut" }}
                          />
                        </svg>
                      </span>
                    ) : isFailed || isDegraded ? (
                      <span className="w-2 h-2 rounded-full bg-rose-500 shrink-0" />
                    ) : (
                      <span
                        className={`w-1.5 h-1.5 rounded-full shrink-0 opacity-35 ${seat.dotClass}`}
                      />
                    )}

                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <span className="text-xs font-medium text-[#FAFAFA] truncate">
                          {seat.title}
                        </span>
                        {seat.roundTag && (
                          <span className="font-mono text-[9px] px-1 py-px rounded bg-white/[0.06] text-[#A1A1AA]">
                            {seat.roundTag}
                          </span>
                        )}
                      </div>
                      <div className="text-[10px] text-[#71717A] leading-tight">
                        {seat.subtitle}
                      </div>
                    </div>
                  </div>
                </div>

                {/* Live Action Label or Telemetry */}
                <div className="space-y-1.5">
                  <p
                    className={`text-[11px] leading-snug line-clamp-2 ${
                      isWorking
                        ? "text-[#FAFAFA]"
                        : isFailed
                          ? "text-rose-300"
                          : isPaused
                            ? "text-amber-200/90"
                            : isDone
                              ? "text-[#A1A1AA]"
                              : "text-[#71717A]"
                    }`}
                  >
                    {seat.actionLabel}
                    {isWorking && elapsedSeconds ? (
                      <span className="ml-1 font-mono text-[#71717A] tabular-nums">
                        ({elapsedSeconds}s)
                      </span>
                    ) : null}
                  </p>

                  {/* Monospace Provider/Latency/Token Pill or Fallback / Halted Micro-Pill */}
                  <div className="flex flex-wrap items-center gap-1 pt-0.5">
                    {isDone && seat.model ? (
                      <span
                        title={`${seat.provider} / ${seat.model}`}
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-[#18181B] border border-white/[0.07] font-mono text-[10px] text-[#A1A1AA] tabular-nums max-w-full truncate"
                      >
                        <span className="truncate">
                          {shortenModel(seat.provider || "", seat.model)}
                        </span>
                        <span className="text-[#71717A]">·</span>
                        <span>{formatDurationMs(seat.latencyMs ?? 0)}</span>
                        <span className="text-[#71717A]">·</span>
                        <span>{seat.tokens ?? 0} tok</span>
                      </span>
                    ) : (
                      <span className="font-mono text-[10px] text-[#71717A]">
                        {seat.provider || seat.defaultProvider}
                      </span>
                    )}

                    {isFailed ? (
                      <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-rose-500/10 border border-rose-500/30 font-mono text-[9.5px] text-rose-300">
                        <span className="w-1 h-1 rounded-full bg-rose-500" />
                        Failed
                      </span>
                    ) : (
                      (seat.fallbackUsed || seat.diversityDegraded) && (
                        <span
                          title={
                            seat.fallbackReason ||
                            (seat.diversityDegraded
                              ? "Fallback reused a provider from another council seat"
                              : "Provider failover activated")
                          }
                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-amber-500/10 border border-amber-500/30 font-mono text-[9.5px] text-amber-300 cursor-help"
                        >
                          <span className="w-1 h-1 rounded-full bg-amber-400" />
                          {providerLabel || "Degraded"}
                        </span>
                      )
                    )}
                  </div>
                </div>
              </motion.div>

              {/* Directional Handoff Connector */}
              {idx < 2 && (
                <div
                  aria-hidden="true"
                  className="hidden sm:flex items-center justify-center w-5 self-center"
                >
                  <div className="relative w-full h-[2px] bg-white/[0.08] rounded-full overflow-hidden">
                    {(idx === 0 ? isConnector12Active : isConnector23Active) && (
                      <motion.div
                        className="absolute inset-y-0 w-2.5 rounded-full bg-[#FAFAFA]"
                        animate={{ x: ["-6px", "22px"] }}
                        transition={{
                          duration: 1.0,
                          repeat: Infinity,
                          ease: "easeInOut",
                        }}
                      />
                    )}
                    {((idx === 0 && seats[1].status === "done") ||
                      (idx === 1 && seats[2].status === "done")) && (
                      <div className="absolute inset-0 bg-white/25" />
                    )}
                  </div>
                </div>
              )}
            </React.Fragment>
          );
        })}
      </div>
    </section>
  );
}
