"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { ErrorBanner } from "@/components/ErrorBanner";
import { JobInput, type JobTab } from "@/components/JobInput";
import { UploadDropzone } from "@/components/UploadDropzone";
import { buttonPrimary, focusRing } from "@/components/ui";
import { ApiError, api } from "@/lib/api";
import { saveDraft, takeDraft } from "@/lib/draft";
import { messageFor } from "@/lib/messages";
import { CONSENT_TEXT } from "@/lib/privacy";
import { jobTextError, jobUrlError } from "@/lib/validation";

/** Language of the optimized CV (API `output_language`, spec 05 §2); "auto" = the CV's own language. */
export const OUTPUT_LANGUAGES = [
  ["auto", "Same as my CV"],
  ["en", "English"],
  ["ar", "Arabic (العربية)"],
  ["he", "Hebrew (עברית)"],
] as const;
type OutputLanguage = (typeof OUTPUT_LANGUAGES)[number][0];

interface Props {
  /** Open on the "paste text" tab with the previous CV (after an unreadable job link, UI-12). */
  pasteInstead?: boolean;
  onNavigate?: (path: string) => void;
}

export function AnalyzeForm({ pasteInstead = false, onNavigate }: Props) {
  const router = useRouter();
  // After an unreadable job link the previous CV comes back on the "paste text" tab (UI-12).
  const [draft] = useState(() => (pasteInstead ? takeDraft() : null));
  const [file, setFile] = useState<File | null>(draft?.file ?? null);
  const [tab, setTab] = useState<JobTab>("text");
  const [text, setText] = useState(draft?.jobText ?? "");
  const [url, setUrl] = useState("");
  const [consent, setConsent] = useState(false);
  const [analysisOnly, setAnalysisOnly] = useState(false);
  const [outputLanguage, setOutputLanguage] = useState<OutputLanguage>("auto");
  const [touched, setTouched] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [waitSeconds, setWaitSeconds] = useState(0);
  const inFlight = useRef(false);

  useEffect(() => {
    if (waitSeconds <= 0) return;
    const timer = setTimeout(() => setWaitSeconds((s) => s - 1), 1000);
    return () => clearTimeout(timer);
  }, [waitSeconds]);

  const jobError = tab === "text" ? jobTextError(text) : jobUrlError(url);
  const ready = Boolean(file) && !jobError && consent && !busy && waitSeconds === 0;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setTouched(true);
    if (!ready || inFlight.current || !file) return;
    inFlight.current = true; // UI-07: a second click before the first answer sends nothing
    setBusy(true);
    setError(null);
    const form = new FormData();
    form.append("cv_file", file);
    if (tab === "text") form.append("job_text", text);
    else form.append("job_url", url.trim());
    form.append("consent", "true");
    form.append("mode", analysisOnly ? "analysis_only" : "full");
    form.append("output_language", outputLanguage);
    saveDraft({ file, jobText: text, jobUrl: url, tab });
    try {
      await api.ensureSession();
      const created = await api.createAnalysis(form);
      const path = `/analysis/${created.analysis_id}`;
      if (onNavigate) onNavigate(path);
      else router.push(path);
    } catch (err) {
      const apiError = err instanceof ApiError ? err : new ApiError(0, "INTERNAL_ERROR", "");
      setError(messageFor(apiError.code));
      if (apiError.code === "RATE_LIMITED" && apiError.retryAfter) setWaitSeconds(apiError.retryAfter);
      inFlight.current = false;
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-6" aria-busy={busy}>
      <section aria-labelledby="cv-heading" className="flex flex-col gap-3">
        <h2 id="cv-heading" className="text-base font-semibold">
          Your CV
        </h2>
        <UploadDropzone file={file} onChange={setFile} />
      </section>
      <section aria-labelledby="job-heading" className="flex flex-col gap-3">
        <h2 id="job-heading" className="text-base font-semibold">
          The job
        </h2>
        <JobInput tab={tab} onTab={setTab} text={text} onText={setText} url={url} onUrl={setUrl} touched={touched} />
      </section>
      <section aria-label="Options" className="flex flex-col gap-4 border-t border-line pt-5 text-sm">
        <label className="flex flex-wrap items-center justify-between gap-2">
          <span className="text-ink-2">Language of the optimized CV</span>
          <select
            value={outputLanguage}
            onChange={(e) => setOutputLanguage(e.target.value as OutputLanguage)}
            className={`rounded-md border border-line-2 bg-card px-3 py-1.5 text-sm transition-colors hover:border-ink-3 ${focusRing}`}
          >
            {OUTPUT_LANGUAGES.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            checked={analysisOnly}
            onChange={(e) => setAnalysisOnly(e.target.checked)}
            className={`mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-accent)] ${focusRing}`}
          />
          <span className="text-ink-2">Only analyse my match (create the optimized CV later)</span>
        </label>
        <label className="flex cursor-pointer items-start gap-3">
          <input
            type="checkbox"
            checked={consent}
            onChange={(e) => setConsent(e.target.checked)}
            className={`mt-0.5 h-4 w-4 shrink-0 accent-[var(--color-accent)] ${focusRing}`}
          />
          <span className="leading-relaxed text-ink-2">
            I agree. {CONSENT_TEXT} Read the{" "}
            <Link href="/privacy" className="font-semibold text-accent hover:underline">
              privacy notice
            </Link>
            .
          </span>
        </label>
      </section>
      {error ? <ErrorBanner message={waitSeconds > 0 ? `${error} (${waitSeconds}s)` : error} /> : null}
      <div className="flex justify-end border-t border-line pt-5">
        <button type="submit" disabled={!ready} className={`${buttonPrimary} w-full sm:w-auto sm:min-w-40`}>
          {busy ? (
            <>
              <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-white/30 border-t-white" />
              Uploading…
            </>
          ) : (
            "Analyze"
          )}
        </button>
      </div>
    </form>
  );
}
