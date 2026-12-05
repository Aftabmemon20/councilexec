/**
 * DOOR 1 — Zero Cold-Start Public Share Route!
 * Next.js Server Component queries Neon Postgres DIRECTLY (never calls Render FastAPI).
 */

import React from "react";
import { Pool } from "pg";
import ShareReportView from "@/components/ShareReportView";
import type { ArtifactState, VerificationState } from "@/lib/types";

export const dynamic = "force-dynamic";

const globalForPg = globalThis as unknown as { pgPool?: Pool };

function getNeonPool(): Pool | null {
  const url = process.env.DATABASE_URL;
  if (!url) return null;
  if (!globalForPg.pgPool) {
    globalForPg.pgPool = new Pool({
      connectionString: url,
      ssl: { rejectUnauthorized: false },
      max: 3,
    });
  }
  return globalForPg.pgPool;
}

interface SharedReportRow {
  spec_markdown: string;
  mermaid_code: string;
  citations_json: unknown;
  verification_summary: Record<string, unknown> | null;
  created_at: string;
  goal: string;
  total_tokens: number;
}

export default async function PublicSharePage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = await params;
  const pool = getNeonPool();

  if (!pool) {
    return (
      <main className="min-h-screen bg-[#09090B] text-[#FAFAFA] flex items-center justify-center px-6">
        <div className="max-w-md w-full rounded-xl bg-[#111114] border border-rose-500/35 p-6 space-y-2 text-center">
          <h1 className="text-sm font-semibold text-rose-300">
            DATABASE_URL missing in frontend/.env.local
          </h1>
          <p className="text-xs text-[#A1A1AA] leading-relaxed">
            Configure your Neon DATABASE_URL so public share links can read reports
            directly without waking the API backend.
          </p>
        </div>
      </main>
    );
  }

  let report: SharedReportRow | undefined;
  let queryError: string | null = null;
  try {
    const { rows } = await pool.query<SharedReportRow>(
      `SELECT r.spec_markdown, r.mermaid_code, r.citations_json, r.verification_summary,
              r.created_at, runs.goal, runs.total_tokens
       FROM reports r
       JOIN runs ON runs.id = r.run_id
       WHERE r.share_token = $1 AND r.is_public = true
       LIMIT 1;`,
      [token]
    );
    report = rows[0];
  } catch (err) {
    queryError = err instanceof Error ? err.message : "Database unavailable";
  }

  if (queryError) {
    return (
      <main className="min-h-screen bg-[#09090B] text-[#FAFAFA] flex items-center justify-center px-6">
        <div className="max-w-md w-full rounded-xl bg-[#111114] border border-rose-500/35 p-6 space-y-2 text-center">
          <h1 className="text-sm font-semibold text-rose-300">
            Share Store Temporarily Unavailable
          </h1>
          <p className="text-xs text-[#71717A] font-mono break-all">{queryError}</p>
        </div>
      </main>
    );
  }

  if (!report) {
    return (
      <main className="min-h-screen bg-[#09090B] text-[#FAFAFA] flex items-center justify-center px-6">
        <div className="max-w-md w-full rounded-xl bg-[#111114] border border-white/[0.08] p-6 space-y-2 text-center">
          <h1 className="text-sm font-semibold text-[#FAFAFA]">
            Report Not Found or Private
          </h1>
          <p className="text-xs text-[#A1A1AA] leading-relaxed">
            This share link does not exist or has been set to private by its owner.
          </p>
        </div>
      </main>
    );
  }

  const citations: string[] = Array.isArray(report.citations_json)
    ? (report.citations_json as string[])
    : [];
  const ver = report.verification_summary || {};
  const mode = String(ver.mode ?? "architecture_spec");
  const verifiedCount = Number(ver.verified_urls_count ?? citations.length);
  const unverifiedList = Array.isArray(ver.unverified_urls)
    ? (ver.unverified_urls as string[])
    : [];
  const totalChecked = verifiedCount + unverifiedList.length;

  const artifact: ArtifactState = {
    share_token: token,
    mode,
    title: report.goal,
    spec_markdown: report.spec_markdown,
    mermaid_code:
      report.mermaid_code && report.mermaid_code.trim().length > 0
        ? report.mermaid_code
        : null,
    citations,
  };

  const verification: VerificationState = {
    grounding_ratio:
      typeof ver.grounding_ratio === "number"
        ? ver.grounding_ratio
        : totalChecked > 0
          ? verifiedCount / totalChecked
          : citations.length > 0
            ? 1
            : 0,
    verified_urls: citations,
    unverified_urls: unverifiedList,
    mermaid_valid:
      typeof ver.mermaid_valid === "boolean" ? ver.mermaid_valid : null,
    mermaid_skipped: Boolean(ver.mermaid_skipped),
    mermaid_repair_used: Boolean(ver.mermaid_repair_used),
  };

  const createdAtLabel = new Date(report.created_at).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });

  return (
    <ShareReportView
      artifact={artifact}
      verification={verification}
      totalTokens={Number(report.total_tokens ?? 0)}
      createdAtLabel={createdAtLabel}
    />
  );
}
