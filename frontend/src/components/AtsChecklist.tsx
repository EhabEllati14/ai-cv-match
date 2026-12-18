"use client";

import { useState } from "react";

import { Icon, ScoreRing, focusRing } from "@/components/ui";
import type { GenerationView } from "@/lib/types";

export function QaBadge({ gen }: { gen: GenerationView }) {
  if (!gen.qa) return null;
  const label = gen.qa.passed ? (gen.repaired ? "Facts checked · some wording restored" : "Facts checked · passed") : "Fact check failed";
  return (
    <p
      className={`inline-flex w-fit items-center gap-1.5 rounded-full px-3 py-1 text-xs font-medium ${
        gen.qa.passed ? "bg-proven-soft text-proven" : "bg-missing-soft text-missing"
      }`}
    >
      {gen.qa.passed ? <Icon.Shield className="h-3.5 w-3.5" /> : <Icon.Alert className="h-3.5 w-3.5" />}
      {label}
    </p>
  );
}

type Check = NonNullable<GenerationView["ats"]>["checks"][number];

function CheckRow({ c }: { c: Check }) {
  return (
    <li className="flex items-start justify-between gap-3 py-2 text-sm">
      <span className="flex items-start gap-2.5">
        <span
          aria-hidden="true"
          className={`mt-0.5 grid h-4.5 w-4.5 shrink-0 place-items-center rounded-full ${
            c.passed ? "bg-proven-soft text-proven" : "bg-missing-soft text-missing"
          }`}
        >
          {c.passed ? <Icon.Check className="h-3 w-3" /> : <Icon.Cross className="h-3 w-3" />}
        </span>
        <span className={c.passed ? "text-ink-2" : "text-ink"}>
          <span className="sr-only">{c.passed ? "Passed:" : "Failed:"} </span>
          {c.label}
        </span>
      </span>
      <span className="shrink-0 text-xs tabular-nums text-ink-3">
        {c.points}/{c.weight}
      </span>
    </li>
  );
}

export function AtsChecklist({ gen }: { gen: GenerationView }) {
  const [showPassed, setShowPassed] = useState(false);
  if (!gen.ats) return null;
  const failed = gen.ats.checks.filter((c) => !c.passed);
  const passed = gen.ats.checks.filter((c) => c.passed);
  return (
    <section aria-labelledby={`ats-${gen.id}`} className="flex flex-col gap-4">
      <div className="flex items-center gap-4">
        <ScoreRing value={gen.ats.score} size={84} label="ATS readiness" />
        <div className="flex flex-col gap-1">
          <h3 id={`ats-${gen.id}`} aria-label={`ATS readiness: ${gen.ats.score} / 100`} className="font-semibold">
            ATS readiness
          </h3>
          <p className="text-xs leading-relaxed text-ink-3">{gen.ats_disclaimer}</p>
        </div>
      </div>
      {failed.length ? (
        <div className="flex flex-col">
          <p className="text-sm font-semibold text-missing">Needs attention</p>
          <ul className="divide-y divide-line">
            {failed.map((c) => (
              <CheckRow key={c.id} c={c} />
            ))}
          </ul>
        </div>
      ) : (
        <p className="flex items-center gap-2 rounded-lg bg-proven-soft px-3 py-2 text-sm text-proven">
          <Icon.Check />
          All {passed.length} checks passed.
        </p>
      )}
      <div className="flex flex-col">
        <button
          type="button"
          aria-expanded={showPassed}
          onClick={() => setShowPassed((v) => !v)}
          className={`flex items-center justify-between rounded py-1 text-sm font-semibold text-ink-3 hover:text-ink ${focusRing}`}
        >
          Passed checks ({passed.length})
          <Icon.Chevron className={`h-4 w-4 transition-transform duration-300 ${showPassed ? "rotate-180" : ""}`} />
        </button>
        <div className="accordion" data-open={showPassed || failed.length === 0}>
          <ul className="divide-y divide-line">
            {passed.map((c) => (
              <CheckRow key={c.id} c={c} />
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}
