"use client";

import { useId } from "react";

import { JOB_TEXT_MAX, JOB_TEXT_MIN, jobTextError, jobUrlError } from "@/lib/validation";

export type JobTab = "text" | "url";

interface Props {
  tab: JobTab;
  onTab: (tab: JobTab) => void;
  text: string;
  onText: (text: string) => void;
  url: string;
  onUrl: (url: string) => void;
  touched: boolean;
}

export function JobInput({ tab, onTab, text, onText, url, onUrl, touched }: Props) {
  const base = useId();
  const tabs: { id: JobTab; label: string }[] = [
    { id: "text", label: "Paste job text" },
    { id: "url", label: "Job link" },
  ];
  const length = text.trim().length;
  const error = touched ? (tab === "text" ? jobTextError(text) : jobUrlError(url)) : null;

  return (
    <div>
      <div role="tablist" aria-label="Job description input" className="mb-3 flex gap-5 border-b border-line">
        {tabs.map((t, i) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`${base}-tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls={`${base}-panel-${t.id}`}
            tabIndex={tab === t.id ? 0 : -1}
            onClick={() => onTab(t.id)}
            onKeyDown={(e) => {
              if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
                e.preventDefault();
                onTab(tabs[(i + 1) % tabs.length].id);
              }
            }}
            className={`-mb-px border-b-2 px-0.5 pb-2 text-sm font-semibold transition-colors outline-none focus-visible:ring-2 focus-visible:ring-accent ${
              tab === t.id ? "border-accent text-accent" : "border-transparent text-ink-3 hover:text-ink"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tab === "text" ? (
        <div role="tabpanel" id={`${base}-panel-text`} aria-labelledby={`${base}-tab-text`}>
          <label htmlFor={`${base}-text`} className="sr-only">
            Job description text
          </label>
          <textarea
            id={`${base}-text`}
            value={text}
            onChange={(e) => onText(e.target.value)}
            rows={8}
            maxLength={JOB_TEXT_MAX + 1000}
            aria-invalid={Boolean(error)}
            aria-describedby={`${base}-count`}
            className="w-full rounded-md border border-line-2 bg-card p-3 text-[15px] leading-relaxed transition-colors placeholder:text-ink-3 hover:border-ink-3 outline-none focus-visible:border-accent focus-visible:ring-1 focus-visible:ring-accent aria-[invalid=true]:border-missing resize-y"
            placeholder="Paste the full job description here"
          />
          <p
            id={`${base}-count`}
            className={`mt-1.5 text-right text-xs ${length > JOB_TEXT_MAX ? "text-missing" : "text-ink-3"}`}
            aria-live="polite"
          >
            {length.toLocaleString("en")} / {JOB_TEXT_MAX.toLocaleString("en")} characters (minimum {JOB_TEXT_MIN})
          </p>
        </div>
      ) : (
        <div role="tabpanel" id={`${base}-panel-url`} aria-labelledby={`${base}-tab-url`}>
          <label htmlFor={`${base}-url`} className="sr-only">
            Job link
          </label>
          <input
            id={`${base}-url`}
            type="url"
            inputMode="url"
            value={url}
            onChange={(e) => onUrl(e.target.value)}
            aria-invalid={Boolean(error)}
            placeholder="https://company.example/jobs/ai-engineer"
            className="w-full rounded-md border border-line-2 bg-card p-3 text-[15px] leading-relaxed transition-colors placeholder:text-ink-3 hover:border-ink-3 outline-none focus-visible:border-accent focus-visible:ring-1 focus-visible:ring-accent aria-[invalid=true]:border-missing"
          />
        </div>
      )}
      {error ? (
        <p role="alert" className="mt-1.5 text-sm text-missing">
          {error}
        </p>
      ) : null}
    </div>
  );
}
