"use client";

import { Card, Icon } from "@/components/ui";
import type { AnalysisStage } from "@/lib/types";

const STEPS: { stage: AnalysisStage; label: string; detail: string }[] = [
  { stage: "extracting_cv", label: "Reading your CV", detail: "Text, roles, dates and skills, line by line" },
  { stage: "reading_job", label: "Reading the job", detail: "Splitting the job into single requirements" },
  { stage: "matching", label: "Matching requirements", detail: "Finding a quote in your CV for each one" },
  { stage: "writing_report", label: "Writing the report", detail: "Scores, strengths, gaps and advice" },
];

export function ProgressStepper({
  stage,
  elapsedMs,
  slowStart,
}: {
  stage: AnalysisStage | null;
  elapsedMs: number;
  slowStart: boolean;
}) {
  const current = stage === "done" ? STEPS.length : Math.max(0, STEPS.findIndex((s) => s.stage === stage));
  const seconds = Math.round(elapsedMs / 1000);
  return (
    <Card className="mx-auto w-full max-w-xl p-5 sm:p-6">
      <section aria-labelledby="progress-heading" className="flex flex-col gap-6">
        <div className="flex items-end justify-between gap-4">
          <h2 id="progress-heading" className="text-lg font-semibold">
            Analysing…
          </h2>
          <p className="text-sm tabular-nums text-ink-3">Elapsed: {seconds} s</p>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-line" aria-hidden="true">
          <div
            className="h-full rounded-full bg-accent transition-[width] duration-700 ease-out"
            style={{ width: `${Math.max(6, ((current + 0.5) / STEPS.length) * 100)}%` }}
          />
        </div>
        <ol className="flex flex-col" aria-live="polite">
          {STEPS.map((s, i) => {
            const state = i < current ? "done" : i === current ? "current" : "waiting";
            return (
              <li
                key={s.stage}
                aria-current={state === "current" ? "step" : undefined}
                className="relative flex gap-4 pb-5 last:pb-0"
              >
                {i < STEPS.length - 1 ? (
                  <span
                    aria-hidden="true"
                    className={`absolute left-[13px] top-7 h-[calc(100%-1.75rem)] w-px ${i < current ? "bg-accent" : "bg-line"}`}
                  />
                ) : null}
                <span
                  aria-hidden="true"
                  className={`relative grid h-7 w-7 shrink-0 place-items-center rounded-full border transition-colors duration-500 ${
                    state === "done"
                      ? "border-accent bg-accent text-white"
                      : state === "current"
                        ? "border-accent bg-card text-accent"
                        : "border-line-2 bg-card text-ink-3"
                  }`}
                >
                  {state === "done" ? (
                    <Icon.Check className="h-3.5 w-3.5" />
                  ) : state === "current" ? (
                    <span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-accent/25 border-t-accent" />
                  ) : (
                    <span className="text-xs">{i + 1}</span>
                  )}
                </span>
                <span className="flex flex-col gap-0.5 pt-0.5">
                  <span className={`text-[15px] ${state === "waiting" ? "text-ink-3" : "font-medium"}`}>
                    {s.label}
                    <span className="sr-only"> ({state})</span>
                  </span>
                  <span className="text-sm text-ink-3">{s.detail}</span>
                </span>
              </li>
            );
          })}
        </ol>
        {slowStart ? (
          <p className="rounded-lg bg-indirect-soft px-4 py-3 text-sm text-indirect" role="status">
            The server was asleep and is starting up. This first request can take up to a minute.
          </p>
        ) : null}
      </section>
    </Card>
  );
}
