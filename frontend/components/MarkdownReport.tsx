import React from "react";

interface MarkdownReportProps {
  markdown: string;
  citations?: string[];
  onCitationClick?: (indexOneBased: number, url: string) => void;
  isStreaming?: boolean;
}

function renderInline(
  text: string,
  citations: string[],
  onCitationClick?: (indexOneBased: number, url: string) => void
): React.ReactNode[] {
  const tokenRegex =
    /(\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|`([^`]+)`|\*\*([^*]+)\*\*|\[(\d+)\]|(https?:\/\/[^\s)>]+))/g;

  const nodes: React.ReactNode[] = [];
  let lastIdx = 0;
  let match: RegExpExecArray | null;
  let keyCounter = 0;

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIdx) {
      nodes.push(text.slice(lastIdx, match.index));
    }

    const k = `tok_${keyCounter++}`;
    if (match[2] && match[3]) {
      nodes.push(
        <a
          key={k}
          href={match[3]}
          target="_blank"
          rel="noreferrer"
          className="text-[#FAFAFA] underline decoration-white/30 hover:decoration-sem-cyan underline-offset-4 transition-colors"
        >
          {match[2]}
        </a>
      );
    } else if (match[4] !== undefined) {
      const codeText = match[4];
      const isUnverified = codeText.includes("[UNVERIFIED]");
      nodes.push(
        <code
          key={k}
          className={
            isUnverified
              ? "px-1.5 py-0.5 rounded bg-rose-500/10 text-rose-300 border border-rose-500/30 font-mono text-[11px] font-medium"
              : "px-1.5 py-0.5 rounded bg-white/[0.06] border border-white/[0.09] text-[#FAFAFA] font-mono text-[12px]"
          }
        >
          {codeText}
        </code>
      );
    } else if (match[5] !== undefined) {
      nodes.push(
        <strong key={k} className="font-semibold text-[#FAFAFA]">
          {match[5]}
        </strong>
      );
    } else if (match[6] !== undefined) {
      const idxNum = Number(match[6]);
      const url =
        idxNum >= 1 && idxNum <= citations.length ? citations[idxNum - 1] : null;
      if (url && onCitationClick) {
        nodes.push(
          <button
            key={k}
            type="button"
            title={url}
            onClick={() => onCitationClick(idxNum, url)}
            className="inline-flex items-center px-1.5 py-px mx-0.5 rounded text-[11px] font-mono font-medium bg-sem-indigo/15 text-indigo-300 border border-sem-indigo/35 hover:border-sem-indigo hover:bg-sem-indigo/25 transition-colors cursor-pointer align-baseline"
          >
            [{idxNum}]
          </button>
        );
      } else if (url) {
        nodes.push(
          <a
            key={k}
            href={url}
            target="_blank"
            rel="noreferrer"
            title={url}
            className="inline-flex items-center px-1.5 py-px mx-0.5 rounded text-[11px] font-mono font-medium bg-sem-indigo/15 text-indigo-300 border border-sem-indigo/35 hover:border-sem-indigo transition-colors align-baseline"
          >
            [{idxNum}]
          </a>
        );
      } else {
        nodes.push(
          <span
            key={k}
            className="inline-flex items-center px-1.5 py-px mx-0.5 rounded text-[11px] font-mono bg-white/[0.04] border border-white/[0.08] text-[#71717A]"
          >
            [{idxNum}]
          </span>
        );
      }
    } else if (match[7]) {
      nodes.push(
        <a
          key={k}
          href={match[7]}
          target="_blank"
          rel="noreferrer"
          className="text-sem-cyan/90 hover:text-sem-cyan underline decoration-sem-cyan/30 underline-offset-4 break-all font-mono text-[12px]"
        >
          {match[7]}
        </a>
      );
    }

    lastIdx = match.index + match[0].length;
  }

  if (lastIdx < text.length) {
    nodes.push(text.slice(lastIdx));
  }
  return nodes;
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|")) return false;
  const cells = trimmed
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
  return cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c));
}

function splitTableRow(line: string): string[] {
  return line
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "")
    .split("|")
    .map((c) => c.trim());
}

export default function MarkdownReport({
  markdown,
  citations = [],
  onCitationClick,
  isStreaming = false,
}: MarkdownReportProps) {
  const lines = (markdown || "").replace(/\r\n/g, "\n").split("\n");
  const elements: React.ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    if (trimmed.startsWith("```")) {
      const lang = trimmed.slice(3).trim();
      const codeLines: string[] = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i += 1;
      }
      i += 1;
      elements.push(
        <div
          key={`code_${i}`}
          className="rounded-xl overflow-hidden border border-white/[0.08] bg-canvas-base/80"
        >
          {lang && (
            <div className="px-4 py-1.5 text-[10px] font-mono uppercase tracking-wider text-[#71717A] bg-white/[0.03] border-b border-white/[0.08]">
              {lang}
            </div>
          )}
          <pre className="p-4 text-[12.5px] font-mono text-[#FAFAFA]/90 overflow-x-auto leading-relaxed">
            {codeLines.join("\n")}
          </pre>
        </div>
      );
      continue;
    }

    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = splitTableRow(trimmed);
      i += 2;
      const bodyRows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim().includes("|") &&
        lines[i].trim() !== ""
      ) {
        bodyRows.push(splitTableRow(lines[i]));
        i += 1;
      }
      elements.push(
        <div key={`tbl_${i}`} className="overflow-x-auto py-1">
          <table className="w-full text-left text-[14px] border-collapse">
            <thead className="border-b border-white/[0.1]">
              <tr>
                {headers.map((h, hIdx) => (
                  <th
                    key={hIdx}
                    className="py-2.5 pr-4 font-mono text-[10.5px] uppercase tracking-[0.08em] text-[#71717A] whitespace-nowrap"
                  >
                    {renderInline(h, citations, onCitationClick)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-white/[0.06] text-[#D4D4D8]">
              {bodyRows.map((row, rIdx) => (
                <tr
                  key={rIdx}
                  className="hover:bg-white/[0.02] transition-colors"
                >
                  {headers.map((_, cIdx) => (
                    <td
                      key={cIdx}
                      className={`py-3 pr-4 align-top leading-[1.6] ${
                        cIdx === 0 ? "text-[#FAFAFA] font-medium" : "text-[#A1A1AA]"
                      }`}
                    >
                      {renderInline(row[cIdx] ?? "", citations, onCitationClick)}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
      continue;
    }

    const headingMatch = trimmed.match(/^(#{1,4})\s+(.*)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const content = renderInline(headingMatch[2], citations, onCitationClick);
      if (level === 1) {
        elements.push(
          <h1
            key={`h_${i}`}
            className="text-[20px] font-semibold tracking-[-0.02em] text-[#FAFAFA] pt-4 pb-1.5 border-b border-white/[0.08]"
          >
            {content}
          </h1>
        );
      } else if (level === 2) {
        elements.push(
          <h2
            key={`h_${i}`}
            className="text-[16px] font-semibold tracking-[-0.01em] text-[#FAFAFA] pt-4"
          >
            {content}
          </h2>
        );
      } else {
        elements.push(
          <h3
            key={`h_${i}`}
            className="text-[14.5px] font-semibold text-[#FAFAFA] pt-2.5"
          >
            {content}
          </h3>
        );
      }
      i += 1;
      continue;
    }

    if (trimmed.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i += 1;
      }
      elements.push(
        <blockquote
          key={`q_${i}`}
          className="border-l-2 border-sem-indigo/60 bg-white/[0.03] rounded-r-xl px-4 py-3 text-[14.5px] text-[#D4D4D8] space-y-1 leading-[1.7]"
        >
          {quoteLines.map((q, qIdx) => (
            <p key={qIdx}>{renderInline(q, citations, onCitationClick)}</p>
          ))}
        </blockquote>
      );
      continue;
    }

    if (/^[-*]\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*]\s+/, ""));
        i += 1;
      }
      elements.push(
        <ul
          key={`ul_${i}`}
          className="list-disc pl-5 space-y-2 text-[15px] text-[#D4D4D8]"
        >
          {items.map((item, idx) => (
            <li key={idx} className="leading-[1.7]">
              {renderInline(item, citations, onCitationClick)}
            </li>
          ))}
        </ul>
      );
      continue;
    }

    if (/^\d+\.\s+/.test(trimmed)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
        i += 1;
      }
      elements.push(
        <ol
          key={`ol_${i}`}
          className="list-decimal pl-5 space-y-2 text-[15px] text-[#D4D4D8]"
        >
          {items.map((item, idx) => (
            <li key={idx} className="leading-[1.7]">
              {renderInline(item, citations, onCitationClick)}
            </li>
          ))}
        </ol>
      );
      continue;
    }

    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].trim().startsWith("#") &&
      !lines[i].trim().startsWith("```") &&
      !lines[i].trim().startsWith(">") &&
      !/^[-*]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim()) &&
      !(
        lines[i].trim().includes("|") &&
        i + 1 < lines.length &&
        isTableSeparator(lines[i + 1])
      )
    ) {
      paraLines.push(lines[i].trim());
      i += 1;
    }
    elements.push(
      <p key={`p_${i}`} className="text-[15px] text-[#D4D4D8] leading-[1.7]">
        {renderInline(paraLines.join(" "), citations, onCitationClick)}
      </p>
    );
  }

  return (
    <div className="space-y-4">
      {elements}
      {isStreaming && (
        <span
          aria-hidden="true"
          className="inline-block w-[2px] h-[1.1em] align-middle bg-sem-cyan animate-cyan-caret"
        />
      )}
    </div>
  );
}
