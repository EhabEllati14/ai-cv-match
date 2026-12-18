// T19: CV workspace (UI-15…UI-22, UI-25 for the preview, UI-14 for the workspace).
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { CvPreview, changedBullets } from "@/components/CvPreview";
import { Workspace } from "@/components/Workspace";
import type { AnalysisView, GenerationList, GenerationView, OptimizedCV } from "@/lib/types";
import { errorResponse, jsonResponse, mockFetch, seriousA11yViolations } from "@/test/helpers";

const ANALYSIS: AnalysisView = { id: "a1", status: "completed", stage: "done", error: null, result: null };

function cv(over: Partial<OptimizedCV> = {}): OptimizedCV {
  return {
    language: "en",
    direction: "ltr",
    name: "Alex Morgan",
    headline: "AI Software Engineer",
    contact_line: ["alex@example.com", "Berlin"],
    summary: "Engineer building Python services.",
    skills: [{ label: "Core", skills: ["Python", "FastAPI"] }],
    experience: [
      {
        source_entry_id: "e1",
        employer: "Nimbus Analytics",
        title: "AI Software Engineer",
        date_range: "Jan 2022 – Present",
        bullets: [{ text: "Built REST APIs with FastAPI.", source_entry_id: "e1" }],
      },
    ],
    projects: [],
    education: [{ source_entry_id: "ed1", institution: "Riverside University", degree: "B.Sc.", date_range: "2016 – 2020" }],
    certifications: [],
    languages: ["English"],
    change_log: ["Moved the RAG work to the top."],
    ...over,
  };
}

function gen(n: number, over: Partial<GenerationView> = {}): GenerationView {
  return {
    id: `g${n}`,
    attempt_no: n,
    status: "completed",
    stage: "done",
    error: null,
    repaired: false,
    optimized_cv: cv(),
    qa: { passed: true, violations: [] },
    ats: { score: 92, checks: [{ id: "ATS-12", label: "One page", passed: true, weight: 6, points: 6 }] },
    page_count: 1,
    is_selected: false,
    instruction: null,
    downloads: { pdf: `/api/v1/generations/g${n}/download?format=pdf`, docx: `/api/v1/generations/g${n}/download?format=docx` },
    ats_disclaimer: "Measures formatting and content checks in our own evaluator. It is not a score from any employer's ATS.",
    ...over,
  };
}

function backend(initial: GenerationView[]) {
  const gens = [...initial];
  const list = (): GenerationList => {
    const used = gens.filter((g) => g.status === "completed").length;
    return {
      generations: gens.map((g) => ({
        id: g.id,
        attempt_no: g.attempt_no,
        status: g.status,
        ats_score: g.ats?.score ?? null,
        page_count: g.page_count,
        is_selected: g.is_selected,
        created_at: "2026-12-16T00:00:00Z",
      })),
      attempts_used: used,
      attempts_left: 3 - used,
    };
  };
  const calls = mockFetch({
    "GET /api/v1/analyses/a1/generations": () => jsonResponse(list()),
    "POST /api/v1/analyses/a1/generations": (init) => {
      const n = gens.filter((g) => g.status === "completed").length + 1;
      const body = JSON.parse(String(init?.body)) as { instruction: string | null };
      gens.push(gen(n, { instruction: body.instruction, optimized_cv: cv({ experience: [{ ...cv().experience[0], bullets: [{ text: "Led backend work on FastAPI services.", source_entry_id: "e1" }] }] }) }));
      return jsonResponse({ generation_id: `g${n}`, attempt_no: n, status: "queued" }, 202);
    },
    "POST /api/v1/generations/": (init) => {
      void init;
      return jsonResponse({});
    },
    "GET /api/v1/generations/": () => jsonResponse(gens[0]),
  });
  // Route GET /generations/{id} and POST select by id.
  const original = globalThis.fetch;
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    const match = /\/api\/v1\/generations\/(g\d)(\/select)?$/.exec(url);
    if (match) {
      calls.push({ method: init?.method ?? "GET", url, init });
      const g = gens.find((x) => x.id === match[1])!;
      if (match[2]) gens.forEach((x) => (x.is_selected = x.id === g.id));
      return jsonResponse(g);
    }
    return original(url, init);
  }) as typeof fetch;
  return { calls, gens };
}

describe("UI-15 generation timeline", () => {
  it("shows 01 Generated, 02/03 Available and attempts left", async () => {
    backend([gen(1)]);
    render(<Workspace analysis={ANALYSIS} />);
    const timeline = await screen.findByRole("list", { name: "Generation timeline" });
    const items = within(timeline).getAllByRole("button").map((b) => b.textContent);
    expect(items).toEqual(["01 Generated", "02 Available", "03 Available"]);
    expect(screen.getByText(/Attempts left: 2/)).toBeInTheDocument();
  });
});

describe("UI-16 / UI-17 / UI-25 preview direction", () => {
  it("renders an English CV in section order, LTR", async () => {
    backend([gen(1)]);
    render(<Workspace analysis={ANALYSIS} />);
    const preview = await screen.findByRole("article", { name: "CV preview" });
    expect(preview).toHaveAttribute("dir", "ltr");
    const headings = within(preview).getAllByRole("heading").map((h) => h.textContent);
    expect(headings).toEqual(["Professional Summary", "Technical Skills", "Professional Experience", "Education", "Languages"]);
  });

  it("renders an Arabic CV right-to-left while the page stays LTR", () => {
    const arabic = cv({ language: "ar", direction: "rtl", name: "سارة أحمد", summary: "مهندسة برمجيات تعمل مع Python و FastAPI." });
    const { container } = render(
      <div dir="ltr">
        <CvPreview cv={arabic} />
      </div>,
    );
    const preview = screen.getByRole("article", { name: "CV preview" });
    expect(preview).toHaveAttribute("dir", "rtl");
    expect(preview).toHaveAttribute("lang", "ar");
    expect(container.firstElementChild).toHaveAttribute("dir", "ltr");
    expect(screen.getByText("مهندسة برمجيات تعمل مع Python و FastAPI.")).toBeInTheDocument();
    expect(screen.getByText("الخبرة المهنية")).toBeInTheDocument();
  });
});

describe("UI-18 new attempt with instruction", () => {
  it("sends the instruction and the counter decreases on completion", async () => {
    const { calls } = backend([gen(1)]);
    const user = userEvent.setup();
    render(<Workspace analysis={ANALYSIS} />);
    const box = await screen.findByLabelText(/instruction for the next version/i);
    await user.type(box, "Emphasise backend work");
    expect(screen.getByText("22 / 500")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create version 2" }));
    const post = calls.find((c) => c.method === "POST" && c.url.endsWith("/analyses/a1/generations"))!;
    expect(JSON.parse(String(post.init!.body))).toEqual({ instruction: "Emphasise backend work" });
    expect(await screen.findByText(/Attempts left: 1/)).toBeInTheDocument();
  });

  it("caps the instruction at 500 characters", async () => {
    backend([gen(1)]);
    render(<Workspace analysis={ANALYSIS} />);
    const box = (await screen.findByLabelText(/instruction for the next version/i)) as HTMLTextAreaElement;
    expect(box.maxLength).toBe(500);
  });

  it("explains a rejected attempt", async () => {
    backend([gen(1)]);
    const original = globalThis.fetch;
    globalThis.fetch = (async (url: string, init?: RequestInit) =>
      init?.method === "POST" && url.endsWith("/analyses/a1/generations")
        ? errorResponse(409, "ATTEMPTS_EXHAUSTED")
        : original(url, init)) as typeof fetch;
    const user = userEvent.setup();
    render(<Workspace analysis={ANALYSIS} />);
    await user.click(await screen.findByRole("button", { name: "Create version 2" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("You have used all 3 optimization attempts");
  });

  it("no new attempt after three", async () => {
    backend([gen(1), gen(2), gen(3)]);
    render(<Workspace analysis={ANALYSIS} />);
    expect(await screen.findByText("You have used all 3 versions for this job.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Create version/ })).not.toBeInTheDocument();
  });
});

describe("UI-19 QA and ATS panels", () => {
  it("shows the QA status and the ATS checklist with the disclaimer", async () => {
    backend([gen(1, { repaired: true })]);
    render(<Workspace analysis={ANALYSIS} />);
    expect(await screen.findByText("Facts checked · some wording restored")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "ATS readiness: 92 / 100" })).toBeInTheDocument();
    expect(screen.getByText(/It is not a score from any employer's ATS/)).toBeInTheDocument();
    expect(screen.getByText("6/6")).toBeInTheDocument();
  });
});

describe("UI-20 download", () => {
  it("links to both files", async () => {
    backend([gen(1)]);
    render(<Workspace analysis={ANALYSIS} />);
    expect(await screen.findByRole("link", { name: "Download PDF" })).toHaveAttribute("href", "/api/v1/generations/g1/download?format=pdf");
    expect(screen.getByRole("link", { name: "Download DOCX" })).toHaveAttribute("href", "/api/v1/generations/g1/download?format=docx");
  });
});

describe("UI-21 compare and GEN-10 select", () => {
  it("shows two versions side by side with changed bullets highlighted, and selects one", async () => {
    const changed = cv({ experience: [{ ...cv().experience[0], bullets: [{ text: "Led backend work on FastAPI services.", source_entry_id: "e1" }] }] });
    backend([gen(1), gen(2, { optimized_cv: changed })]);
    const user = userEvent.setup();
    render(<Workspace analysis={ANALYSIS} />);
    await user.selectOptions(await screen.findByLabelText(/compare with/i), "g1");
    const compare = screen.getByLabelText("Compare versions");
    expect(within(compare).getAllByRole("article")).toHaveLength(2);
    const highlighted = within(compare).getByText("Led backend work on FastAPI services.").closest("li");
    expect(highlighted).not.toBeNull();
    expect(within(highlighted as HTMLElement).getByText("Changed:")).toHaveClass("sr-only"); // announced, not colour only
    expect(changedBullets(cv(), changed)).toEqual(new Set(["Led backend work on FastAPI services."]));
    await user.click(screen.getByRole("button", { name: "Use this version" }));
    await waitFor(() => expect(screen.getByRole("button", { name: /02 Generated · selected/ })).toBeInTheDocument());
  });
});

describe("UI-22 no HTML injection from CV content", () => {
  it("renders markup as text", async () => {
    const evil = '<img src=x onerror="window.__pwned=1">';
    backend([gen(1, { optimized_cv: cv({ summary: evil }) })]);
    const { container } = render(<Workspace analysis={ANALYSIS} />);
    expect(await screen.findByText(evil)).toBeInTheDocument();
    expect(container.querySelector("img")).toBeNull();
  });
});

describe("UI-14 accessibility (workspace)", () => {
  it("has no serious or critical axe violations", async () => {
    backend([gen(1), gen(2)]);
    const { container } = render(<Workspace analysis={ANALYSIS} />);
    await screen.findByRole("article", { name: "CV preview" });
    expect(await seriousA11yViolations(container)).toEqual([]);
  });
});
