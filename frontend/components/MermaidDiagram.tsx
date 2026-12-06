"use client";

import React, { useEffect, useId, useRef, useState } from "react";

interface Props {
  code: string;
  embedded?: boolean;
  onExpand?: () => void;
}

const MERMAID_EDGE_LABEL_RE =
  /((?:<)?(?:-\.+-|-{2,}|={2,})(?:[>ox])?)\s*\|([^|\r\n]+)\|/g;
const MERMAID_EDGE_SPECIAL_CHARS_RE = /[()\[\]{}<>:;&]/;
const MERMAID_STYLE_LINE_RE = /^\s*(?:style|classDef)\b/i;
const MERMAID_FILL_RE = /\bfill\s*:\s*([^,\s;]+)/gi;

function isLightColor(token: string): boolean {
  const c = token.trim().toLowerCase();
  if (
    c === "white" ||
    c.startsWith("light") ||
    [
      "aliceblue",
      "antiquewhite",
      "azure",
      "beige",
      "bisque",
      "blanchedalmond",
      "cornsilk",
      "floralwhite",
      "ghostwhite",
      "honeydew",
      "ivory",
      "lavender",
      "lavenderblush",
      "lemonchiffon",
      "linen",
      "mintcream",
      "mistyrose",
      "moccasin",
      "oldlace",
      "papayawhip",
      "peachpuff",
      "seashell",
      "snow",
      "wheat",
      "whitesmoke",
    ].includes(c)
  ) {
    return true;
  }
  const hexMatch = c.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/);
  if (!hexMatch) return false;
  let hex = hexMatch[1];
  if (hex.length === 3) {
    hex = hex
      .split("")
      .map((ch) => ch + ch)
      .join("");
  }
  const r = parseInt(hex.slice(0, 2), 16) / 255;
  const g = parseInt(hex.slice(2, 4), 16) / 255;
  const b = parseInt(hex.slice(4, 6), 16) / 255;
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.35;
}

export function sanitizeMermaid(raw: string): string {
  const cleaned = (raw || "")
    .trim()
    .replace(/^```(?:mermaid)?\s*/, "")
    .replace(/\s*```$/, "")
    .trim();
  if (!cleaned) return "";

  const edgeQuoted = cleaned.replace(
    MERMAID_EDGE_LABEL_RE,
    (full, arrow: string, rawLabel: string) => {
      const label = rawLabel.trim();
      if (label.length >= 2 && label.startsWith('"') && label.endsWith('"')) {
        return `${arrow}|${label}|`;
      }
      if (MERMAID_EDGE_SPECIAL_CHARS_RE.test(label)) {
        const escaped = label.replace(/"/g, "#quot;");
        return `${arrow}|"${escaped}"|`;
      }
      return full;
    }
  );

  // Replace light-mode pastel fills in style/classDef with dark surface so #FAFAFA text stays legible
  return edgeQuoted
    .split("\n")
    .map((line) => {
      if (!MERMAID_STYLE_LINE_RE.test(line)) return line;
      let updated = line.replace(MERMAID_FILL_RE, (m, colorVal: string) =>
        isLightColor(colorVal) ? "fill:#141722" : m
      );
      if (updated !== line && !/\bcolor\s*:/i.test(updated)) {
        updated = `${updated},color:#FAFAFA`;
      }
      return updated;
    })
    .join("\n");
}

export default function MermaidDiagram({
  code,
  embedded = false,
  onExpand,
}: Props) {
  const uid = useId().replace(/:/g, "");
  const renderCountRef = useRef(0);
  const svgContainerRef = useRef<HTMLDivElement | null>(null);
  const [svg, setSvg] = useState<string>("");
  const [renderError, setRenderError] = useState<string | null>(null);
  const [showRaw, setShowRaw] = useState(false);
  const [zoom, setZoom] = useState(1);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let cancelled = false;
    async function renderChart() {
      try {
        const mermaid = (await import("mermaid")).default;
        mermaid.initialize({
          startOnLoad: false,
          theme: "base",
          themeVariables: {
            darkMode: true,
            background: "#06070B",
            primaryColor: "#141722",
            primaryTextColor: "#FAFAFA",
            primaryBorderColor: "#3F3F46",
            lineColor: "#6366F1",
            secondaryColor: "#0E1017",
            tertiaryColor: "#141722",
            edgeLabelBackground: "#0E1017",
            fontFamily: "var(--font-mono), ui-monospace, monospace",
            fontSize: "12px",
          },
          securityLevel: "strict",
          suppressErrorRendering: true,
        });
        renderCountRef.current += 1;
        const chartId = `m_${uid}_${renderCountRef.current}`;
        const sanitizedCode = sanitizeMermaid(code);
        const { svg: outSvg } = await mermaid.render(chartId, sanitizedCode);
        if (!cancelled) {
          setSvg(outSvg);
          setRenderError(null);
        }
      } catch (err) {
        if (!cancelled) {
          setSvg("");
          setRenderError(
            err instanceof Error ? err.message : "Mermaid syntax warning"
          );
        }
      }
    }
    if (code?.trim()) {
      void renderChart();
    }
    return () => {
      cancelled = true;
    };
  }, [code, uid]);

  // Animate rendered SVG <path> elements with a crisp 0.8s stroke-dashoffset reveal on mount
  useEffect(() => {
    if (!svg || showRaw || renderError || !svgContainerRef.current) return;
    if (
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }

    const paths = svgContainerRef.current.querySelectorAll("path");
    paths.forEach((pathEl) => {
      try {
        const len = pathEl.getTotalLength();
        if (!Number.isFinite(len) || len <= 0) return;
        pathEl.style.strokeDasharray = `${len}`;
        pathEl.style.strokeDashoffset = `${len}`;
        pathEl.style.transition = "none";
        // Force style flush
        pathEl.getBoundingClientRect();
        pathEl.style.transition =
          "stroke-dashoffset 0.8s cubic-bezier(0.22, 1, 0.36, 1)";
        pathEl.style.strokeDashoffset = "0";
      } catch {
        // Ignore paths that don't support getTotalLength
      }
    });
  }, [svg, showRaw, renderError]);

  async function handleCopyMermaid() {
    if (!code || typeof navigator === "undefined") return;
    await navigator.clipboard.writeText(code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  }

  if (!code?.trim()) {
    return null;
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span
            className={`w-1.5 h-1.5 rounded-full ${
              renderError ? "bg-sem-amber" : "bg-sem-emerald"
            }`}
          />
          <span className="text-[11px] font-mono uppercase tracking-wider text-[#71717A]">
            {renderError
              ? "Mermaid Syntax Fallback"
              : "Architecture Topology SVG"}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          {embedded && onExpand && (
            <button
              type="button"
              onClick={onExpand}
              className="px-3 py-1 rounded-full text-[11px] font-mono bg-white/[0.05] hover:bg-white/[0.1] text-[#FAFAFA] border border-white/[0.1] cursor-pointer transition-colors"
            >
              Expand Blueprint ↗
            </button>
          )}

          {!embedded && !showRaw && !renderError && svg && (
            <div className="inline-flex items-center rounded-full border border-white/[0.08] bg-white/[0.04] font-mono text-[11px] text-[#A1A1AA]">
              <button
                type="button"
                onClick={() =>
                  setZoom((z) => Math.max(0.6, Number((z - 0.15).toFixed(2))))
                }
                className="px-2.5 py-1 hover:text-[#FAFAFA] cursor-pointer"
                title="Zoom out"
              >
                -
              </button>
              <button
                type="button"
                onClick={() => setZoom(1)}
                className="px-2.5 py-1 border-x border-white/[0.08] hover:text-[#FAFAFA] tabular-nums cursor-pointer"
                title="Reset zoom"
              >
                {Math.round(zoom * 100)}%
              </button>
              <button
                type="button"
                onClick={() =>
                  setZoom((z) => Math.min(1.75, Number((z + 0.15).toFixed(2))))
                }
                className="px-2.5 py-1 hover:text-[#FAFAFA] cursor-pointer"
                title="Zoom in"
              >
                +
              </button>
            </div>
          )}

          {!embedded && (
            <>
              <button
                type="button"
                onClick={() => void handleCopyMermaid()}
                className="px-3 py-1 rounded-full text-[11px] font-mono bg-white/[0.04] hover:bg-white/[0.09] text-[#A1A1AA] hover:text-[#FAFAFA] border border-white/[0.08] cursor-pointer transition-colors"
              >
                {copied ? "Copied" : "Copy"}
              </button>

              <button
                type="button"
                onClick={() => setShowRaw((prev) => !prev)}
                className="px-3 py-1 rounded-full text-[11px] font-mono bg-white/[0.04] hover:bg-white/[0.09] text-[#A1A1AA] hover:text-[#FAFAFA] border border-white/[0.08] cursor-pointer transition-colors"
              >
                {showRaw ? "View SVG" : "Raw Mermaid"}
              </button>
            </>
          )}
        </div>
      </div>

      {renderError && (
        <div className="text-xs font-mono text-amber-300 bg-amber-500/10 border border-amber-500/30 rounded-xl px-3.5 py-2.5">
          Mermaid Fallback (safe degradation): {renderError}
        </div>
      )}

      {showRaw || renderError || !svg ? (
        <pre className="font-mono text-[12px] bg-canvas-base/80 border border-white/[0.08] rounded-xl p-4 text-[#A1A1AA] overflow-x-auto leading-relaxed">
          {code}
        </pre>
      ) : (
        <div
          className={`bg-canvas-base/60 border border-white/[0.08] rounded-xl overflow-auto ${
            embedded ? "p-4" : "p-6"
          }`}
        >
          <div
            ref={svgContainerRef}
            className="flex justify-center origin-top transition-transform duration-150"
            style={{
              transform: embedded ? undefined : `scale(${zoom})`,
              transformOrigin: "top center",
            }}
            dangerouslySetInnerHTML={{ __html: svg }}
          />
        </div>
      )}
    </div>
  );
}
