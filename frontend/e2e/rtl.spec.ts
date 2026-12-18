// T23: E2E-03 (Arabic journey) and E2E-04 (Hebrew CV for an English job) on the real Gemini.
// Run: `E2E_REAL_AI=1 GEMINI_MODEL_FAST=… GEMINI_MODEL_QUALITY=… GEMINI_EMBED_MODEL=… npx playwright test rtl`
// (key from .env). Without LibreOffice the PDF is a stand-in, so the one-page Arabic/Hebrew PDF check
// runs where LibreOffice is installed (CI / Docker); everything else here is the real system.
import { expect, type Page, test } from "@playwright/test";
import { readFileSync, statSync } from "node:fs";
import path from "node:path";

const FIX = path.resolve(__dirname, ".fixtures");
const ANALYSIS_MS = 8 * 60_000; // real models; slow under provider load
const GENERATION_MS = 10 * 60_000;

test.skip(!process.env.E2E_REAL_AI, "needs the real Gemini: set E2E_REAL_AI=1");
test.describe.configure({ timeout: 25 * 60_000 });

async function analyse(page: Page, cv: string, job: string, language?: string) {
  await page.goto("/");
  await page.getByTestId("file-input").setInputFiles(path.join(FIX, cv));
  await page.getByLabel("Job description text").fill(readFileSync(path.join(FIX, job), "utf-8"));
  if (language) await page.getByRole("combobox", { name: "Language of the optimized CV" }).selectOption(language);
  await page.getByRole("checkbox", { name: /I agree/ }).check();
  await page.getByRole("button", { name: "Analyze" }).click();
  await expect(page).toHaveURL(/\/analysis\/[0-9a-f-]{36}$/);
  await expect(page.getByRole("heading", { name: /Job match score/ })).toBeVisible({ timeout: ANALYSIS_MS });
}

async function firstVersion(page: Page) {
  await expect(page.getByRole("button", { name: /^01 Generated/ })).toBeVisible({ timeout: GENERATION_MS });
  return page.getByRole("article", { name: "CV preview" });
}

async function downloadDocx(page: Page) {
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("link", { name: "Download DOCX" }).click()]);
  expect(download.suggestedFilename()).toMatch(/_CV_.*\.docx$/);
  expect(statSync(await download.path()).size).toBeGreaterThan(2000);
}

test("E2E-03 Arabic journey: RTL report text and CV preview", async ({ page }) => {
  await analyse(page, "cv_ar.docx", "job_ar.txt");
  const summary = page.getByRole("region", { name: "Recruiter assessment" }).locator("p").first();
  await expect(summary).toHaveAttribute("dir", "auto");
  await expect(summary).toHaveText(/[؀-ۿ]/); // the assessment is written in Arabic
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr"); // the interface stays LTR

  const preview = await firstVersion(page);
  await expect(preview).toHaveAttribute("dir", "rtl");
  await expect(preview).toHaveAttribute("lang", "ar");
  await expect(preview.getByRole("heading", { name: "الخبرة المهنية" })).toBeVisible();
  await expect(preview).toContainText("Power BI"); // Latin product names kept as written
  await expect(preview).toContainText("سارة العمري");
  await downloadDocx(page);
});

test("E2E-04 Hebrew CV for an English job, output in Hebrew; tech terms intact", async ({ page }) => {
  await analyse(page, "cv_he.docx", "job_en.txt", "he");
  const preview = await firstVersion(page);
  await expect(preview).toHaveAttribute("dir", "rtl");
  await expect(preview).toHaveAttribute("lang", "he");
  await expect(preview.getByRole("heading", { name: "ניסיון מקצועי" })).toBeVisible();
  for (const term of ["Python", "FastAPI", "PostgreSQL", "Docker"]) await expect(preview).toContainText(term);
  await expect(preview).toContainText("נועה לוי");
  await expect(page.locator("html")).toHaveAttribute("dir", "ltr");
  await downloadDocx(page);
});
