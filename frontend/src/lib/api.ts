// Typed client for the backend (spec 05). Same-origin `/api/v1` (Next rewrites to the backend),
// cookie session, CSRF header on every state-changing call, error envelope → ApiError.
import type { AnalysisCreated, AnalysisView, GenerationCreated, GenerationList, GenerationView } from "./types";

export const API = "/api/v1";
const CSRF = { "X-Requested-With": "cvm-web" };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API}${path}`, {
      credentials: "same-origin",
      ...init,
      headers: { ...(init.method && init.method !== "GET" ? CSRF : {}), ...init.headers },
    });
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Network error");
  }
  if (response.status === 204) return undefined as T;
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const error = (body as { error?: { code?: string; message?: string } } | null)?.error;
    const retry = Number(response.headers.get("Retry-After"));
    throw new ApiError(
      response.status,
      error?.code ?? "INTERNAL_ERROR",
      error?.message ?? "Request failed",
      Number.isFinite(retry) && retry > 0 ? retry : null,
    );
  }
  return body as T;
}

export const api = {
  ensureSession: () => request<{ expires_at: string }>("/session", { method: "POST" }),
  deleteSession: () => request<void>("/session", { method: "DELETE" }),
  createAnalysis: (form: FormData) => request<AnalysisCreated>("/analyses", { method: "POST", body: form }),
  getAnalysis: (id: string) => request<AnalysisView>(`/analyses/${encodeURIComponent(id)}`),
  listGenerations: (analysisId: string) =>
    request<GenerationList>(`/analyses/${encodeURIComponent(analysisId)}/generations`),
  createGeneration: (analysisId: string, instruction: string) =>
    request<GenerationCreated>(`/analyses/${encodeURIComponent(analysisId)}/generations`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction: instruction.trim() || null }),
    }),
  getGeneration: (id: string) => request<GenerationView>(`/generations/${encodeURIComponent(id)}`),
  selectGeneration: (id: string) =>
    request<GenerationView>(`/generations/${encodeURIComponent(id)}/select`, { method: "POST" }),
};

export function downloadUrl(generationId: string, format: "pdf" | "docx"): string {
  return `${API}/generations/${encodeURIComponent(generationId)}/download?format=${format}`;
}
