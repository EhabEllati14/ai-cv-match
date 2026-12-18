"use client";

import { useEffect, useId, useState } from "react";

import { AtsChecklist, QaBadge } from "@/components/AtsChecklist";
import { CvPreview, changedBullets } from "@/components/CvPreview";
import { ErrorBanner } from "@/components/ErrorBanner";
import { Card, Icon, buttonPrimary, buttonSecondary, focusRing } from "@/components/ui";
import { ApiError, api, downloadUrl } from "@/lib/api";
import { messageFor } from "@/lib/messages";
import { usePolling } from "@/lib/poll";
import type { AnalysisView, GenerationList, GenerationView } from "@/lib/types";
import { INSTRUCTION_MAX } from "@/lib/validation";

const MAX_ATTEMPTS = 3;
const active = (list: GenerationList) => list.generations.some((g) => g.status === "queued" || g.status === "running");

export function Workspace({ analysis }: { analysis: AnalysisView }) {
  const [version, setVersion] = useState(0);
  const { data: list } = usePolling(() => api.listGenerations(analysis.id), (l) => !active(l), `${analysis.id}:${version}`);
  const [views, setViews] = useState<Record<string, GenerationView>>({});
  const [shown, setShown] = useState<string | null>(null);
  const [compareWith, setCompareWith] = useState<string | null>(null);
  const [instruction, setInstruction] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const instructionId = useId();

  const completed = list?.generations.filter((g) => g.status === "completed") ?? [];
  const current = shown ?? completed.at(-1)?.id ?? null;
  const listKey = list?.generations.map((g) => `${g.id}:${g.status}:${g.is_selected}`).join(",") ?? "";

  useEffect(() => {
    if (!list) return;
    let cancelled = false;
    void Promise.all(list.generations.map((g) => api.getGeneration(g.id))).then((all) => {
      if (!cancelled) setViews(Object.fromEntries(all.map((g) => [g.id, g])));
    });
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload only when the list really changes
  }, [listKey]);

  async function createAttempt() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await api.createGeneration(analysis.id, instruction);
      setInstruction("");
      setShown(null);
      setVersion((v) => v + 1);
    } catch (err) {
      setError(messageFor(err instanceof ApiError ? err.code : "INTERNAL_ERROR"));
    } finally {
      setBusy(false);
    }
  }

  async function select(id: string) {
    try {
      await api.selectGeneration(id);
      setVersion((v) => v + 1);
    } catch (err) {
      setError(messageFor(err instanceof ApiError ? err.code : "INTERNAL_ERROR"));
    }
  }

  if (!list)
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-ink-3">
        <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-line border-t-ink" />
        Loading your CV versions…
      </p>
    );
  const attemptsLeft = list.attempts_left;
  const running = active(list);
  const view = current ? views[current] : undefined;
  const other = compareWith ? views[compareWith] : undefined;
  const failed = list.generations.find((g) => g.status === "failed");

  return (
    <section aria-labelledby="workspace-heading" className="flex flex-col gap-6">
      <Card className="flex flex-col gap-4 p-5 sm:p-6">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div className="flex flex-col gap-1">
            <h2 id="workspace-heading" className="text-lg font-semibold">
              Optimized CV versions
            </h2>
            <p className="max-w-xl text-sm leading-relaxed text-ink-3">
              Each version keeps every employer, title, date and number from your CV. Compare them and download the one
              you like.
            </p>
          </div>
          <p className="text-sm text-ink-3" aria-live="polite">
            Attempts left: {attemptsLeft}
            {running ? " · creating a new version…" : ""}
          </p>
        </div>
        <ol aria-label="Generation timeline" className="flex flex-wrap gap-2">
          {Array.from({ length: MAX_ATTEMPTS }, (_, i) => {
            const gen = list.generations.find((g) => g.attempt_no === i + 1);
            const label = !gen
              ? "Available"
              : gen.status === "completed"
                ? "Generated"
                : gen.status === "failed"
                  ? "Failed"
                  : "In progress";
            const pressed = gen?.id === current;
            return (
              <li key={i}>
                <button
                  type="button"
                  disabled={gen?.status !== "completed"}
                  aria-pressed={pressed}
                  onClick={() => gen && setShown(gen.id)}
                  className={`flex items-center gap-2 rounded-full border px-3.5 py-1.5 text-sm font-medium transition-colors disabled:cursor-default ${focusRing} ${
                    pressed
                      ? "border-accent bg-accent text-white"
                      : gen?.status === "completed"
                        ? "border-line-2 bg-card text-ink-2 hover:bg-paper"
                        : "border-line bg-paper text-ink-3"
                  }`}
                >
                  {gen && gen.status !== "completed" && gen.status !== "failed" ? (
                    <span aria-hidden="true" className="h-3 w-3 animate-spin rounded-full border-2 border-line-2 border-t-ink" />
                  ) : null}
                  <span className="tabular-nums opacity-75">{String(i + 1).padStart(2, "0")}</span> {label}
                  {gen?.is_selected ? " · selected" : ""}
                </button>
              </li>
            );
          })}
        </ol>
      </Card>
      {failed && !running ? (
        <ErrorBanner message={`The last version could not be created: ${messageFor(views[failed.id]?.error?.code ?? "INTERNAL_ERROR")} It did not use up an attempt.`} />
      ) : null}
      {error ? <ErrorBanner message={error} /> : null}

      {view?.optimized_cv ? (
        <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <div className="flex min-w-0 flex-col gap-4">
            {completed.length > 1 ? (
              <label className="flex items-center gap-2 self-end text-sm text-ink-2">
                Compare with{" "}
                <select
                  value={compareWith ?? ""}
                  onChange={(e) => setCompareWith(e.target.value || null)}
                  className={`rounded-md border border-line-2 bg-card px-3 py-1.5 text-sm hover:border-ink-3 ${focusRing}`}
                >
                  <option value="">—</option>
                  {completed
                    .filter((g) => g.id !== view.id)
                    .map((g) => (
                      <option key={g.id} value={g.id}>
                        Version {g.attempt_no}
                      </option>
                    ))}
                </select>
              </label>
            ) : null}
            {other?.optimized_cv ? (
              <div className="grid gap-4 xl:grid-cols-2" aria-label="Compare versions">
                <div className="flex min-w-0 flex-col gap-2">
                  <p className="text-xs text-ink-3">Version {other.attempt_no}</p>
                  <CvPreview cv={other.optimized_cv} />
                </div>
                <div className="flex min-w-0 flex-col gap-2">
                  <p className="text-xs text-ink-3">Version {view.attempt_no} (changes highlighted)</p>
                  <CvPreview cv={view.optimized_cv} highlight={changedBullets(other.optimized_cv, view.optimized_cv)} />
                </div>
              </div>
            ) : (
              <div key={view.id} className="rise">
                <CvPreview cv={view.optimized_cv} />
              </div>
            )}
          </div>

          <aside aria-label="Version details" className="flex flex-col gap-4 lg:sticky lg:top-18">
            <Card className="flex flex-col gap-4 p-5">
              <QaBadge gen={view} />
              {view.downloads ? (
                <div className="flex flex-col gap-2">
                  <a href={downloadUrl(view.id, "pdf")} download className={buttonPrimary}>
                    <Icon.Download />
                    Download PDF
                  </a>
                  <a href={downloadUrl(view.id, "docx")} download className={buttonSecondary}>
                    <Icon.Download />
                    Download DOCX
                  </a>
                </div>
              ) : null}
              <button type="button" onClick={() => void select(view.id)} disabled={view.is_selected} className={buttonSecondary}>
                {view.is_selected ? (
                  <>
                    <Icon.Check />
                    Selected
                  </>
                ) : (
                  "Use this version"
                )}
              </button>
            </Card>
            <Card className="p-5">
              <AtsChecklist gen={view} />
            </Card>
            {view.optimized_cv.change_log.length ? (
              <Card className="flex flex-col gap-3 p-5">
                <h3 className="font-semibold">What changed</h3>
                <ul className="flex flex-col gap-2 text-sm text-ink-2">
                  {view.optimized_cv.change_log.map((c) => (
                    <li key={c} className="flex gap-2.5 leading-relaxed">
                      <span aria-hidden="true" className="mt-2 h-1.5 w-1.5 shrink-0 rounded-full bg-ink-3" />
                      {c}
                    </li>
                  ))}
                </ul>
              </Card>
            ) : null}
          </aside>
        </div>
      ) : null}

      {attemptsLeft > 0 ? (
        <Card className="flex flex-col gap-3 p-5 sm:p-6">
          <label htmlFor={instructionId} className="font-semibold">
            Instruction for the next version (optional)
          </label>
          <textarea
            id={instructionId}
            value={instruction}
            onChange={(e) => setInstruction(e.target.value.slice(0, INSTRUCTION_MAX))}
            maxLength={INSTRUCTION_MAX}
            rows={3}
            aria-describedby={`${instructionId}-count`}
            className="w-full rounded-md border border-line-2 bg-card p-3.5 text-[15px] leading-relaxed transition-colors placeholder:text-ink-3 hover:border-ink-3 outline-none focus-visible:border-accent focus-visible:ring-1 focus-visible:ring-accent"
            placeholder="For example: emphasise my backend work"
          />
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p id={`${instructionId}-count`} className="text-xs text-ink-3">
              {instruction.length} / {INSTRUCTION_MAX}
            </p>
            <button type="button" onClick={() => void createAttempt()} disabled={busy || running} className={buttonPrimary}>
              Create version {MAX_ATTEMPTS - attemptsLeft + 1}
            </button>
          </div>
        </Card>
      ) : (
        <p className="text-sm text-ink-3">You have used all 3 versions for this job.</p>
      )}
    </section>
  );
}
