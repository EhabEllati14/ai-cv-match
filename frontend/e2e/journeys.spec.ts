// T22: E2E-01, 02, 05, 06, 07, 08 and UI-13 (360 px) on the offline stand-in AI. E2E-03/04
// (Arabic/Hebrew) need real model answers: see rtl.spec.ts (T23, E2E_REAL_AI=1).
import { expect, type Page, test } from "@playwright/test";
import path from "node:path";

test.skip(!!process.env.E2E_REAL_AI, "these journeys expect the offline stand-in AI");

const FIX = path.resolve(__dirname, ".fixtures");
const JOB =
  "AI Engineer (Mid-Level). Requirements: 3+ years of professional Python experience; FastAPI services; " +
  "PostgreSQL; Docker. Nice to have: LangGraph and Kubernetes. You will build and maintain Python services " +
  "that call LLM APIs, design retrieval pipelines and own observability for AI features in production.";

/** The app's alert, not Next.js's hidden route announcer (which also has role="alert"). */
const appAlert = (page: Page) => page.locator('[role="alert"]:not(#__next-route-announcer__)');

async function startAnalysis(page: Page, opts: { cv?: string; url?: string; analysisOnly?: boolean } = {}) {
  await page.goto("/");
  await page.getByTestId("file-input").setInputFiles(path.join(FIX, opts.cv ?? "cv_en.pdf"));
  if (opts.url) {
    await page.getByRole("tab", { name: "Job link" }).click();
    await page.getByRole("textbox", { name: "Job link" }).fill(opts.url);
  } else {
    await page.getByLabel("Job description text").fill(JOB);
  }
  await page.getByRole("checkbox", { name: /I agree/ }).check();
  if (opts.analysisOnly) await page.getByRole("checkbox", { name: /Only analyse my match/ }).check();
  await page.getByRole("button", { name: "Analyze" }).click();
}

async function waitForReport(page: Page) {
  await expect(page).toHaveURL(/\/analysis\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: /Job match score/ })).toBeVisible();
}

test("E2E-01 full English journey", async ({ page }) => {
  await startAnalysis(page);
  await waitForReport(page);
  const analysisUrl = page.url();
  // Scoped to the score section: Next keeps the hidden home page (with its example card) alive.
  const score = page.getByRole("region", { name: /Job match score/ });
  await expect(score.getByText(/^(Strong|Good|Partial|Weak) match$/)).toBeVisible();
  await expect(page.getByRole("button", { name: "01 Generated" })).toBeVisible();
  await expect(page.getByText("Attempts left: 2")).toBeVisible();

  await page.getByLabel(/Instruction for the next version/).fill("Emphasise backend work");
  await page.getByRole("button", { name: "Create version 2" }).click();
  await expect(page.getByText("Attempts left: 1")).toBeVisible();
  await page.getByRole("button", { name: "Create version 3" }).click();
  await expect(page.getByText("Attempts left: 0")).toBeVisible();
  await expect(page.getByText("You have used all 3 versions for this job.")).toBeVisible();

  await page.getByLabel("Compare with").selectOption({ label: "Version 1" });
  await expect(page.getByLabel("Compare versions").getByRole("article")).toHaveCount(2);
  await page.getByRole("button", { name: "Use this version" }).click();
  await expect(page.getByRole("button", { name: "03 Generated · selected" })).toBeVisible();

  for (const [label, ext] of [["Download PDF", "pdf"], ["Download DOCX", "docx"]] as const) {
    const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: label }).click()]);
    expect(download.suggestedFilename()).toBe(`ALEX_MORGAN_CV_AI_Engineer.${ext}`);
    expect((await download.createReadStream()) !== null).toBe(true);
  }

  await page.getByRole("button", { name: "Delete my data" }).click();
  await page.getByRole("button", { name: "Yes, delete" }).click();
  await expect(page.getByRole("status")).toContainText("Your data was deleted");
  await page.goto(analysisUrl);
  await expect(appAlert(page)).toContainText(/session has expired|could not find/);
});

test("E2E-02 job URL journey (DOCX)", async ({ page }) => {
  await startAnalysis(page, { cv: "cv_en.docx", url: "https://jobs.example.com/ai-engineer", analysisOnly: true });
  await waitForReport(page);
  await expect(page.getByRole("heading", { name: "Job match score for AI Engineer" })).toBeVisible();
});

test("E2E-05 blocked URL, then paste the text", async ({ page }) => {
  await startAnalysis(page, { url: "http://127.0.0.1/", analysisOnly: true });
  await expect(appAlert(page)).toContainText("This link cannot be used");
  await page.getByRole("tab", { name: "Paste job text" }).click();
  await page.getByLabel("Job description text").fill(JOB);
  await page.getByRole("button", { name: "Analyze" }).click();
  await waitForReport(page);
});

test("E2E-06 image renamed to .pdf is rejected by the server; job text kept", async ({ page }) => {
  await startAnalysis(page, { cv: "image_renamed.pdf" });
  await expect(appAlert(page)).toContainText("Please upload your CV as a PDF or Word (.docx) file.");
  await expect(page.getByLabel("Job description text")).toHaveValue(JOB);
});

test("E2E-07 attempts exhausted: the API refuses a 4th", async ({ page }) => {
  await startAnalysis(page);
  await waitForReport(page);
  const id = page.url().split("/").pop()!;
  for (const n of [2, 3]) {
    await page.getByRole("button", { name: `Create version ${n}` }).click();
    await expect(page.getByText(`Attempts left: ${3 - n}`)).toBeVisible();
  }
  await expect(page.getByRole("button", { name: /Create version/ })).toHaveCount(0);
  const direct = await page.request.post(`/api/v1/analyses/${id}/generations`, {
    headers: { "X-Requested-With": "cvm-web" },
    data: {},
  });
  expect(direct.status()).toBe(409);
  expect((await direct.json()).error.code).toBe("ATTEMPTS_EXHAUSTED");
});

test("E2E-08 session expiry on the report page", async ({ page, context }) => {
  await startAnalysis(page, { analysisOnly: true });
  await waitForReport(page);
  await context.clearCookies();
  await page.reload();
  await expect(appAlert(page)).toContainText("Your session has expired. Please start again.");
  await page.getByRole("link", { name: "Start a new analysis" }).click();
  await expect(page.getByRole("button", { name: "Analyze" })).toBeVisible();
});

test("UI-13 360 px: no horizontal scroll on the input and report pages", async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 780 });
  const noOverflow = () => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  await page.goto("/");
  expect(await noOverflow()).toBe(true);
  await startAnalysis(page, { analysisOnly: true });
  await waitForReport(page);
  expect(await noOverflow()).toBe(true);
});
