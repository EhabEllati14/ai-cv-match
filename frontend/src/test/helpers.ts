import axe from "axe-core";
import { vi } from "vitest";

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function errorResponse(status: number, code: string, headers: Record<string, string> = {}): Response {
  return jsonResponse({ error: { code, message: code, request_id: "r", details: {} } }, status, headers);
}

/** Routes fetch calls by "METHOD path" prefix; records every call. */
export function mockFetch(routes: Record<string, (init?: RequestInit) => Response | Promise<Response>>) {
  const calls: { method: string; url: string; init?: RequestInit }[] = [];
  const fn = vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, init });
    const key = Object.keys(routes).find((k) => `${method} ${url}`.startsWith(k));
    if (!key) throw new Error(`unexpected fetch ${method} ${url}`);
    return routes[key](init);
  });
  vi.stubGlobal("fetch", fn);
  return calls;
}

export function pdfFile(name = "cv.pdf", bytes = 2048, type = "application/pdf"): File {
  return new File([new Uint8Array(bytes)], name, { type });
}

/** axe-core scan: only serious/critical violations fail (UI-14). Colour contrast needs layout. */
export async function seriousA11yViolations(container: Element): Promise<string[]> {
  const result = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  return result.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id);
}
