import { chromium } from "@playwright/test";
import { readFileSync } from "node:fs";
const out = process.argv[2];
const views = JSON.parse(readFileSync(new URL("./views.json", import.meta.url), "utf-8"));
const en = views.en, id = en.analysis.id;
const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, deviceScaleFactor: 1, reducedMotion: "reduce" });
await page.route("**/api/v1/**", (route) => {
  const p = new URL(route.request().url()).pathname;
  const j = (b) => route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(b) });
  if (p.endsWith("/session")) return j({});
  if (p === `/api/v1/analyses/${id}`) return j(en.analysis);
  if (p === `/api/v1/analyses/${id}/generations`) return j(en.list);
  const g = p.match(/\/generations\/([0-9a-f-]{36})$/); return j(en.generations[g[1]]);
});
await page.goto(`http://localhost:3000/analysis/${id}`, { waitUntil: "networkidle" });
await page.waitForTimeout(1200);
const shots = [["top", "Your match analysis"], ["req", "Requirements and evidence"], ["ws", "Optimized CV versions"]];
for (const [name, text] of shots) {
  await page.getByRole("heading", { name: text, exact: true }).first().scrollIntoViewIfNeeded();
  await page.evaluate(() => window.scrollBy(0, -70));
  await page.screenshot({ path: `${out}/d-${name}.png` });
}
await browser.close();
console.log("ok");
