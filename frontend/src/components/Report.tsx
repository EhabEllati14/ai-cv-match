"use client";

// AI-written text (requirements, quotes, assessment) can be Arabic or Hebrew while the interface
// stays English: each such text gets dir="auto"/<bdi> so it flows in its own direction (E2E-03, UI-20).
import { useState } from "react";

import { Card, Icon, STATUS_LABEL, ScoreRing, StatusPill, Tag, focusRing } from "@/components/ui";
import type { Report as ReportData, RequirementView, Status } from "@/lib/types";

const VERDICT_LABEL: Record<ReportData["verdict"], string> = {
  strong: "Strong match",
  good: "Good match",
  partial: "Partial match",
  weak: "Weak match",
};
const VERDICT_NOTE: Record<ReportData["verdict"], string> = {
  strong: "Your CV shows almost everything this job asks for.",
  good: "Your CV covers most of what matters for this job.",
  partial: "Several important requirements are not shown in your CV yet.",
  weak: "Your CV shows little of what this job asks for.",
};
// Quotes are exact CV lines; the list bullet in front of a line is not part of the evidence.
const LEADING_BULLET = /^[•▪◦·*\-–]\s*/;
const CATEGORY_LABEL: Record<string, string> = {
  technical_skills: "Technical skills",
  experience: "Experience",
  responsibilities: "Responsibilities",
  projects: "Projects",
  education: "Education",
  certifications: "Certifications",
  languages: "Languages",
  soft_skills: "Soft skills",
};

export function ScoreCard({ report }: { report: ReportData }) {
  const proven = report.requirements.filter((r) => r.status !== "missing").length;
  const mandatoryGaps = report.gaps.filter((g) => g.importance === "mandatory").length;
  return (
    <section aria-labelledby="score-heading" className="flex flex-col items-start gap-5 sm:flex-row sm:items-center sm:gap-7">
      <ScoreRing value={report.match_score} label="Job match score" />
      <div className="flex min-w-0 flex-col gap-2">
        <h2 id="score-heading" className="text-sm text-ink-3">
          Job match score{report.job ? <> for <bdi className="text-ink-2">{report.job.title}</bdi></> : null}
        </h2>
        <p className="text-2xl font-semibold leading-tight">{VERDICT_LABEL[report.verdict]}</p>
        <p className="max-w-md text-sm leading-relaxed text-ink-2">{VERDICT_NOTE[report.verdict]}</p>
        {report.verdict_capped_by_mandatory_gap ? (
          <p className="flex items-center gap-1.5 text-sm text-indirect">
            <Icon.Alert className="h-4 w-4 shrink-0" />
            The verdict is capped because a mandatory requirement is missing.
          </p>
        ) : null}
        <p className="mt-1 flex flex-wrap gap-x-5 gap-y-1 text-xs text-ink-3">
          <span>
            {proven} of {report.requirements.length} requirements shown in your CV
          </span>
          <span>{mandatoryGaps} mandatory gaps</span>
        </p>
      </div>
    </section>
  );
}

export function CategoryBars({ categories }: { categories: ReportData["categories"] }) {
  return (
    <section aria-labelledby="categories-heading" className="flex flex-col gap-4">
      <h2 id="categories-heading" className="text-sm font-semibold">
        By category
      </h2>
      <ul className="flex flex-col gap-3.5">
        {categories.map((c, i) => (
          <li key={c.category} className="flex flex-col gap-1.5">
            <div className="flex items-baseline justify-between gap-2 text-sm">
              <span className="text-ink-2">
                {CATEGORY_LABEL[c.category] ?? c.category}{" "}
                <span className="text-xs text-ink-3">({c.requirements_count})</span>
              </span>
              <span className="text-sm font-medium tabular-nums">{c.score}</span>
            </div>
            <div
              role="meter"
              aria-label={CATEGORY_LABEL[c.category] ?? c.category}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={c.score}
              className="h-2 w-full overflow-hidden rounded-full bg-line"
            >
              <div
                className={`h-full origin-left rounded-full [animation:var(--animate-grow)] ${
                  c.score >= 70 ? "bg-proven" : c.score >= 40 ? "bg-indirect" : "bg-missing"
                }`}
                style={{ width: `${c.score}%`, animationDelay: `${i * 50}ms` }}
              />
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}

function RequirementItem({ req }: { req: RequirementView }) {
  const [open, setOpen] = useState(false);
  const panel = `req-${req.id}`;
  return (
    <li className="border-b border-line last:border-b-0">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panel}
        onClick={() => setOpen((o) => !o)}
        className={`grid w-full grid-cols-[minmax(0,1fr)_auto] items-start gap-x-3 gap-y-2 px-5 py-3.5 text-left transition-colors hover:bg-paper sm:px-6 sm:grid-cols-[minmax(0,1fr)_auto_auto] ${focusRing}`}
      >
        <span className="min-w-0 leading-snug">
          <bdi>{req.text}</bdi>
          {req.importance === "mandatory" ? <span className="ml-1.5 text-xs text-ink-3">(mandatory)</span> : null}
        </span>
        <span className="col-start-1 row-start-2 sm:col-start-2 sm:row-start-1">
          <StatusPill status={req.status} />
        </span>
        <Icon.Chevron
          className={`col-start-2 row-start-1 mt-0.5 h-4 w-4 text-ink-3 transition-transform duration-300 sm:col-start-3 ${open ? "rotate-180" : ""}`}
        />
      </button>
      <div className="accordion" data-open={open}>
        <div>
          {open ? (
            <div id={panel} className="flex flex-col gap-2 px-5 pb-4 text-sm sm:px-6">
              {req.evidence.length ? (
                <ul className="flex flex-col gap-2">
                  {req.evidence.map((e) => (
                    <li key={`${e.line_start}-${e.quote}`} className="rounded-md border border-line bg-paper px-3 py-2.5">
                      <blockquote dir="auto" className="leading-relaxed text-ink">
                        “{e.quote.replace(LEADING_BULLET, "")}”
                      </blockquote>
                      <span className="mt-1 block text-xs text-ink-3">
                        CV lines {e.line_start}–{e.line_end}
                      </span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-ink-2">No evidence for this requirement was found in your CV.</p>
              )}
              {req.verified ? (
                <p className="flex items-center gap-1.5 text-xs text-proven">
                  <Icon.Shield className="h-3.5 w-3.5" />
                  Quote checked against your CV.
                </p>
              ) : null}
            </div>
          ) : null}
        </div>
      </div>
    </li>
  );
}

const FILTERS: { id: "all" | Status; label: string }[] = [
  { id: "all", label: "All" },
  { id: "demonstrated", label: STATUS_LABEL.demonstrated },
  { id: "supported", label: "Indirect" },
  { id: "missing", label: STATUS_LABEL.missing },
];

export function RequirementList({ requirements }: { requirements: RequirementView[] }) {
  const [filter, setFilter] = useState<"all" | Status>("all");
  const count = (id: "all" | Status) => (id === "all" ? requirements.length : requirements.filter((r) => r.status === id).length);
  const shown = filter === "all" ? requirements : requirements.filter((r) => r.status === filter);
  return (
    <Card className="overflow-hidden">
      <section aria-labelledby="req-heading">
        <div className="flex flex-col gap-3 border-b border-line px-5 py-4 sm:flex-row sm:items-end sm:justify-between sm:px-6">
          <div className="flex flex-col gap-1">
            <h2 id="req-heading" className="text-lg font-semibold">
              Requirements and evidence
            </h2>
            <p className="text-sm text-ink-3">Open a requirement to see the lines of your CV that prove it.</p>
          </div>
          <div role="group" aria-label="Filter requirements" className="flex flex-wrap gap-1.5">
            {FILTERS.map((f) => (
              <button
                key={f.id}
                type="button"
                aria-pressed={filter === f.id}
                onClick={() => setFilter(f.id)}
                className={`rounded-full border px-3 py-1 text-sm font-medium transition-colors ${focusRing} ${
                  filter === f.id ? "border-accent bg-accent text-white" : "border-line-2 text-ink-2 hover:border-ink-3 hover:bg-paper"
                }`}
              >
                {f.label} <span className="opacity-75">{count(f.id)}</span>
              </button>
            ))}
          </div>
        </div>
          <ul>
            {shown.map((r) => (
              <RequirementItem key={r.id} req={r} />
            ))}
          </ul>
      </section>
    </Card>
  );
}

export function Strengths({ report }: { report: ReportData }) {
  if (!report.strengths.length) return null;
  return (
    <section aria-labelledby="strengths-heading" className="flex flex-col gap-3">
      <h2 id="strengths-heading" className="text-lg font-semibold">
        Strengths
      </h2>
      <ul className="flex flex-col gap-2.5">
        {report.strengths.map((s) => (
          <li key={s.title} dir="auto" className="flex items-start gap-3 text-[15px] leading-relaxed">
            <span aria-hidden="true" className="mt-1 shrink-0 text-proven">
              <Icon.Check className="h-4 w-4" />
            </span>
            {s.title}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function GapList({ report }: { report: ReportData }) {
  const texts = new Map(report.requirements.map((r) => [r.id, r.text]));
  const gaps = [...report.gaps].sort((a, b) => Number(b.importance === "mandatory") - Number(a.importance === "mandatory"));
  if (!gaps.length) return null;
  return (
    <section aria-labelledby="gaps-heading" className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <h2 id="gaps-heading" className="text-lg font-semibold">
          Gaps
        </h2>
        <p className="text-sm text-ink-3">What to fix first, most important at the top. Add only what is true for you.</p>
      </div>
      <ol className="flex flex-col divide-y divide-line">
        {gaps.map((g, i) => (
          <li key={g.requirement_id} className="flex gap-3 py-3 first:pt-1 last:pb-0">
              <span aria-hidden="true" className="w-4 shrink-0 pt-px text-sm font-semibold text-ink-3">
                {i + 1}.
              </span>
              <div className="flex min-w-0 flex-col gap-1.5">
                <p className="font-semibold leading-snug">
                  <bdi>{texts.get(g.requirement_id) ?? g.requirement_id}</bdi>{" "}
                  <Tag tone={g.importance === "mandatory" ? "strong" : "neutral"}>({g.importance})</Tag>
                </p>
                {g.advice ? (
                  <p dir="auto" className="text-sm leading-relaxed text-ink-2">
                    {g.advice}
                  </p>
                ) : null}
              </div>
          </li>
        ))}
      </ol>
    </section>
  );
}

export function RecruiterAssessment({ report }: { report: ReportData }) {
  const a = report.assessment;
  return (
    <section aria-labelledby="assessment-heading" className="flex flex-col gap-4">
      <h2 id="assessment-heading" className="text-lg font-semibold">
        Recruiter assessment
      </h2>
      <p dir="auto" className="leading-relaxed text-ink-2">
        {a.summary}
      </p>
      <div className="flex flex-col gap-3">
        <h3 className="text-sm font-semibold">Recommendations</h3>
        <ol className="flex flex-col gap-2.5">
          {a.recommendations.map((r, i) => (
            <li key={r} className="flex gap-3 text-sm leading-relaxed">
              <span aria-hidden="true" className="w-4 shrink-0 font-semibold text-ink-3">
                {i + 1}.
              </span>
              <span dir="auto">{r}</span>
            </li>
          ))}
        </ol>
      </div>
      {a.verify_in_interview.length ? (
        <div className="flex flex-col gap-3 border-t border-line pt-4">
          <h3 className="text-sm font-semibold">To verify in an interview</h3>
          <ul className="flex flex-col gap-2">
            {a.verify_in_interview.map((r) => (
              <li key={r} className="flex gap-3 text-sm leading-relaxed text-ink-2">
                <span aria-hidden="true" className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-ink-3" />
                <span dir="auto">{r}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

export function ReportView({ report }: { report: ReportData }) {
  return (
    <div className="flex flex-col gap-4">
      <Card className="rise grid gap-6 p-5 sm:p-6 lg:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)] lg:gap-10">
        <ScoreCard report={report} />
        <div className="border-t border-line pt-5 lg:border-l lg:border-t-0 lg:pl-10 lg:pt-0">
          <CategoryBars categories={report.categories} />
        </div>
      </Card>
      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="flex min-w-0 flex-col gap-4">
          {report.gaps.length ? (
            <Card className="p-5 sm:p-6">
              <GapList report={report} />
            </Card>
          ) : null}
          {report.strengths.length ? (
            <Card className="p-5 sm:p-6">
              <Strengths report={report} />
            </Card>
          ) : null}
          <RequirementList requirements={report.requirements} />
        </div>
        <aside className="min-w-0 lg:sticky lg:top-18" aria-label="Recruiter view">
          <Card className="p-5 sm:p-6">
            <RecruiterAssessment report={report} />
          </Card>
        </aside>
      </div>
    </div>
  );
}
