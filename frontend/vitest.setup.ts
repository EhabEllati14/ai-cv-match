import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => cleanup());

// Next's client hooks are not available outside the app router; tests get simple stand-ins.
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  useParams: () => ({}),
}));

// next/font only works inside the Next.js compiler; tests get a font object with stable names.
vi.mock("next/font/google", () => {
  const font = () => ({ className: "font", variable: "font-var", style: { fontFamily: "test" } });
  const names = ["Inter", "Source_Serif_4", "Noto_Sans_Arabic", "Noto_Sans_Hebrew"];
  return Object.fromEntries(names.map((n) => [n, font]));
});

// axe-core probes canvas for icon fonts; jsdom has no canvas, so answer "not available" quietly.
HTMLCanvasElement.prototype.getContext = (() => null) as unknown as HTMLCanvasElement["getContext"];
