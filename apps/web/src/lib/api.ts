import type { components } from "@/lib/openapi";

type Schemas = components["schemas"];

export type Environment = Schemas["EnvironmentResponse"];
export type Project = Schemas["ProjectResponse"];
export type Auth = Schemas["AuthResponse"];
export type ContentPart = Schemas["ContentPart-Output"];
export type Span = Schemas["CanonicalSpan-Output"];
export type EvalResult = Schemas["EvalResult"];
export type TraceSummary = Schemas["TraceSummary"];
export type TracePage = Schemas["TracePage"];
export type TraceDetail = Schemas["TraceDetail"];
export type Overview = Schemas["OverviewResponse"];

const API_URL = process.env.NEXT_PUBLIC_RUNSENTRY_API_URL ?? "";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    credentials: "include",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({ detail: response.statusText }))) as { detail?: string };
    throw new Error(body.detail ?? `Request failed (${response.status})`);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  me: () => request<Auth>("/api/v1/auth/me"),
  login: (email: string, password: string) =>
    request<Auth>("/api/v1/auth/login", { method: "POST", body: JSON.stringify({ email, password }) }),
  logout: (csrf: string) =>
    request<void>("/api/v1/auth/logout", { method: "POST", headers: { "X-CSRF-Token": csrf } }),
  projects: () => request<Project[]>("/api/v1/projects"),
  overview: (projectId: string, environmentId?: string, hours = 24) => {
    const query = new URLSearchParams({ hours: String(hours) });
    if (environmentId) query.set("environment_id", environmentId);
    return request<Overview>(`/api/v1/projects/${projectId}/dashboard/overview?${query}`);
  },
  traces: (projectId: string, filters: Record<string, string>) =>
    request<TracePage>(`/api/v1/projects/${projectId}/traces?${new URLSearchParams(filters)}`),
  trace: (projectId: string, traceId: string) =>
    request<TraceDetail>(`/api/v1/projects/${projectId}/traces/${traceId}`),
};
