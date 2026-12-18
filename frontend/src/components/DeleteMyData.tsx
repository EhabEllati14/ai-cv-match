"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { ApiError, api } from "@/lib/api";
import { clearDraft } from "@/lib/draft";
import { messageFor } from "@/lib/messages";

/** FR-7.3 / UI-23: two-step delete, then back to an empty input screen with a confirmation. */
export function DeleteMyData({ onDone }: { onDone?: () => void }) {
  const router = useRouter();
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await api.deleteSession();
    } catch (err) {
      // No session means there is nothing left to delete.
      if (!(err instanceof ApiError && err.code === "SESSION_REQUIRED")) {
        setError(messageFor(err instanceof ApiError ? err.code : "INTERNAL_ERROR"));
        setBusy(false);
        return;
      }
    }
    clearDraft();
    setConfirming(false);
    setBusy(false);
    if (onDone) onDone();
    else router.push("/?deleted=1");
  }

  if (!confirming) {
    return (
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="rounded px-1 py-1 text-ink-2 transition-colors hover:text-missing outline-none focus-visible:ring-2 focus-visible:ring-accent"
      >
        Delete my data
      </button>
    );
  }
  return (
    <div role="group" aria-label="Confirm deletion" className="flex flex-wrap items-center justify-end gap-2 text-ink [animation:var(--animate-fade)]">
      <span className="hidden sm:inline">Delete your CV, analyses and CV versions now?</span>
      <button
        type="button"
        onClick={() => void remove()}
        disabled={busy}
        className="rounded-full bg-missing px-3 py-1 font-semibold text-white transition-opacity hover:opacity-90 outline-none focus-visible:ring-2 focus-visible:ring-accent"
      >
        {busy ? "Deleting…" : "Yes, delete"}
      </button>
      <button type="button" onClick={() => setConfirming(false)} className="rounded-full px-2 py-1.5 text-ink-2 hover:text-ink outline-none focus-visible:ring-2 focus-visible:ring-accent">
        Cancel
      </button>
      {error ? (
        <span role="alert" className="text-missing">
          {error}
        </span>
      ) : null}
    </div>
  );
}
