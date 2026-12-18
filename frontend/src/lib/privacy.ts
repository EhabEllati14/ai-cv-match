// Consent text exactly as specified in spec 07 §6 / FR-7.4 (PRV-04): shown before upload and on
// the privacy page, so what users agree to and what the notice says can never drift apart.
export const CONSENT_TEXT =
  "Your CV and the job description are processed by Google's Gemini API to create this analysis. " +
  "On the free tier, Google may use this data to improve its products. Your data is deleted " +
  "automatically after 24 hours, or immediately when you press Delete my data. Don't upload CVs " +
  "of other people without their permission.";

// Backend defaults: DATA_RETENTION_HOURS (sliding) and SESSION_MAX_HOURS (hard cap, SES-06).
export const RETENTION_HOURS = 24;
export const MAX_SESSION_HOURS = 72;
