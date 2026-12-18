// README screenshots of every screen: real pages on a running server (`npm run build && npx next start`),
// API answers replayed from views.json (real AI output for a synthetic CV, no personal data).
// Usage: node e2e/.design/readme.mjs <outDir>
import { chromium } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import path from "node:path";

const out = process.argv[2];
mkdirSync(out, { recursive: true });
const views = JSON.parse(readFileSync(new URL("./views.json", import.meta.url), "utf-8"));
const en = views.en;
const id = en.analysis.id;
const BASE = "http://localhost:3000";

async function mock(page, { running = false } = {}) {
  await page.route("**/api/v1/**", (route) => {
    const p = new URL(route.request().url()).pathname;
    const json = (body, status = 200) => route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
    if (p.endsWith("/session")) return json({ expires_at: "2099-01-01T00:00:00Z" });
    if (p === `/api/v1/analyses/${id}`)
      return json(running ? { ...en.analysis, status: "running", stage: "matching", result: null } : en.analysis);
    if (p === `/api/v1/analyses/${id}/generations`) return json(en.list);
    const g = p.match(/\/generations\/([0-9a-f-]{36})$/);
    if (g && en.generations[g[1]]) return json(en.generations[g[1]]);
    return json({ error: { code: "NOT_FOUND", message: "x" } }, 404);
  });
}

const shot = (name) => path.join(out, `${name}.png`);
const browser = await chromium.launch();
const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1.5, reducedMotion: "reduce" });
const page = await desktop.newPage();
await mock(page);

await page.goto(`${BASE}/`, { waitUntil: "networkidle" });
await page.screenshot({ path: shot("01-home") });

const progress = await desktop.newPage();
await mock(progress, { running: true });
await progress.goto(`${BASE}/analysis/${id}`, { waitUntil: "networkidle" });
await progress.waitForTimeout(800);
await progress.screenshot({ path: shot("02-progress") });

await page.goto(`${BASE}/analysis/${id}`, { waitUntil: "networkidle" });
await page.waitForTimeout(1500);
await page.screenshot({ path: shot("03-report") });

// Element pictures: keep the sticky top bar out of them.
await page.addStyleTag({ content: "header { position: static !important; }" });
const requirements = page.getByRole("region", { name: "Requirements and evidence" });
await requirements.locator("button[aria-expanded]").first().click();
await page.mouse.move(0, 0);
await page.waitForTimeout(500);
await requirements.screenshot({ path: shot("04-requirements-evidence") });

const workspace = page.getByRole("region", { name: "Optimized CV versions" });
await workspace.scrollIntoViewIfNeeded();
await page.waitForTimeout(800);
await workspace.screenshot({ path: shot("05-optimized-cv") });

await page.goto(`${BASE}/privacy`, { waitUntil: "networkidle" });
await page.screenshot({ path: shot("07-privacy") });

const mobile = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, reducedMotion: "reduce" });
const phone = await mobile.newPage();
await mock(phone);
await phone.goto(`${BASE}/analysis/${id}`, { waitUntil: "networkidle" });
await phone.waitForTimeout(1500);
await phone.screenshot({ path: shot("06-mobile-report") });

await browser.close();
console.log("ok");
