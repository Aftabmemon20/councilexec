"use client";

import React, { useMemo, useState } from "react";
import { motion } from "motion/react";
import MarkdownReport from "@/components/MarkdownReport";
import MermaidDiagram from "@/components/MermaidDiagram";
import type {
  ArtifactState,
  EvidenceEntry,
  StepCard,
  VerificationState,
} from "@/lib/types";
import { formatDurationMs } from "@/lib/types";

interface ArtifactCanvasProps {
  artifact: ArtifactState | null;
  verification: VerificationState | null;
  evidenceEntries?: EvidenceEntry[];
  steps?: StepCard[];
  totals: {
    tokens: number;
    latency_ms: number;
    llm_calls: number;
  };
  isPublic?: boolean;
  sharePath?: string | null;
  onToggleShare?: () => void;
  readOnlyShare?: boolean;
  runStatus?: string | null;
  failedNode?: string | null;
  errorDetail?: string | null;
  isStreaming?: boolean;
  onRetryCheckpoint?: () => void;
}

type CanvasTab = "report" | "diagram" | "sources";

function extractDomain(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

function cleanSnippetText(raw: string): string {
  if (!raw) return "";
  return raw
    .replace(/^\|+/gm, "")
    .replace(/\|+$/gm, "")
    .replace(/\|/g, " · ")
    .replace(/^[-:]{3,}$/gm, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

export default function ArtifactCanvas({
  artifact,
  verification,
  evidenceEntries = [],
  steps = [],
  totals,
  isPublic = false,
  sharePath = null,
  onToggleShare,
  readOnlyShare = false,
  runStatus = null,
  failedNode = null,
  errorDetail = null,
  isStreaming = false,
  onRetryCheckpoint,
}: ArtifactCanvasProps) {
  const [tab, setTab] = useState<CanvasTab>("report");
  const [copiedMd, setCopiedMd] = useState(false);
  const [highlightedUrl, setHighlightedUrl] = useState<string | null>(null);

  const hasDiagram = Boolean(artifact?.mermaid_code?.trim());

  const citationItems = useMemo(() => {
    const urls = artifact?.citations ?? [];
    const byUrl = new Map<string, EvidenceEntry>();
    for (const ev of evidenceEntries) {
      if (ev.url && !byUrl.has(ev.url)) {
        byUrl.set(ev.url, ev);
      }
    }
    return urls.map((url, idx) => {
      const ev = byUrl.get(url);
      return {
        num: idx + 1,
        url,
        domain: extractDomain(url),
        title: ev?.title || extractDomain(url),
        snippet: cleanSnippetText(ev?.snippet || ""),
      };
    });
  }, [artifact?.citations, evidenceEntries]);

  const unverifiedClaims = useMemo(() => {
    const md = artifact?.spec_markdown || "";
    const lines = md
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l.includes("[UNVERIFIED]"));
    return lines.slice(0, 12);
  }, [artifact?.spec_markdown]);

  const agentRows = useMemo(() => {
    const llmSteps = steps.filter((s) => s.tokens_in + s.tokens_out > 0);
    const byKey = new Map<
      string,
      {
        role: string;
        provider: string;
        model: string;
        calls: number;
        tokens: number;
        latency: number;
      }
    >();
    for (const s of llmSteps) {
      const key = `${s.agent_role}|${s.provider}|${s.model}`;
      const existing = byKey.get(key);
      if (existing) {
        existing.calls += 1;
        existing.tokens += s.tokens_in + s.tokens_out;
        existing.latency += s.latency_ms;
      } else {
        byKey.set(key, {
          role: s.display_title || s.node,
          provider: s.provider || "—",
          model: s.model || "—",
          calls: 1,
          tokens: s.tokens_in + s.tokens_out,
          latency: s.latency_ms,
        });
      }
    }
    return Array.from(byKey.values());
  }, [steps]);

  const verifiedCount = verification
    ? verification.verified_urls.length
    : citationItems.length;
  const totalCitationCount = verification
    ? verification.verified_urls.length + verification.unverified_urls.length
    : citationItems.length;
  const groundingPct = verification
    ? Math.round((verification.grounding_ratio ?? 0) * 100)
    : citationItems.length > 0
      ? 100
      : 0;

  async function handleCopyMarkdown() {
    if (!artifact?.spec_markdown || typeof navigator === "undefined") return;
    await navigator.clipboard.writeText(artifact.spec_markdown);
    setCopiedMd(true);
    window.setTimeout(() => setCopiedMd(false), 1600);
  }

  function handleCitationJump(indexOneBased: number, url: string) {
    setHighlightedUrl(url);
    setTab("sources");
    window.setTimeout(() => {
      const el = document.getElementById(`source-card-${indexOneBased}`);
      el?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 60);
  }

  // Phase 4: Failed / Halted (when no artifact is available)
  if (!artifact && (runStatus === "failed" || failedNode)) {
    return (
      <section className="floating-frost rounded-2xl max-w-[680px] w-full p-8 border-rose-500/35 space-y-5">
        <div className="flex items-center gap-2.5">
          <span className="w-2.5 h-2.5 rounded-full bg-rose-500 shrink-0" />
          <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-rose-300">
            RUN HALTED · CHECKPOINT PRESERVED
          </span>
        </div>

        <div className="space-y-2">
          <h2 className="text-[22px] font-semibold tracking-tight text-[#FAFAFA]">
            Execution halted at{" "}
            <span className="font-mono text-rose-300">
              {failedNode || "council node"}
            </span>
          </h2>
          {errorDetail && (
            <p className="text-[13px] font-mono text-rose-200/85 bg-rose-500/10 border border-rose-500/25 rounded-xl p-3.5 whitespace-pre-wrap">
              {errorDetail}
            </p>
          )}
          <p className="text-[13.5px] text-[#A1A1AA] leading-relaxed">
            {steps.length} completed step{steps.length === 1 ? "" : "s"} are
            safely persisted in Neon Postgres checkpoints. You can restore or
            retry without losing prior progress.
          </p>
        </div>

        {onRetryCheckpoint && (
          <div className="pt-1">
            <button
              type="button"
              onClick={onRetryCheckpoint}
              className="px-5 py-2.5 rounded-full text-xs font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#06070B] transition-colors cursor-pointer"
            >
              Retry From Checkpoint
            </button>
          </div>
        )}
      </section>
    );
  }

  if (!artifact) {
    return null;
  }

  const modeMicroLabel =
    artifact.mode === "comparison"
      ? "TECHNICAL COMPARISON"
      : "ARCHITECTURE SPECIFICATION";

  return (
    <div className="w-full flex flex-col items-center gap-4">
      {/* Top Bar: Pinned Segmented Pill Switcher + Copy MD / Share Link */}
      <div className="sticky top-0 z-20 max-w-[760px] w-full py-2 -mt-2 bg-[#0A0C12]/90 backdrop-blur-md rounded-full px-2 flex flex-wrap items-center justify-between gap-3 border border-white/[0.06]">
        <div
          role="tablist"
          aria-label="Artifact views"
          className="floating-frost rounded-full p-1 inline-flex items-center gap-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={tab === "report"}
            onClick={() => setTab("report")}
            className={`px-4 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer ${
              tab === "report"
                ? "bg-white/[0.12] text-[#FAFAFA] shadow-[inset_0_1px_0_0_rgba(255,255,255,0.2)]"
                : "text-[#A1A1AA] hover:text-[#FAFAFA]"
            }`}
          >
            Report
          </button>

          {hasDiagram && (
            <button
              type="button"
              role="tab"
              aria-selected={tab === "diagram"}
              onClick={() => setTab("diagram")}
              className={`px-4 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer ${
                tab === "diagram"
                  ? "bg-white/[0.12] text-[#FAFAFA] shadow-[inset_0_1px_0_0_rgba(255,255,255,0.2)]"
                  : "text-[#A1A1AA] hover:text-[#FAFAFA]"
              }`}
            >
              Blueprint Diagram
            </button>
          )}

          <button
            type="button"
            role="tab"
            aria-selected={tab === "sources"}
            onClick={() => setTab("sources")}
            className={`px-4 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer ${
              tab === "sources"
                ? "bg-white/[0.12] text-[#FAFAFA] shadow-[inset_0_1px_0_0_rgba(255,255,255,0.2)]"
                : "text-[#A1A1AA] hover:text-[#FAFAFA]"
            }`}
          >
            Sources &amp; Audit ({citationItems.length})
          </button>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => void handleCopyMarkdown()}
            className="floating-frost px-3.5 py-1.5 rounded-full text-xs font-medium text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
          >
            {copiedMd ? "Copied MD" : "Copy MD"}
          </button>

          {!readOnlyShare && artifact.report_id && onToggleShare && (
            <>
              <button
                type="button"
                onClick={onToggleShare}
                className={`floating-frost px-3.5 py-1.5 rounded-full text-xs font-medium transition-colors cursor-pointer ${
                  isPublic
                    ? "border-sem-emerald/45 text-sem-emerald"
                    : "text-[#A1A1AA] hover:text-[#FAFAFA]"
                }`}
              >
                {isPublic ? "Public" : "Share Link"}
              </button>
              {isPublic && sharePath && (
                <a
                  href={sharePath}
                  target="_blank"
                  rel="noreferrer"
                  className="floating-frost px-3.5 py-1.5 rounded-full text-xs font-mono text-sem-cyan hover:text-[#FAFAFA] transition-colors"
                >
                  Open /share ↗
                </a>
              )}
            </>
          )}
        </div>
      </div>

      {/* Degraded Warning Banner (if synthesis succeeded with fallback/degraded status) */}
      {runStatus === "degraded" && (
        <div className="max-w-[760px] w-full rounded-2xl bg-amber-500/10 border border-sem-amber/30 px-5 py-3 text-xs text-amber-200 flex items-center justify-between gap-3">
          <span>
            Completed in <strong className="font-semibold">degraded</strong>{" "}
            mode{failedNode ? ` after ${failedNode} fallback` : ""}.
          </span>
          {onRetryCheckpoint && (
            <button
              type="button"
              onClick={onRetryCheckpoint}
              className="px-3 py-1 rounded-full bg-white/[0.08] hover:bg-white/[0.15] text-[11px] font-mono text-[#FAFAFA] cursor-pointer"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* TAB 1: REPORT */}
      {tab === "report" && (
        <motion.article
          key="tab-report"
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="floating-frost rounded-2xl max-w-[760px] w-full p-8 space-y-6"
        >
          {/* Micro-label + Citations Verified Pill */}
          <div className="flex flex-wrap items-center justify-between gap-3">
            <span className="font-mono text-[10.5px] uppercase tracking-[0.12em] text-[#71717A]">
              {modeMicroLabel}
            </span>

            {totalCitationCount > 0 && (
              <button
                type="button"
                onClick={() => setTab("sources")}
                className="inline-flex items-center gap-1.5 px-3 py-1 rounded-full font-mono text-[11px] bg-sem-emerald/10 border border-sem-emerald/30 text-sem-emerald hover:bg-sem-emerald/15 transition-colors cursor-pointer"
              >
                <span className="w-1.5 h-1.5 rounded-full bg-sem-emerald" />
                {verifiedCount}/{totalCitationCount} Citations Verified
              </button>
            )}
          </div>

          {/* 28px Editorial Title */}
          <h1 className="text-[28px] font-semibold tracking-[-0.025em] leading-[1.2] text-[#FAFAFA]">
            {artifact.title}
          </h1>

          {/* Comparison Mode Executive Verdict */}
          {artifact.executive_verdict && (
            <div className="rounded-xl bg-white/[0.03] border border-white/[0.08] p-4 space-y-2">
              <div className="font-mono text-[10.5px] uppercase tracking-[0.08em] text-sem-violet">
                Executive Verdict
              </div>
              <p className="text-[14.5px] text-[#E4E4E7] leading-[1.65]">
                {artifact.executive_verdict}
              </p>
              {artifact.winner_by_use_case &&
                artifact.winner_by_use_case.length > 0 && (
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-2">
                    {artifact.winner_by_use_case.map((w, idx) => (
                      <div
                        key={idx}
                        className="rounded-lg bg-canvas-base/60 border border-white/[0.07] p-3 space-y-1"
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="text-xs font-medium text-[#A1A1AA]">
                            {w.use_case}
                          </span>
                          <span className="px-2 py-0.5 rounded-full font-mono text-[10px] bg-sem-indigo/15 border border-sem-indigo/30 text-indigo-300">
                            {w.winner}
                          </span>
                        </div>
                        <p className="text-[12px] text-[#71717A] leading-relaxed">
                          {w.rationale}
                        </p>
                      </div>
                    ))}
                  </div>
                )}
            </div>
          )}

          {/* Embedded Mermaid Blueprint Preview */}
          {hasDiagram && artifact.mermaid_code && (
            <MermaidDiagram
              code={artifact.mermaid_code}
              embedded
              onExpand={() => setTab("diagram")}
            />
          )}

          {/* Editorial Markdown Body */}
          <MarkdownReport
            markdown={artifact.spec_markdown}
            citations={artifact.citations}
            onCitationClick={handleCitationJump}
            isStreaming={isStreaming}
          />
        </motion.article>
      )}

      {/* TAB 2: BLUEPRINT DIAGRAM */}
      {tab === "diagram" && hasDiagram && artifact.mermaid_code && (
        <motion.section
          key="tab-diagram"
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="floating-frost rounded-2xl max-w-[920px] w-full p-6 space-y-4"
        >
          <div className="flex items-center justify-between gap-2">
            <div>
              <div className="font-mono text-[10.5px] uppercase tracking-[0.1em] text-[#71717A]">
                SYSTEM TOPOLOGY
              </div>
              <h2 className="text-base font-semibold text-[#FAFAFA]">
                {artifact.title}
              </h2>
            </div>
          </div>
          <MermaidDiagram code={artifact.mermaid_code} />
        </motion.section>
      )}

      {/* TAB 3: SOURCES & AUDIT */}
      {tab === "sources" && (
        <motion.section
          key="tab-sources"
          initial={{ opacity: 0, y: 8 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.2 }}
          className="floating-frost rounded-2xl max-w-[760px] w-full p-7 space-y-6"
        >
          {/* Verification Summary Bar */}
          <div className="rounded-xl bg-canvas-base/60 border border-white/[0.08] p-4 space-y-3">
            <div className="flex items-center justify-between gap-3">
              <div>
                <div className="font-mono text-[10.5px] uppercase tracking-[0.1em] text-[#71717A]">
                  CITATION GROUNDING AUDIT
                </div>
                <div className="text-sm font-medium text-[#FAFAFA] mt-0.5">
                  {verifiedCount} of {totalCitationCount} sources verified
                  against live tool evidence
                </div>
              </div>
              <span className="font-mono text-lg font-semibold text-sem-emerald tabular-nums">
                {groundingPct}%
              </span>
            </div>
            <div className="h-1.5 rounded-full bg-white/[0.06] overflow-hidden">
              <div
                className="h-full rounded-full bg-sem-emerald transition-all duration-500"
                style={{ width: `${Math.min(100, Math.max(0, groundingPct))}%` }}
              />
            </div>
          </div>

          {/* Unverified Claims */}
          {unverifiedClaims.length > 0 && (
            <div className="rounded-xl bg-rose-500/10 border border-rose-500/30 p-4 space-y-2">
              <div className="font-mono text-[10.5px] uppercase tracking-wider text-rose-300">
                Flagged [UNVERIFIED] Claims ({unverifiedClaims.length})
              </div>
              <ul className="space-y-1.5 text-xs text-rose-200/90">
                {unverifiedClaims.map((claim, idx) => (
                  <li key={idx} className="leading-relaxed">
                    {claim}
                  </li>
                ))}
              </ul>
            </div>
          )}

          {/* Verified Sources */}
          <div className="space-y-3">
            <div className="font-mono text-[10.5px] uppercase tracking-[0.1em] text-[#71717A]">
              Verified Sources ({citationItems.length})
            </div>

            {citationItems.length === 0 ? (
              <p className="text-xs text-[#71717A] py-4">
                No external citations were attached to this specification.
              </p>
            ) : (
              <div className="space-y-2.5">
                {citationItems.map((c) => {
                  const isHighlighted = highlightedUrl === c.url;
                  return (
                    <div
                      key={`${c.num}-${c.url}`}
                      id={`source-card-${c.num}`}
                      className={`rounded-xl p-4 border transition-colors space-y-1.5 ${
                        isHighlighted
                          ? "bg-sem-indigo/10 border-sem-indigo/50"
                          : "bg-white/[0.02] border-white/[0.08] hover:border-white/[0.15]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-2 min-w-0">
                          <span className="px-1.5 py-0.5 rounded font-mono text-[11px] bg-sem-indigo/15 border border-sem-indigo/35 text-indigo-300 shrink-0">
                            [{c.num}]
                          </span>
                          <span className="text-xs font-medium text-[#FAFAFA] truncate">
                            {c.title}
                          </span>
                        </div>
                        <span className="font-mono text-[10.5px] text-[#71717A] shrink-0">
                          {c.domain}
                        </span>
                      </div>

                      {c.snippet && (
                        <p className="text-[12.5px] text-[#A1A1AA] leading-relaxed line-clamp-3">
                          {c.snippet}
                        </p>
                      )}

                      <a
                        href={c.url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-block font-mono text-[11px] text-sem-cyan hover:underline break-all"
                      >
                        {c.url} ↗
                      </a>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* Per-Agent Telemetry */}
          {agentRows.length > 0 && (
            <div className="space-y-2.5 pt-2 border-t border-white/[0.08]">
              <div className="font-mono text-[10.5px] uppercase tracking-[0.1em] text-[#71717A]">
                Per-Agent Telemetry
              </div>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs border-collapse">
                  <thead className="border-b border-white/[0.08] font-mono text-[10px] uppercase tracking-wider text-[#71717A]">
                    <tr>
                      <th className="py-2 pr-3">Agent</th>
                      <th className="py-2 pr-3">Provider · Model</th>
                      <th className="py-2 pr-3">Calls</th>
                      <th className="py-2 pr-3">Tokens</th>
                      <th className="py-2">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-white/[0.05] text-[#D4D4D8]">
                    {agentRows.map((row, idx) => (
                      <tr key={idx}>
                        <td className="py-2.5 pr-3 font-medium text-[#FAFAFA]">
                          {row.role}
                        </td>
                        <td className="py-2.5 pr-3 font-mono text-[11px] text-[#A1A1AA]">
                          {row.provider} · {row.model}
                        </td>
                        <td className="py-2.5 pr-3 font-mono tabular-nums">
                          {row.calls}
                        </td>
                        <td className="py-2.5 pr-3 font-mono tabular-nums">
                          {row.tokens.toLocaleString()}
                        </td>
                        <td className="py-2.5 font-mono tabular-nums">
                          {formatDurationMs(row.latency)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr className="border-t border-white/[0.1] font-mono text-[11px] text-[#FAFAFA]">
                      <td className="py-2.5 pr-3" colSpan={2}>
                        Total Run Telemetry
                      </td>
                      <td className="py-2.5 pr-3 tabular-nums">
                        {totals.llm_calls}
                      </td>
                      <td className="py-2.5 pr-3 tabular-nums">
                        {totals.tokens.toLocaleString()}
                      </td>
                      <td className="py-2.5 tabular-nums">
                        {formatDurationMs(totals.latency_ms)}
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            </div>
          )}
        </motion.section>
      )}
    </div>
  );
}
