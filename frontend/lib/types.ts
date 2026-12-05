export type AgentRole =
  | "intent"
  | "architect"
  | "critic"
  | "research"
  | "rebuttal"
  | "judge"
  | "verifier";

export interface DiscussionCard {
  agent_role: string;
  status: "completed" | "degraded" | "failed";
  headline: string;
  points: string[];
  provider: string;
  model: string;
  tokens_in: number;
  tokens_out: number;
  latency_ms: number;
  fallback_used: boolean;
  fallback_reason?: string | null;
  diversity_degraded: boolean;
  prompt_version?: string;
  failed_node?: string | null;
  display_title?: string | null;
}

export interface StepCard {
  step_id: string;
  node: string;
  agent_role?: string;
  status?: "completed" | "degraded" | "failed";
  failed_node?: string | null;
  display_title?: string | null;
  round?: number;
  provider: string;
  model: string;
  fallback_used?: boolean;
  diversity_degraded?: boolean;
  fallback_reason?: string | null;
  latency_ms: number;
  tokens_in: number;
  tokens_out: number;
  summary_bullets: string[];
  discussion_card?: DiscussionCard;
  raw_payload: Record<string, unknown>;
}

export interface ActiveNodeInfo {
  node: string;
  agent_role: string;
  role: string;
  target_provider: string;
  target_model: string;
  action_label: string;
  startedAt: number;
}

export interface ToolPill {
  id: string;
  tool: string;
  query_or_url?: string;
  status: "running" | "done";
  cache_hit?: boolean;
  urls_found?: number;
  latency_ms?: number;
  domains?: string[];
}

export interface WinnerByUseCase {
  use_case: string;
  winner: string;
  rationale: string;
}

export interface ArtifactState {
  report_id?: string | null;
  share_token?: string | null;
  mode: string;
  title: string;
  executive_verdict?: string | null;
  winner_by_use_case?: WinnerByUseCase[];
  spec_markdown: string;
  mermaid_code?: string | null;
  citations: string[];
}

export interface VerificationState {
  grounding_ratio: number;
  verified_urls: string[];
  unverified_urls: string[];
  mermaid_valid: boolean | null;
  mermaid_skipped: boolean;
  mermaid_repair_used: boolean;
}

export interface RunHistoryItem {
  run_id: string;
  goal: string;
  status: string;
  total_tokens: number;
  latency_ms: number;
  created_at: string;
}

export interface UserBadge {
  username: string;
  auth_mode: string;
  is_dev_fallback: boolean;
}

export interface EvidenceEntry {
  url: string;
  title: string;
  snippet: string;
  sourceType?: string;
}

export interface FallbackNotice {
  node: string;
  from_target: string;
  to_target: string;
  reason: string;
  diversity_degraded: boolean;
}

export interface TradeoffOption {
  label: string;
  rationale: string;
}

export interface TradeoffQuestion {
  id: string;
  topic: string;
  question: string;
  options: TradeoffOption[];
  recommended_index: number | null;
}

export interface SteerAnswer {
  question_id: string;
  topic?: string;
  question: string;
  selected_option: string | null;
  custom_note: string | null;
  decision?: string;
}

export interface SteerSubmissionPayload {
  answers: SteerAnswer[];
  steering_text: string;
}

export function normalizeTradeoffQuestions(
  raw: unknown,
  fallbackDefault = false
): TradeoffQuestion[] {
  if (!Array.isArray(raw)) {
    return fallbackDefault
      ? [
          {
            id: "q1",
            topic: "Tradeoff 1",
            question: "Confirm preferred tradeoff direction.",
            options: [],
            recommended_index: null,
          },
        ]
      : [];
  }

  const out: TradeoffQuestion[] = [];
  raw.slice(0, 3).forEach((item, idx) => {
    const idDefault = `q${idx + 1}`;
    const topicDefault = `Tradeoff ${idx + 1}`;
    if (typeof item === "string") {
      const q = item.trim();
      if (q) {
        out.push({
          id: idDefault,
          topic: topicDefault,
          question: q,
          options: [],
          recommended_index: null,
        });
      }
      return;
    }
    if (item && typeof item === "object") {
      const rec = item as Record<string, unknown>;
      const question = String(rec.question ?? "").trim();
      if (!question) return;
      const rawOpts = Array.isArray(rec.options) ? rec.options : [];
      const options: TradeoffOption[] = [];
      for (const opt of rawOpts.slice(0, 3)) {
        if (opt && typeof opt === "object") {
          const o = opt as Record<string, unknown>;
          const label = String(o.label ?? "").trim();
          const rationale = String(o.rationale ?? "").trim();
          if (label) {
            options.push({ label, rationale });
          }
        }
      }
      const rawRecIdx = rec.recommended_index;
      const recIdx =
        typeof rawRecIdx === "number" &&
        Number.isInteger(rawRecIdx) &&
        rawRecIdx >= 0 &&
        rawRecIdx < options.length
          ? rawRecIdx
          : null;
      out.push({
        id: String(rec.id ?? idDefault).trim() || idDefault,
        topic: String(rec.topic ?? topicDefault).trim() || topicDefault,
        question,
        options,
        recommended_index: recIdx,
      });
    }
  });

  if (out.length === 0 && fallbackDefault) {
    out.push({
      id: "q1",
      topic: "Tradeoff 1",
      question: "Confirm preferred tradeoff direction.",
      options: [],
      recommended_index: null,
    });
  }
  return out;
}

export function getDomain(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return url;
  }
}

export function formatDurationMs(ms: number): string {
  if (!Number.isFinite(ms) || ms <= 0) return "0.0s";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function extractEvidenceEntries(steps: StepCard[]): EvidenceEntry[] {
  const research = steps.find((s) => s.node === "research_grounding");
  if (!research) return [];
  const items = Array.isArray(research.raw_payload.evidence_items)
    ? (research.raw_payload.evidence_items as Array<Record<string, unknown>>)
    : [];
  const out: EvidenceEntry[] = [];
  const seen = new Set<string>();

  for (const item of items) {
    if (Array.isArray(item.results)) {
      for (const r of item.results as Array<Record<string, unknown>>) {
        const url = String(r.url ?? "").trim();
        if (!url || seen.has(url)) continue;
        seen.add(url);
        const cleanContent = String(r.content ?? "")
          .replace(/<\/?untrusted_source[^>]*>/gi, "")
          .trim();
        out.push({
          url,
          title: String(r.title ?? getDomain(url)),
          snippet: cleanContent.slice(0, 280),
          sourceType: String(item.tool ?? "search"),
        });
      }
    } else if (item.tool === "jina_fetch" && item.url) {
      const url = String(item.url).trim();
      if (!url || seen.has(url)) continue;
      seen.add(url);
      const cleanContent = String(item.content ?? "")
        .replace(/<\/?untrusted_source[^>]*>/gi, "")
        .trim();
      out.push({
        url,
        title: getDomain(url),
        snippet: cleanContent.slice(0, 280),
        sourceType: "fetch_url",
      });
    } else if (item.tool === "github_read" && item.url) {
      const url = String(item.url).trim();
      if (!url || seen.has(url)) continue;
      seen.add(url);
      out.push({
        url,
        title: `GitHub: ${String(item.repo ?? "")}`,
        snippet: String(item.readme ?? "")
          .replace(/<\/?untrusted_source[^>]*>/gi, "")
          .trim()
          .slice(0, 280),
        sourceType: "github_read",
      });
    }
  }
  return out;
}
