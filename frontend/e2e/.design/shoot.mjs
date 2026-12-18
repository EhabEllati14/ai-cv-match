// Design review screenshots: real pages on the running dev server, API answers replayed from
// views.json (real AI output for a synthetic CV). Usage: node e2e/.design/shoot.mjs <outDir> [tag]
import { chromium } from "@playwright/test";
import { readFileSync, mkdirSync } from "node:fs";
import path from "node:path";

const out = process.argv[2];
const tag = process.argv[3] ?? "v";
mkdirSync(out, { recursive: true });
const views = JSON.parse(readFileSync(new URL("./views.json", import.meta.url), "utf-8"));
const en = views.en;
const id = en.analysis.id;
const BASE = "http://localhost:3000";

async function mock(page, { running = false } = {}) {
  await page.route("**/api/v1/**", (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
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

const browser = await chromium.launch();
for (const [name, viewport] of [["desktop", { width: 1440, height: 900 }], ["mobile", { width: 390, height: 844 }]]) {
  const ctx = await browser.newContext({ viewport, deviceScaleFactor: 1, reducedMotion: "reduce" });
  const page = await ctx.newPage();
  await mock(page);
  await page.goto(`${BASE}/`, { waitUntil: "networkidle" });
  await page.screenshot({ path: path.join(out, `${tag}-home-${name}.png`), fullPage: true });
  await page.goto(`${BASE}/analysis/${id}`, { waitUntil: "networkidle" });
  await page.waitForTimeout(1500);
  await page.screenshot({ path: path.join(out, `${tag}-report-${name}.png`), fullPage: true });
  const page2 = await ctx.newPage();
  await mock(page2, { running: true });
  await page2.goto(`${BASE}/analysis/${id}`, { waitUntil: "networkidle" });
  await page2.waitForTimeout(800);
  await page2.screenshot({ path: path.join(out, `${tag}-progress-${name}.png`) });
  await ctx.close();
}
await browser.close();
console.log("ok");
