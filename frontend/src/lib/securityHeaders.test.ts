// SEC-10 (frontend): CSP with frame-ancestors none, nosniff, Referrer-Policy; HSTS in production.
import { describe, expect, it } from "vitest";

import nextConfig, { securityHeaders } from "../../next.config";

const asMap = (h: { key: string; value: string }[]) => Object.fromEntries(h.map((x) => [x.key, x.value]));

describe("SEC-10 frontend security headers", () => {
  it("production headers", () => {
    const h = asMap(securityHeaders(true));
    expect(h["Content-Security-Policy"]).toContain("frame-ancestors 'none'");
    expect(h["Content-Security-Policy"]).toContain("object-src 'none'");
    expect(h["Content-Security-Policy"]).not.toContain("unsafe-eval");
    expect(h["X-Content-Type-Options"]).toBe("nosniff");
    expect(h["Referrer-Policy"]).toBe("strict-origin-when-cross-origin");
    expect(h["X-Frame-Options"]).toBe("DENY");
    expect(h["Strict-Transport-Security"]).toContain("max-age=");
  });

  it("development allows eval for hot reload and skips HSTS", () => {
    const h = asMap(securityHeaders(false));
    expect(h["Content-Security-Policy"]).toContain("'unsafe-eval'");
    expect(h["Strict-Transport-Security"]).toBeUndefined();
  });

  it("applies to every route and proxies /api to the backend", async () => {
    const rules = await nextConfig.headers!();
    expect(rules[0].source).toBe("/:path*");
    const rewrites = (await nextConfig.rewrites!()) as { source: string; destination: string }[];
    expect(rewrites[0]).toEqual({ source: "/api/:path*", destination: "http://localhost:8000/api/:path*" });
    expect(nextConfig.poweredByHeader).toBe(false);
  });
});
