// T20: privacy notice (PRV-04), delete my data (UI-23), interface direction (UI-25).
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import * as nav from "next/navigation";
import { describe, expect, it, vi } from "vitest";

import PrivacyPage from "@/app/privacy/page";
import { AnalyzeForm } from "@/components/AnalyzeForm";
import { DeleteMyData } from "@/components/DeleteMyData";
import { saveDraft, takeDraft } from "@/lib/draft";
import { CONSENT_TEXT } from "@/lib/privacy";
import { errorResponse, mockFetch, pdfFile, seriousA11yViolations } from "@/test/helpers";

const SPEC_CONSENT =
  "Your CV and the job description are processed by Google's Gemini API to create this analysis. On the free tier, " +
  "Google may use this data to improve its products. Your data is deleted automatically after 24 hours, or immediately " +
  "when you press Delete my data. Don't upload CVs of other people without their permission.";

describe("PRV-04 privacy notice matches behaviour", () => {
  it("uses the spec consent text verbatim, in the form and on the page", () => {
    expect(CONSENT_TEXT).toBe(SPEC_CONSENT);
    render(<AnalyzeForm />);
    expect(screen.getByRole("checkbox", { name: /i agree/i }).closest("label")).toHaveTextContent(SPEC_CONSENT);
  });

  it("explains provider, data use, retention, deletion, logging and rights", async () => {
    const { container } = render(<PrivacyPage />);
    const text = container.textContent ?? "";
    for (const fact of [
      "Google's Gemini API",
      "Google may use this data to improve its products",
      "24 hours after your last activity",
      "72 hours after your first visit",
      "Delete my data",
      "never contain CV text",
      "The legal basis is your consent",
      "We do not use your data for profiling",
    ]) {
      expect(text).toContain(fact);
    }
    expect(await seriousA11yViolations(container)).toEqual([]);
  });
});

describe("UI-23 delete my data", () => {
  it("asks for confirmation, calls DELETE /session, clears the draft and returns home", async () => {
    const push = vi.fn();
    vi.spyOn(nav, "useRouter").mockReturnValue({ push, replace: vi.fn(), refresh: vi.fn() } as never);
    const calls = mockFetch({ "DELETE /api/v1/session": () => new Response(null, { status: 204 }) });
    saveDraft({ file: pdfFile(), jobText: "x", jobUrl: "", tab: "text" });
    const user = userEvent.setup();
    render(<DeleteMyData />);
    await user.click(screen.getByRole("button", { name: "Delete my data" }));
    expect(calls).toHaveLength(0); // nothing happens before the confirmation
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(push).toHaveBeenCalledWith("/?deleted=1"));
    expect(calls).toEqual([expect.objectContaining({ method: "DELETE", url: "/api/v1/session" })]);
    expect((calls[0].init!.headers as Record<string, string>)["X-Requested-With"]).toBe("cvm-web");
    expect(takeDraft()).toBeNull();
  });

  it("cancel keeps everything", async () => {
    const calls = mockFetch({});
    const user = userEvent.setup();
    render(<DeleteMyData />);
    await user.click(screen.getByRole("button", { name: "Delete my data" }));
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Delete my data" })).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });

  it("an expired session counts as deleted; other errors are shown", async () => {
    const onDone = vi.fn();
    mockFetch({ "DELETE /api/v1/session": () => errorResponse(401, "SESSION_REQUIRED") });
    const user = userEvent.setup();
    render(<DeleteMyData onDone={onDone} />);
    await user.click(screen.getByRole("button", { name: "Delete my data" }));
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());

    mockFetch({ "DELETE /api/v1/session": () => errorResponse(500, "INTERNAL_ERROR") });
    render(<DeleteMyData onDone={onDone} />);
    await user.click(screen.getAllByRole("button", { name: "Delete my data" }).at(-1)!);
    await user.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong on our side.");
  });

  it("the home screen confirms the deletion with an empty form", async () => {
    vi.spyOn(nav, "useSearchParams").mockReturnValue(new URLSearchParams("deleted=1") as never);
    const { HomeForm } = await import("@/app/HomeForm");
    render(<HomeForm />);
    expect(screen.getByRole("status")).toHaveTextContent("Your data was deleted");
    expect(screen.getByRole("button", { name: /analyze/i })).toBeDisabled();
  });
});

describe("UI-25 interface direction", () => {
  it("the page shell is LTR English", async () => {
    const { default: RootLayout } = await import("@/app/layout");
    const html = RootLayout({ children: null } as never) as React.ReactElement<{ lang: string; dir: string }>;
    expect(html.props.lang).toBe("en");
    expect(html.props.dir).toBe("ltr");
  });
});
