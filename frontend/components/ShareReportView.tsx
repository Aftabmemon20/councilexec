"use client";

import React from "react";
import Link from "next/link";
import ArtifactCanvas from "@/components/ArtifactCanvas";
import type { ArtifactState, VerificationState } from "@/lib/types";

interface ShareReportViewProps {
  artifact: ArtifactState;
  verification: VerificationState;
  totalTokens: number;
  createdAtLabel: string;
}

export default function ShareReportView({
  artifact,
  verification,
  totalTokens,
  createdAtLabel,
}: ShareReportViewProps) {
  return (
    <div className="min-h-screen p-4 sm:p-6 space-y-6">
      <header className="max-w-[1100px] mx-auto h-[50px] floating-frost rounded-full px-5 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <Link
            href="/"
            className="flex items-center gap-2 text-xs font-semibold tracking-tight text-[#FAFAFA] hover:text-[#E4E4E7]"
          >
            <span className="w-6 h-6 rounded-full bg-[#FAFAFA] text-[#06070B] flex items-center justify-center font-mono text-[10px] font-bold">
              CE
            </span>
            <span>CouncilExec</span>
          </Link>
          <span className="text-[#71717A]">/</span>
          <span className="font-mono text-[11px] text-[#A1A1AA] truncate">
            Public Shared Spec
          </span>
        </div>

        <div className="flex items-center gap-2.5 font-mono text-[11px] text-[#71717A] tabular-nums shrink-0">
          <span>{totalTokens.toLocaleString()} tok</span>
          <span className="hidden sm:inline">·</span>
          <span className="hidden sm:inline">{createdAtLabel}</span>
        </div>
      </header>

      <main className="max-w-[960px] mx-auto pb-10">
        <ArtifactCanvas
          artifact={artifact}
          verification={verification}
          totals={{ tokens: totalTokens, latency_ms: 0, llm_calls: 0 }}
          readOnlyShare
        />
      </main>
    </div>
  );
}
