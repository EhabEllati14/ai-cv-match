// API types: request/response shells come from the backend OpenAPI schema (npm run gen:types);
// the JSON payloads the API passes through (report result, OptimizedCV) are typed here to match
// backend/app/schemas/ai.py and app/api/analyses.py `report()`.
import type { components } from "./api-schema";

type Schemas = components["schemas"];
export type AnalysisCreated = Schemas["AnalysisCreated"];
export type GenerationCreated = Schemas["GenerationCreated"];
export type GenerationSummary = Schemas["GenerationSummary"];
export type GenerationList = Schemas["GenerationList"];

export type JobStatus = "queued" | "running" | "completed" | "failed";
export type AnalysisStage = "extracting_cv" | "reading_job" | "matching" | "writing_report" | "done";
export type Status = "demonstrated" | "supported" | "missing";
export type Lang = "en" | "ar" | "he";

export interface ErrorInfo {
  code: string;
  message: string;
}

export interface RequirementView {
  id: string;
  text: string;
  category: string;
  importance: "mandatory" | "preferred";
  status: Status;
  evidence: { quote: string; line_start: number; line_end: number }[];
  verified: boolean;
}

export interface Report {
  match_score: number;
  verdict: "strong" | "good" | "partial" | "weak";
  verdict_capped_by_mandatory_gap: boolean;
  categories: { category: string; score: number; requirements_count: number }[];
  requirements: RequirementView[];
  strengths: { title: string; evidence_ref: string[] }[];
  gaps: { requirement_id: string; importance: "mandatory" | "preferred"; advice: string }[];
  assessment: { summary: string; recommendations: string[]; verify_in_interview: string[] };
  job: { title: string; seniority: string; language: string } | null;
  candidate: { name: string; language: string } | null;
  generation_ids: string[];
}

export interface AnalysisView {
  id: string;
  status: JobStatus;
  stage: AnalysisStage | null;
  error: ErrorInfo | null;
  result: Report | null;
}

export interface OptimizedBullet {
  text: string;
  source_entry_id: string;
}

export interface OptimizedCV {
  language: Lang;
  direction: "ltr" | "rtl";
  name: string;
  headline: string;
  contact_line: string[];
  summary: string;
  skills: { label: string; skills: string[] }[];
  experience: {
    source_entry_id: string;
    employer: string;
    title: string;
    date_range: string;
    location?: string | null;
    bullets: OptimizedBullet[];
  }[];
  projects: { source_entry_id: string; name: string; description: string; bullets: OptimizedBullet[] }[];
  education: { source_entry_id: string; institution: string; degree: string; date_range: string; details?: string | null }[];
  certifications: string[];
  languages: string[];
  change_log: string[];
}

export interface AtsCheck {
  id: string;
  label: string;
  passed: boolean;
  weight: number;
  points: number;
}

export interface QaViolation {
  id: string;
  where: string;
  message: string;
  blocking: boolean;
}

export interface GenerationView {
  id: string;
  attempt_no: number;
  status: JobStatus;
  stage: string | null;
  error: ErrorInfo | null;
  repaired: boolean;
  optimized_cv: OptimizedCV | null;
  qa: { passed: boolean; violations: QaViolation[] } | null;
  ats: { score: number; checks: AtsCheck[] } | null;
  page_count: number | null;
  is_selected: boolean;
  instruction: string | null;
  downloads: { pdf: string; docx: string } | null;
  ats_disclaimer: string;
}
