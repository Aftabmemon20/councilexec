"use client";

import React, { useEffect, useRef } from "react";

export default function InteractiveDotCanvas() {
  const layerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = layerRef.current;
    if (!el || typeof window === "undefined") return;

    const prefersReducedMotion = window.matchMedia(
      "(prefers-reduced-motion: reduce)"
    ).matches;

    let targetX = window.innerWidth * 0.5;
    let targetY = window.innerHeight * 0.4;
    let curX = targetX;
    let curY = targetY;
    let rafId = 0;

    function applyVars(x: number, y: number) {
      if (!el) return;
      const w = Math.max(1, window.innerWidth);
      const h = Math.max(1, window.innerHeight);
      const px = prefersReducedMotion ? 0 : ((x / w) - 0.5) * -14;
      const py = prefersReducedMotion ? 0 : ((y / h) - 0.5) * -14;
      el.style.setProperty("--mx", `${x.toFixed(1)}px`);
      el.style.setProperty("--my", `${y.toFixed(1)}px`);
      el.style.setProperty("--px", `${px.toFixed(2)}px`);
      el.style.setProperty("--py", `${py.toFixed(2)}px`);
    }

    applyVars(curX, curY);

    function tick() {
      const dx = targetX - curX;
      const dy = targetY - curY;
      curX += dx * 0.14;
      curY += dy * 0.14;
      applyVars(curX, curY);

      if (Math.abs(dx) > 0.25 || Math.abs(dy) > 0.25) {
        rafId = window.requestAnimationFrame(tick);
      } else {
        rafId = 0;
      }
    }

    function handlePointerMove(e: PointerEvent) {
      targetX = e.clientX;
      targetY = e.clientY;
      if (prefersReducedMotion) {
        curX = targetX;
        curY = targetY;
        applyVars(curX, curY);
        return;
      }
      if (!rafId) {
        rafId = window.requestAnimationFrame(tick);
      }
    }

    window.addEventListener("pointermove", handlePointerMove, { passive: true });
    return () => {
      window.removeEventListener("pointermove", handlePointerMove);
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, []);

  return (
    <div
      ref={layerRef}
      aria-hidden="true"
      className="pointer-events-none fixed inset-0 z-0 overflow-hidden"
      style={
        {
          "--mx": "50vw",
          "--my": "40vh",
          "--px": "0px",
          "--py": "0px",
          contain: "strict",
          transform: "translateZ(0)",
        } as React.CSSProperties
      }
    >
      {/* Ambient radial blur orbs (subtle depth) */}
      <div className="absolute -top-32 left-[14%] h-[420px] w-[420px] rounded-full bg-indigo-500/[0.06] blur-[130px]" />
      <div className="absolute top-[28%] right-[10%] h-[380px] w-[380px] rounded-full bg-cyan-400/[0.04] blur-[130px]" />
      <div className="absolute -bottom-36 left-[42%] h-[400px] w-[400px] rounded-full bg-violet-500/[0.05] blur-[130px]" />

      {/* Breathing base dot glow */}
      <div className="absolute inset-0 dot-glow-layer" />

      {/* Cursor-reactive glowing & subtly shifting dot grid */}
      <div
        className="absolute -inset-6 will-change-transform"
        style={{
          transform: "translate3d(var(--px), var(--py), 0)",
          backgroundImage:
            "radial-gradient(rgba(165, 180, 252, 0.38) 1px, transparent 1px)",
          backgroundSize: "22px 22px",
          maskImage:
            "radial-gradient(170px circle at var(--mx) var(--my), rgba(0,0,0,0.85) 0%, rgba(0,0,0,0.28) 45%, transparent 78%)",
          WebkitMaskImage:
            "radial-gradient(170px circle at var(--mx) var(--my), rgba(0,0,0,0.85) 0%, rgba(0,0,0,0.28) 45%, transparent 78%)",
        }}
      />

      {/* Soft cursor reflection sheen */}
      <div
        className="absolute inset-0"
        style={{
          background:
            "radial-gradient(240px circle at var(--mx) var(--my), rgba(56, 189, 248, 0.045), rgba(99, 102, 241, 0.025) 45%, transparent 72%)",
        }}
      />
    </div>
  );
}
