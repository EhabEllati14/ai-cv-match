// The last submitted form, kept in memory for this tab only (never stored on disk), so a failed
// job link can come back to "paste the text instead" without uploading the CV again (UI-12).
export interface Draft {
  file: File | null;
  jobText: string;
  jobUrl: string;
  tab: "text" | "url";
}

let current: Draft | null = null;

export function saveDraft(draft: Draft): void {
  current = draft;
}

export function takeDraft(): Draft | null {
  return current;
}

export function clearDraft(): void {
  current = null;
}
