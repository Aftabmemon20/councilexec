"use client";

import React, { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import type {
  SteerAnswer,
  SteerSubmissionPayload,
  TradeoffQuestion,
} from "@/lib/types";

interface TradeoffStepperProps {
  questions: TradeoffQuestion[];
  isStreaming: boolean;
  onSubmit: (payload: SteerSubmissionPayload) => void;
}

interface QuestionDraft {
  selectedOption: string | null;
  customNote: string;
  skipped: boolean;
}

const EMPTY_DRAFT: QuestionDraft = {
  selectedOption: null,
  customNote: "",
  skipped: false,
};

const SLIDE_VARIANTS = {
  enter: (dir: number) => ({
    x: dir >= 0 ? 28 : -28,
    opacity: 0,
  }),
  center: {
    x: 0,
    opacity: 1,
  },
  exit: (dir: number) => ({
    x: dir >= 0 ? -28 : 28,
    opacity: 0,
  }),
};

function summarizeDraftChoice(draft: QuestionDraft): {
  answered: boolean;
  shortLabel: string;
} {
  const selected = draft.selectedOption?.trim() || "";
  const note = draft.customNote.trim();
  if (selected && note) {
    return { answered: true, shortLabel: `${selected} (+ note)` };
  }
  if (selected) {
    return { answered: true, shortLabel: selected };
  }
  if (note) {
    return { answered: true, shortLabel: note };
  }
  return {
    answered: false,
    shortLabel: draft.skipped ? "Skipped" : "Balanced default",
  };
}

export default function TradeoffStepper({
  questions,
  isStreaming,
  onSubmit,
}: TradeoffStepperProps) {
  const safeQuestions: TradeoffQuestion[] =
    questions.length > 0
      ? questions
      : [
          {
            id: "q1",
            topic: "Tradeoff 1",
            question: "Confirm preferred tradeoff direction.",
            options: [],
            recommended_index: null,
          },
        ];

  const [activeIndex, setActiveIndex] = useState(0);
  const [direction, setDirection] = useState(1);
  const [drafts, setDrafts] = useState<Record<string, QuestionDraft>>({});

  const boundedIdx = Math.min(activeIndex, safeQuestions.length - 1);
  const activeQuestion = safeQuestions[boundedIdx];
  const activeDraft = drafts[activeQuestion.id] ?? EMPTY_DRAFT;
  const isLastSlide = boundedIdx === safeQuestions.length - 1;

  function goToSlide(targetIdx: number) {
    const clamped = Math.max(0, Math.min(safeQuestions.length - 1, targetIdx));
    if (clamped === boundedIdx) return;
    setDirection(clamped > boundedIdx ? 1 : -1);
    setActiveIndex(clamped);
  }

  function selectOption(questionId: string, label: string) {
    setDrafts((prev) => {
      const cur = prev[questionId] ?? EMPTY_DRAFT;
      return {
        ...prev,
        [questionId]: {
          ...cur,
          selectedOption: label,
          skipped: false,
        },
      };
    });
  }

  function updateCustomNote(questionId: string, value: string) {
    setDrafts((prev) => {
      const cur = prev[questionId] ?? EMPTY_DRAFT;
      return {
        ...prev,
        [questionId]: {
          ...cur,
          customNote: value,
          skipped: value.trim() ? false : cur.skipped,
        },
      };
    });
  }

  function handleSkip() {
    const qId = activeQuestion.id;
    setDrafts((prev) => ({
      ...prev,
      [qId]: {
        selectedOption: null,
        customNote: "",
        skipped: true,
      },
    }));
    if (!isLastSlide) {
      setDirection(1);
      setActiveIndex((idx) => Math.min(safeQuestions.length - 1, idx + 1));
    }
  }

  function handleFinalSubmit() {
    if (isStreaming) return;
    const answers: SteerAnswer[] = safeQuestions.map((q) => {
      const draft = drafts[q.id] ?? EMPTY_DRAFT;
      const selected = draft.selectedOption?.trim() || null;
      const note = draft.customNote.trim() || null;
      const decision =
        selected && note
          ? `${selected} — ${note}`
          : selected ?? note ?? "Balanced default (skipped)";
      return {
        question_id: q.id,
        topic: q.topic,
        question: q.question,
        selected_option: selected,
        custom_note: note,
        decision,
      };
    });

    const steering_text = answers
      .map((a, idx) => {
        const qLabel = (a.question_id || `q${idx + 1}`).toUpperCase();
        return `${qLabel} -> ${a.decision} [${a.topic ?? qLabel}]`;
      })
      .join("\n");

    onSubmit({ answers, steering_text });
  }

  return (
    <motion.section
      initial={{ opacity: 0, y: 14, scale: 0.985 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={{ opacity: 0, scale: 0.98 }}
      transition={{ type: "spring", stiffness: 320, damping: 28 }}
      aria-label="Gate 1 Tradeoff Wizard"
      className="floating-frost rounded-2xl max-w-[620px] w-full p-7 border-sem-amber/35 animate-amber-pulse space-y-5"
    >
      {/* Header: Pulsing Amber Dot + Checkpoint Status + Clickable Progress Pills */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="w-2 h-2 rounded-full bg-sem-amber animate-pulse shrink-0" />
          <span className="font-mono text-[11px] uppercase tracking-[0.08em] text-sem-amber font-medium truncate">
            CHECKPOINT PAUSED IN NEON POSTGRES · DECISION {boundedIdx + 1} OF{" "}
            {safeQuestions.length}
          </span>
        </div>

        <div
          className="flex items-center gap-1.5 shrink-0"
          role="tablist"
          aria-label="Tradeoff questions"
        >
          {safeQuestions.map((q, idx) => {
            const draft = drafts[q.id] ?? EMPTY_DRAFT;
            const { answered } = summarizeDraftChoice(draft);
            const isCurrent = idx === boundedIdx;
            return (
              <button
                key={q.id}
                type="button"
                role="tab"
                aria-selected={isCurrent}
                aria-label={`Decision ${idx + 1}: ${q.topic}`}
                onClick={() => goToSlide(idx)}
                title={`${q.topic}`}
                className={`h-1.5 rounded-full transition-all cursor-pointer ${
                  isCurrent
                    ? "w-7 bg-sem-indigo shadow-[0_0_10px_rgba(99,102,241,0.6)]"
                    : answered
                      ? "w-5 bg-sem-indigo/50 hover:bg-sem-indigo/80"
                      : "w-5 bg-white/[0.12] hover:bg-white/[0.25]"
                }`}
              />
            );
          })}
        </div>
      </div>

      {/* Sliding Question Body */}
      <div className="overflow-hidden">
        <AnimatePresence mode="wait" custom={direction}>
          <motion.div
            key={activeQuestion.id}
            custom={direction}
            variants={SLIDE_VARIANTS}
            initial="enter"
            animate="center"
            exit="exit"
            transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
            className="space-y-4"
          >
            <div className="space-y-2">
              {activeQuestion.topic && (
                <span className="inline-flex items-center px-2.5 py-0.5 rounded-full font-mono text-[10.5px] uppercase tracking-wider bg-white/[0.05] border border-white/[0.08] text-[#A1A1AA]">
                  {activeQuestion.topic}
                </span>
              )}
              <h3 className="text-[20px] font-semibold tracking-[-0.02em] leading-[1.35] text-[#FAFAFA]">
                {activeQuestion.question}
              </h3>
            </div>

            {/* Option Cards */}
            {activeQuestion.options.length > 0 && (
              <div className="space-y-2.5">
                {activeQuestion.options.map((opt, optIdx) => {
                  const isSelected = activeDraft.selectedOption === opt.label;
                  const isRecommended =
                    activeQuestion.recommended_index === optIdx;
                  return (
                    <button
                      key={`${activeQuestion.id}-${optIdx}`}
                      type="button"
                      onClick={() => selectOption(activeQuestion.id, opt.label)}
                      className={`w-full text-left p-4 rounded-xl border transition-all cursor-pointer space-y-1.5 ${
                        isSelected
                          ? "border-sem-indigo bg-sem-indigo/10 shadow-[0_0_24px_-10px_rgba(99,102,241,0.55)]"
                          : "border-white/[0.08] bg-white/[0.02] hover:border-white/[0.18] hover:bg-white/[0.04]"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[14px] font-medium text-[#FAFAFA]">
                          {opt.label}
                        </span>
                        {isRecommended && (
                          <span className="shrink-0 px-2 py-0.5 rounded-full font-mono text-[10px] uppercase tracking-wider bg-sem-emerald/15 border border-sem-emerald/35 text-sem-emerald font-semibold">
                            RECOMMENDED
                          </span>
                        )}
                      </div>
                      {opt.rationale && (
                        <p className="text-[12.5px] text-[#A1A1AA] leading-relaxed">
                          {opt.rationale}
                        </p>
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            {/* Dedicated Custom Stance Input */}
            <div>
              <input
                type="text"
                value={activeDraft.customNote}
                onChange={(e) =>
                  updateCustomNote(activeQuestion.id, e.target.value)
                }
                placeholder="Or write custom guidance..."
                className="w-full rounded-xl bg-canvas-base/70 border border-white/[0.09] focus:border-sem-indigo/60 focus:outline-none px-4 py-2.5 text-[13px] text-[#FAFAFA] placeholder:text-[#71717A] transition-colors"
              />
            </div>
          </motion.div>
        </AnimatePresence>
      </div>

      {/* Compact Summary Strip on Last Slide */}
      {isLastSlide && safeQuestions.length > 1 && (
        <div className="pt-2 border-t border-white/[0.07] flex flex-wrap items-center gap-1.5">
          {safeQuestions.map((q, idx) => {
            const draft = drafts[q.id] ?? EMPTY_DRAFT;
            const { shortLabel } = summarizeDraftChoice(draft);
            return (
              <button
                key={q.id}
                type="button"
                onClick={() => goToSlide(idx)}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] font-mono text-[10.5px] text-[#A1A1AA] cursor-pointer transition-colors"
              >
                <span className="text-[#71717A]">Q{idx + 1}:</span>
                <span className="text-[#FAFAFA] truncate max-w-[160px]">
                  {shortLabel}
                </span>
              </button>
            );
          })}
        </div>
      )}

      {/* Footer Actions */}
      <div className="pt-2 flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={boundedIdx === 0 || isStreaming}
            onClick={() => goToSlide(boundedIdx - 1)}
            className="px-3.5 py-2 rounded-full text-xs font-medium bg-white/[0.04] hover:bg-white/[0.08] disabled:opacity-35 disabled:cursor-not-allowed border border-white/[0.08] text-[#A1A1AA] hover:text-[#FAFAFA] transition-colors cursor-pointer"
          >
            Back
          </button>
          <button
            type="button"
            disabled={isStreaming}
            onClick={handleSkip}
            className="px-3 py-2 rounded-full text-xs font-mono text-[#71717A] hover:text-[#FAFAFA] transition-colors cursor-pointer"
          >
            Skip
          </button>
        </div>

        {isLastSlide ? (
          <button
            type="button"
            disabled={isStreaming}
            onClick={handleFinalSubmit}
            className="px-5 py-2 rounded-full text-xs font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] disabled:bg-zinc-800 disabled:text-zinc-500 text-[#06070B] transition-colors cursor-pointer shadow-[0_8px_24px_-8px_rgba(255,255,255,0.4)]"
          >
            {isStreaming ? "Resuming…" : "Resume → Neutral Judge"}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => goToSlide(boundedIdx + 1)}
            className="px-5 py-2 rounded-full text-xs font-semibold bg-[#FAFAFA] hover:bg-[#E4E4E7] text-[#06070B] transition-colors cursor-pointer shadow-[0_8px_24px_-8px_rgba(255,255,255,0.4)]"
          >
            Next Decision →
          </button>
        )}
      </div>
    </motion.section>
  );
}
