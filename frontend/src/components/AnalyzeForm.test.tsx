// T17: input screen (UI-01…UI-08, UI-14 for the form).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AnalyzeForm } from "@/components/AnalyzeForm";
import { saveDraft } from "@/lib/draft";
import { errorResponse, jsonResponse, mockFetch, pdfFile, seriousA11yViolations } from "@/test/helpers";

const JOB = "We are hiring an AI engineer to build Python services with FastAPI and PostgreSQL. ".repeat(5);

function setup(props: Partial<React.ComponentProps<typeof AnalyzeForm>> = {}) {
  const onNavigate = vi.fn();
  const utils = render(<AnalyzeForm onNavigate={onNavigate} {...props} />);
  const fileInput = screen.getByTestId("file-input") as HTMLInputElement;
  const submit = screen.getByRole("button", { name: /analyze/i });
  return { ...utils, onNavigate, fileInput, submit, user: userEvent.setup() };
}

async function fillValid(user: ReturnType<typeof userEvent.setup>, fileInput: HTMLInputElement) {
  await user.upload(fileInput, pdfFile());
  fireEvent.change(screen.getByLabelText(/job description text/i), { target: { value: JOB } });
  await user.click(screen.getByRole("checkbox", { name: /i agree/i }));
}

describe("UI-01 drag and drop upload", () => {
  it("shows name and size, and remove works", async () => {
    const { user } = setup();
    fireEvent.drop(screen.getByRole("button", { name: /upload your cv/i }), {
      dataTransfer: { files: [pdfFile("alex.pdf", 3 * 1024)] },
    });
    expect(screen.getByText("alex.pdf")).toBeInTheDocument();
    expect(screen.getByText(/3 KB/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove" }));
    expect(screen.queryByText("alex.pdf")).not.toBeInTheDocument();
  });
});

describe("UI-02 / UI-03 client-side file checks", () => {
  it.each([
    ["photo.png", 1000, "PDF or DOCX only."],
    ["cv.pdf", 6 * 1024 * 1024, "The file is larger than 5 MB."],
    ["cv.pdf", 0, "This file is empty."],
  ])("%s (%i bytes) is rejected before upload", async (name, size, message) => {
    const calls = mockFetch({});
    const { submit } = setup();
    // Drag and drop ignores the input's `accept` filter, so the check itself must catch it.
    fireEvent.drop(screen.getByRole("button", { name: /upload your cv/i }), {
      dataTransfer: { files: [pdfFile(name, size, "")] },
    });
    expect(screen.getByRole("alert")).toHaveTextContent(message);
    expect(submit).toBeDisabled();
    expect(calls).toHaveLength(0);
  });

  it("accepts exactly 5 MB and a .docx", async () => {
    const { fileInput, user } = setup();
    await user.upload(fileInput, pdfFile("cv.docx", 5 * 1024 * 1024));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("cv.docx")).toBeInTheDocument();
  });
});

describe("UI-04 job text / URL tabs", () => {
  it("submits only the active input and counts characters", async () => {
    const calls = mockFetch({
      "POST /api/v1/session": () => jsonResponse({ expires_at: "x" }),
      "POST /api/v1/analyses": () => jsonResponse({ analysis_id: "a1", status: "queued", poll_after_ms: 2000 }, 202),
    });
    const { fileInput, submit, user, onNavigate } = setup();
    await fillValid(user, fileInput);
    expect(screen.getByText(/\/ 20,000 characters/)).toHaveTextContent(`${JOB.trim().length}`);
    await user.click(screen.getByRole("tab", { name: "Job link" }));
    await user.type(screen.getByRole("textbox", { name: "Job link" }), "https://jobs.example.com/ai");
    await user.click(submit);
    await waitFor(() => expect(onNavigate).toHaveBeenCalledWith("/analysis/a1"));
    const body = calls.find((c) => c.url === "/api/v1/analyses")!.init!.body as FormData;
    expect(body.get("job_url")).toBe("https://jobs.example.com/ai");
    expect(body.get("job_text")).toBeNull();
    expect(body.get("consent")).toBe("true");
    expect(body.get("mode")).toBe("full");
    expect(body.get("output_language")).toBe("auto"); // default: the CV's own language
    expect((calls[1].init!.headers as Record<string, string>)["X-Requested-With"]).toBe("cvm-web");
  });

  it("sends the chosen CV language (E2E-04: Hebrew CV for an English job)", async () => {
    const calls = mockFetch({
      "POST /api/v1/session": () => jsonResponse({ expires_at: "x" }),
      "POST /api/v1/analyses": () => jsonResponse({ analysis_id: "a2", status: "queued", poll_after_ms: 2000 }, 202),
    });
    const { fileInput, submit, user, onNavigate } = setup();
    await fillValid(user, fileInput);
    const select = screen.getByRole("combobox", { name: "Language of the optimized CV" });
    expect(select).toHaveValue("auto");
    expect(screen.getAllByRole("option").map((o) => o.getAttribute("value"))).toEqual(["auto", "en", "ar", "he"]);
    await user.selectOptions(select, "he");
    await user.click(submit);
    await waitFor(() => expect(onNavigate).toHaveBeenCalledWith("/analysis/a2"));
    const body = calls.find((c) => c.url === "/api/v1/analyses")!.init!.body as FormData;
    expect(body.get("output_language")).toBe("he");
  });

  it("shows the minimum length rule", async () => {
    const { fileInput, submit, user } = setup();
    await user.upload(fileInput, pdfFile());
    fireEvent.change(screen.getByLabelText(/job description text/i), { target: { value: "x".repeat(299) } });
    await user.click(screen.getByRole("checkbox", { name: /i agree/i }));
    expect(submit).toBeDisabled();
    fireEvent.submit(submit.closest("form")!);
    expect(await screen.findByText("At least 300 characters (now 299).")).toBeInTheDocument();
  });
});

describe("UI-05 consent", () => {
  it("keeps submit disabled and links to the privacy page", async () => {
    const { fileInput, submit, user } = setup();
    await user.upload(fileInput, pdfFile());
    fireEvent.change(screen.getByLabelText(/job description text/i), { target: { value: JOB } });
    expect(submit).toBeDisabled();
    expect(screen.getByRole("link", { name: "privacy notice" })).toHaveAttribute("href", "/privacy");
  });
});

describe("UI-06 keyboard only", () => {
  it("opens the file picker with Enter and Space and reaches every control", async () => {
    const { fileInput, user } = setup();
    const click = vi.spyOn(fileInput, "click");
    const zone = screen.getByRole("button", { name: /upload your cv/i });
    zone.focus();
    await user.keyboard("{Enter}");
    await user.keyboard(" ");
    expect(click).toHaveBeenCalledTimes(2);
    await user.tab();
    expect(screen.getByRole("tab", { name: "Paste job text" })).toHaveFocus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Job link", selected: true })).toBeInTheDocument();
  });
});

describe("UI-07 double submit", () => {
  it("sends one request and shows a loading state", async () => {
    let release: (r: Response) => void = () => {};
    const calls = mockFetch({
      "POST /api/v1/session": () => jsonResponse({ expires_at: "x" }),
      "POST /api/v1/analyses": () => new Promise<Response>((r) => (release = r)),
    });
    const { fileInput, submit, user } = setup();
    await fillValid(user, fileInput);
    await user.click(submit);
    await user.click(submit);
    expect(await screen.findByRole("button", { name: "Uploading…" })).toBeDisabled();
    await act(async () => release(jsonResponse({ analysis_id: "a1", status: "queued", poll_after_ms: 2000 }, 202)));
    expect(calls.filter((c) => c.url === "/api/v1/analyses")).toHaveLength(1);
  });
});

describe("UI-08 backend errors", () => {
  it.each([
    [415, "UNSUPPORTED_FILE_TYPE", "Please upload your CV as a PDF or Word (.docx) file."],
    [413, "FILE_TOO_LARGE", "The file is too large. The maximum size is 5 MB."],
    [422, "NOT_A_CV", "This document does not look like a CV."],
  ])("%i %s → friendly message", async (status, code, message) => {
    mockFetch({
      "POST /api/v1/session": () => jsonResponse({ expires_at: "x" }),
      "POST /api/v1/analyses": () => errorResponse(status, code),
    });
    const { fileInput, submit, user } = setup();
    await fillValid(user, fileInput);
    await user.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent(message);
    expect(submit).toBeEnabled(); // can retry
  });

  it("429 respects Retry-After", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    mockFetch({
      "POST /api/v1/session": () => jsonResponse({ expires_at: "x" }),
      "POST /api/v1/analyses": () => errorResponse(429, "RATE_LIMITED", { "Retry-After": "3" }),
    });
    const { fileInput, submit, user } = setup();
    await fillValid(user, fileInput);
    await user.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent("Too many requests. Please wait a moment and try again. (3s)");
    expect(submit).toBeDisabled();
    for (let s = 0; s < 3; s++) {
      await act(async () => vi.advanceTimersByTime(1000)); // the countdown re-arms every second
    }
    await waitFor(() => expect(submit).toBeEnabled());
    vi.useRealTimers();
  });

  it("network failure is explained", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Promise.reject(new TypeError("offline"))));
    const { fileInput, submit, user } = setup();
    await fillValid(user, fileInput);
    await user.click(submit);
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not reach the server");
  });
});

describe("UI-12 paste instead keeps the CV", () => {
  it("restores the previous file on the text tab", () => {
    saveDraft({ file: pdfFile("kept.pdf"), jobText: "", jobUrl: "https://x.example", tab: "url" });
    setup({ pasteInstead: true });
    expect(screen.getByText("kept.pdf")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Paste job text", selected: true })).toBeInTheDocument();
  });
});

describe("UI-14 accessibility (input screen)", () => {
  it("has no serious or critical axe violations", async () => {
    const { container } = setup();
    expect(await seriousA11yViolations(container)).toEqual([]);
  });
});
