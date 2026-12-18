// T18: progress + report (UI-09…UI-12, UI-14 for the report). UI-13 (360 px layout) needs a real
// browser viewport and is covered by the Playwright E2E suite (T22).
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as nav from "next/navigation";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AnalysisScreen } from "@/components/AnalysisScreen";
import { nextDelay } from "@/lib/poll";
import type { AnalysisView, Report } from "@/lib/types";
import { errorResponse, jsonResponse, mockFetch, seriousA11yViolations } from "@/test/helpers";

export const REPORT: Report = {
  match_score: 78,
  verdict: "good",
  verdict_capped_by_mandatory_gap: true,
  categories: [
    { category: "technical_skills", score: 92, requirements_count: 9 },
    { category: "experience", score: 70, requirements_count: 2 },
  ],
  requirements: [
    {
      id: "r1",
      text: "3+ years Python",
      category: "experience",
      importance: "mandatory",
      status: "demonstrated",
      evidence: [{ quote: "Python developer since 2021", line_start: 5, line_end: 5 }],
      verified: true,
    },
    { id: "r5", text: "LangGraph", category: "technical_skills", importance: "preferred", status: "missing", evidence: [], verified: false },
    { id: "r9", text: "Kubernetes", category: "technical_skills", importance: "mandatory", status: "missing", evidence: [], verified: false },
  ],
  strengths: [{ title: "Production RAG pipelines", evidence_ref: ["r1"] }],
  gaps: [
    { requirement_id: "r5", importance: "preferred", advice: "Build a small LangGraph project." },
    { requirement_id: "r9", importance: "mandatory", advice: "Get hands-on Kubernetes practice." },
  ],
  assessment: {
    summary: "Good match. Python is proven.",
    recommendations: ["Lead with RAG work.", "Quantify impact.", "Move projects up."],
    verify_in_interview: ["Depth of Kubernetes", "Ownership of CI"],
  },
  job: { title: "AI Engineer", seniority: "mid", language: "en" },
  candidate: { name: "Alex Morgan", language: "en" },
  generation_ids: [],
};

const view = (over: Partial<AnalysisView>): AnalysisView => ({ id: "a1", status: "running", stage: null, error: null, result: null, ...over });

beforeEach(() => {
  vi.spyOn(nav, "useParams").mockReturnValue({ id: "a1" });
});

describe("UI-09 progress stepper", () => {
  it("follows the stages and then shows the report", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const answers = [
      view({ status: "queued" }),
      view({ stage: "extracting_cv" }),
      view({ stage: "matching" }),
      view({ status: "completed", stage: "done", result: REPORT }),
    ];
    const calls = mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(answers.shift()) });
    render(<AnalysisScreen />);
    expect(await screen.findByText("Analysing…")).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTime(2000));
    await waitFor(() => expect(screen.getByText("Reading your CV").closest("li")).toHaveAttribute("aria-current", "step"));
    await act(async () => vi.advanceTimersByTime(2000));
    await waitFor(() => expect(screen.getByText("Matching requirements").closest("li")).toHaveAttribute("aria-current", "step"));
    expect(screen.getByText(/Elapsed: \d+ s/)).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTime(2000));
    expect(await screen.findByText("Good match")).toBeInTheDocument();
    await act(async () => vi.advanceTimersByTime(10_000));
    expect(calls).toHaveLength(4); // polling stops once completed
    vi.useRealTimers();
  });

  it("shows the cold-start note when the first answer is slow", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockFetch({ "GET /api/v1/analyses/a1": () => new Promise<Response>(() => {}) });
    render(<AnalysisScreen />);
    await act(async () => vi.advanceTimersByTime(10_500));
    expect(await screen.findByRole("status")).toHaveTextContent(/server was asleep/);
    vi.useRealTimers();
  });

  it("backs off after 30 seconds", () => {
    expect(nextDelay(5_000, 3)).toBe(2000);
    expect(nextDelay(31_000, 16)).toBe(4000);
    expect(nextDelay(120_000, 60)).toBe(10_000);
  });
});

describe("UI-10 report rendering", () => {
  it("shows score, verdict, bars with numbers, strengths, gaps (mandatory first) and assessment", async () => {
    mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "completed", stage: "done", result: REPORT })) });
    render(<AnalysisScreen />);
    expect(await screen.findByText("78")).toBeInTheDocument();
    expect(screen.getByText("Good match")).toBeInTheDocument();
    expect(screen.getByText(/capped because a mandatory requirement is missing/)).toBeInTheDocument();
    const bars = screen.getAllByRole("meter");
    expect(bars.map((b) => b.getAttribute("aria-valuenow"))).toEqual(["92", "70"]);
    expect(screen.getByText("92")).toBeInTheDocument(); // number shown, not colour only
    expect(screen.getByText("Production RAG pipelines")).toBeInTheDocument();
    const gaps = within(screen.getByRole("region", { name: "Gaps" })).getAllByRole("listitem");
    expect(gaps[0]).toHaveTextContent("Kubernetes");
    expect(gaps[1]).toHaveTextContent("LangGraph");
    expect(screen.getByText("Good match. Python is proven.")).toBeInTheDocument();
    expect(screen.getByText("Depth of Kubernetes")).toBeInTheDocument();
  });
});

describe("UI-11 evidence on demand", () => {
  it("expands a requirement to its status and CV quote", async () => {
    mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "completed", stage: "done", result: REPORT })) });
    const user = userEvent.setup();
    render(<AnalysisScreen />);
    const toggle = await screen.findByRole("button", { name: /3\+ years Python/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("“Python developer since 2021”")).toBeInTheDocument();
    expect(screen.getByText("CV lines 5–5")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /LangGraph/ }));
    expect(screen.getByText("No evidence for this requirement was found in your CV.")).toBeInTheDocument();
  });
});

describe("UI-12 failed analysis", () => {
  it("offers to paste the job text instead for an unreadable link", async () => {
    const push = vi.fn();
    vi.spyOn(nav, "useRouter").mockReturnValue({ push, replace: vi.fn(), refresh: vi.fn() } as never);
    mockFetch({
      "GET /api/v1/analyses/a1": () =>
        jsonResponse(view({ status: "failed", stage: "reading_job", error: { code: "JOB_URL_UNREADABLE", message: "x" } })),
    });
    render(<AnalysisScreen />);
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not read that page.");
    await userEvent.setup().click(screen.getByRole("button", { name: "Paste the job text instead" }));
    expect(push).toHaveBeenCalledWith("/?retry=paste");
  });

  it("other failures offer a retry", async () => {
    mockFetch({
      "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "failed", error: { code: "NOT_A_CV", message: "x" } })),
    });
    render(<AnalysisScreen />);
    expect(await screen.findByRole("alert")).toHaveTextContent("This document does not look like a CV.");
    expect(screen.getByRole("link", { name: "Try again" })).toHaveAttribute("href", "/");
  });

  it("an unknown or foreign analysis is explained", async () => {
    mockFetch({ "GET /api/v1/analyses/a1": () => errorResponse(404, "NOT_FOUND") });
    render(<AnalysisScreen />);
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not find this analysis.");
  });
});

describe("E2E-03 / UI-20 Arabic report text in an English interface", () => {
  it("AI-written text flows in its own direction; the interface stays LTR", async () => {
    const summary = "مطابقة جيدة. خبرة SQL مثبتة في السيرة الذاتية.";
    const report: Report = {
      ...REPORT,
      requirements: [{ ...REPORT.requirements[0], text: "إتقان SQL", evidence: [{ quote: "كتابة استعلامات SQL", line_start: 7, line_end: 7 }] }],
      strengths: [{ title: "خبرة قوية في SQL", evidence_ref: ["r1"] }],
      gaps: [{ requirement_id: "r1", importance: "mandatory", advice: "تعلّم Python." }],
      assessment: { summary, recommendations: ["ابدأ بخبرة SQL."], verify_in_interview: ["عمق Power BI"] },
      job: { title: "محلل بيانات", seniority: "mid", language: "ar" },
    };
    mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "completed", stage: "done", result: report })) });
    const user = userEvent.setup();
    render(<AnalysisScreen />);
    expect(await screen.findByText(summary)).toHaveAttribute("dir", "auto");
    for (const text of ["خبرة قوية في SQL", "تعلّم Python.", "ابدأ بخبرة SQL.", "عمق Power BI"]) {
      expect(screen.getByText(text)).toHaveAttribute("dir", "auto");
    }
    expect(screen.getByText("محلل بيانات").tagName).toBe("BDI"); // job title inside the English heading
    await user.click(screen.getByRole("button", { name: /إتقان SQL/ }));
    expect(screen.getByText("“كتابة استعلامات SQL”")).toHaveAttribute("dir", "auto");
    expect(screen.getByRole("heading", { name: "Recruiter assessment" }).closest("[dir=rtl]")).toBeNull();
  });
});

describe("UI-22 content is text, never HTML", () => {
  it("renders injected markup literally", async () => {
    const evil = '<img src=x onerror="window.__pwned=1">';
    const report = { ...REPORT, assessment: { ...REPORT.assessment, summary: evil } };
    mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "completed", stage: "done", result: report })) });
    const { container } = render(<AnalysisScreen />);
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
    expect((window as unknown as { __pwned?: number }).__pwned).toBeUndefined();
  });
});

describe("UI-14 accessibility (report)", () => {
  it("has no serious or critical axe violations", async () => {
    mockFetch({ "GET /api/v1/analyses/a1": () => jsonResponse(view({ status: "completed", stage: "done", result: REPORT })) });
    const { container } = render(<AnalysisScreen />);
    await screen.findByText("Good match");
    expect(await seriousA11yViolations(container)).toEqual([]);
  });
});
