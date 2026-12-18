// Small shared building blocks for the interface: icons, cards, status pills and the score ring.
// Icons are decorative (aria-hidden); every status also has a text label (never colour only).
import type { CSSProperties, ReactNode } from "react";

import type { Status } from "@/lib/types";

type IconProps = { className?: string };
const stroke = { fill: "none", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round", strokeLinejoin: "round" } as const;

export const Icon = {
  Check: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M5 12.5l4.5 4.5L19 7.5" />
    </svg>
  ),
  Cross: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M7 7l10 10M17 7L7 17" />
    </svg>
  ),
  Half: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <circle cx="12" cy="12" r="7.5" />
      <path d="M12 4.5v15" />
    </svg>
  ),
  Alert: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M12 8v5M12 16.5v.01M10.3 3.9L2.6 17.5A2 2 0 004.3 20.5h15.4a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z" />
    </svg>
  ),
  Arrow: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M5 12h14M13 6l6 6-6 6" />
    </svg>
  ),
  Download: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M12 4v11M7 10.5l5 5 5-5M5 19.5h14" />
    </svg>
  ),
  Chevron: ({ className = "h-4 w-4" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M6 9l6 6 6-6" />
    </svg>
  ),
  Upload: ({ className = "h-5 w-5" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M12 16V5M7 9.5l5-5 5 5M5 19.5h14" />
    </svg>
  ),
  File: ({ className = "h-5 w-5" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M14 3.5H7a2 2 0 00-2 2v13a2 2 0 002 2h10a2 2 0 002-2V8.5z" />
      <path d="M14 3.5v5h5M9 13h6M9 16.5h4" />
    </svg>
  ),
  Shield: ({ className = "h-5 w-5" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M12 3.5l7 3v5.2c0 4.3-2.9 7.6-7 8.8-4.1-1.2-7-4.5-7-8.8V6.5z" />
      <path d="M9 12l2.2 2.2L15.5 10" />
    </svg>
  ),
  Quote: ({ className = "h-5 w-5" }: IconProps) => (
    <svg viewBox="0 0 24 24" className={className} aria-hidden="true" {...stroke}>
      <path d="M9.5 7.5C7 8.3 5.5 10.2 5.5 13v3.5h4V12.5h-2c0-1.6.8-2.6 2-3M18.5 7.5c-2.5.8-4 2.7-4 5.5v3.5h4V12.5h-2c0-1.6.8-2.6 2-3" />
    </svg>
  ),
};

export function Card({ children, className = "", style }: { children: ReactNode; className?: string; style?: CSSProperties }) {
  return (
    <div className={`rounded-lg border border-line bg-card shadow-[var(--shadow-card)] ${className}`} style={style}>
      {children}
    </div>
  );
}

export function Eyebrow({ children }: { children: ReactNode }) {
  return <p className="text-xs font-semibold text-ink-3">{children}</p>;
}

export const STATUS_LABEL: Record<Status, string> = {
  demonstrated: "Demonstrated",
  supported: "Supported (indirect)",
  missing: "Missing",
};

const STATUS_STYLE: Record<Status, string> = {
  demonstrated: "bg-proven-soft text-proven",
  supported: "bg-indirect-soft text-indirect",
  missing: "bg-missing-soft text-missing",
};

export function StatusPill({ status }: { status: Status }) {
  const IconFor = status === "demonstrated" ? Icon.Check : status === "supported" ? Icon.Half : Icon.Cross;
  return (
    <span className={`inline-flex shrink-0 items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[status]}`}>
      <IconFor className="h-3.5 w-3.5" />
      {STATUS_LABEL[status]}
    </span>
  );
}

export function Tag({ children, tone = "neutral" }: { children: ReactNode; tone?: "neutral" | "strong" }) {
  return (
    <span
      className={`ml-0.5 inline-flex translate-y-[-1px] items-center rounded px-1.5 py-px align-middle text-[11px] font-semibold ${
        tone === "strong" ? "bg-missing-soft text-missing" : "border border-line-2 text-ink-3"
      }`}
    >
      {children}
    </span>
  );
}

/** Animated ring; the number is always the real value (no count-up), so it reads correctly at once. */
export function ScoreRing({
  value,
  size = 148,
  label,
  tone = "accent",
}: {
  value: number;
  size?: number;
  label: string;
  tone?: "accent" | "ink";
}) {
  const stroke = Math.max(6, Math.round(size / 16));
  const r = (size - stroke) / 2;
  const full = 2 * Math.PI * r;
  const offset = full * (1 - Math.min(100, Math.max(0, value)) / 100);
  return (
    <div className="relative shrink-0" style={{ width: size, height: size }} role="img" aria-label={`${label}: ${value} out of 100`}>
      <svg width={size} height={size} viewBox={`0 0 ${size} ${size}`} className="-rotate-90" aria-hidden="true">
        <circle cx={size / 2} cy={size / 2} r={r} fill="none" stroke="var(--color-line)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={r}
          fill="none"
          stroke={tone === "accent" ? "var(--color-accent)" : "var(--color-ink)"}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={full}
          strokeDashoffset={offset}
          className="ring-progress"
          style={{ "--ring-full": `${full}` } as CSSProperties}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center" aria-hidden="true">
        <span className="font-semibold leading-none tracking-tight" style={{ fontSize: size * 0.3 }}>
          {value}
        </span>
        <span className="mt-1 text-xs text-ink-3">of 100</span>
      </div>
    </div>
  );
}

export const buttonPrimary =
  "inline-flex items-center justify-center gap-2 rounded-full bg-accent px-5 py-2 text-[15px] font-semibold text-white transition-colors duration-150 hover:bg-accent-ink disabled:cursor-not-allowed disabled:bg-line disabled:text-ink-3 outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2";
export const buttonSecondary =
  "inline-flex items-center justify-center gap-2 rounded-full border border-accent bg-card px-4 py-1.5 text-[15px] font-semibold text-accent transition-colors duration-150 hover:bg-accent-soft disabled:cursor-not-allowed disabled:border-line-2 disabled:text-ink-3 outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2";
export const focusRing = "outline-none focus-visible:ring-2 focus-visible:ring-accent focus-visible:ring-offset-2";
