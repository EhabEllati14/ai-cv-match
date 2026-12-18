// Client-side checks that mirror the server rules (spec 05 §2), so users see problems before
// uploading. The server re-checks everything.
export const MAX_UPLOAD_BYTES = 5 * 1024 * 1024;
export const JOB_TEXT_MIN = 300;
export const JOB_TEXT_MAX = 20_000;
export const URL_MAX = 2048;
export const INSTRUCTION_MAX = 500;

const ACCEPTED = [".pdf", ".docx"];

export function fileError(file: File): string | null {
  const name = file.name.toLowerCase();
  if (!ACCEPTED.some((ext) => name.endsWith(ext))) return "PDF or DOCX only.";
  if (file.size === 0) return "This file is empty.";
  if (file.size > MAX_UPLOAD_BYTES) return "The file is larger than 5 MB.";
  return null;
}

export function jobTextError(text: string): string | null {
  const length = text.trim().length;
  if (length === 0) return "Paste the job description.";
  if (length < JOB_TEXT_MIN) return `At least ${JOB_TEXT_MIN} characters (now ${length}).`;
  if (length > JOB_TEXT_MAX) return `At most ${JOB_TEXT_MAX.toLocaleString("en")} characters.`;
  return null;
}

export function jobUrlError(url: string): string | null {
  const value = url.trim();
  if (!value) return "Enter the job link.";
  if (value.length > URL_MAX) return "The link is too long.";
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return "Use an http(s) link.";
    if (parsed.username || parsed.password) return "Links with a user name or password are not allowed.";
  } catch {
    return "Enter a valid link starting with https://";
  }
  return null;
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}
