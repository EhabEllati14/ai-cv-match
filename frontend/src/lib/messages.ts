// Friendly text for every error code the API can return (spec 05 §3). Unknown codes fall back
// to the server's own message, never to raw technical text.
const MESSAGES: Record<string, string> = {
  VALIDATION_ERROR: "Some fields are not valid. Please check them and try again.",
  JOB_INPUT_CONFLICT: "Provide either the job description text or a job link, not both.",
  CONSENT_REQUIRED: "Please accept the data processing notice to continue.",
  SESSION_REQUIRED: "Your session has expired. Please start again.",
  CSRF_HEADER_MISSING: "This request was blocked for security reasons. Please reload the page.",
  NOT_FOUND: "We could not find this analysis. It may have expired or been deleted.",
  ANALYSIS_NOT_READY: "The analysis is not finished yet.",
  GENERATION_IN_PROGRESS: "A CV version is already being created. Please wait for it to finish.",
  ATTEMPTS_EXHAUSTED: "You have used all 3 optimization attempts for this job.",
  EXPORT_NOT_READY: "This file is not ready yet.",
  FILE_TOO_LARGE: "The file is too large. The maximum size is 5 MB.",
  UNSUPPORTED_FILE_TYPE: "Please upload your CV as a PDF or Word (.docx) file.",
  FILE_ENCRYPTED: "This PDF is password-protected. Remove the password and upload it again.",
  TOO_MANY_PAGES: "This document has too many pages. The maximum is 10 pages.",
  CV_TEXT_EMPTY: "We could not read any text in this file.",
  FILE_CORRUPT: "This file seems to be damaged. Please export it again and retry.",
  NOT_A_CV: "This document does not look like a CV.",
  NOT_A_JOB_DESCRIPTION: "This text does not look like a job description.",
  JOB_URL_BLOCKED: "This link cannot be used. Please paste the job description instead.",
  JOB_URL_UNREADABLE: "We could not read that page. Please paste the job description instead.",
  RATE_LIMITED: "Too many requests. Please wait a moment and try again.",
  QUOTA_EXHAUSTED: "The service has reached today's limit. Please try again tomorrow.",
  AI_UNAVAILABLE: "The AI service is temporarily unavailable. Please try again.",
  INTERRUPTED: "The analysis was interrupted. Please start it again.",
  RENDER_FAILED: "We could not create the CV file. Please try again.",
  ROUNDTRIP_CHECK_FAILED: "The CV file did not pass our text check. Please try again.",
  INTERNAL_ERROR: "Something went wrong on our side. Please try again.",
  NETWORK_ERROR: "We could not reach the server. Check your connection and try again.",
};

export function messageFor(code: string, fallback?: string): string {
  return MESSAGES[code] ?? fallback ?? MESSAGES.INTERNAL_ERROR;
}

/** Errors that mean "paste the job text instead" (UI-12). */
export const JOB_URL_ERRORS = new Set(["JOB_URL_BLOCKED", "JOB_URL_UNREADABLE"]);
