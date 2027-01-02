import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

type Issue = { loc: (string | number)[]; msg: string };

function describe(detail: unknown, status: number): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return (detail as Issue[])
      .map((d) => {
        const field = d.loc.filter((p) => p !== "body").join(" › ").replaceAll("_", " ");
        return `${field ? `${field}: ` : ""}${d.msg.replace(/^Value error, /, "")}`;
      })
      .join(". ");
  }
  return status >= 502 ? "APPLY is not responding. It may still be starting." : `Something went wrong (${status}).`;
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  const form = body instanceof FormData;
  let r: Response;
  try {
    r = await fetch(`/api${path}`, {
      method,
      headers: {
        "X-Requested-With": "apply",
        ...(body !== undefined && !form ? { "Content-Type": "application/json" } : {}),
      },
      body: body === undefined ? undefined : form ? body : JSON.stringify(body),
    });
  } catch {
    throw new ApiError(0, "Could not reach APPLY. Check that it is running and you are on the same network.");
  }
  if (!r.ok) {
    const data = await r.json().catch(() => null);
    if (r.status === 401 && !path.startsWith("/auth/")) window.dispatchEvent(new Event("signed-out"));
    throw new ApiError(r.status, describe(data?.detail, r.status));
  }
  return (r.status === 204 ? undefined : await r.json()) as T;
}

export const api = {
  get: <T>(p: string) => request<T>("GET", p),
  post: <T = unknown>(p: string, body: unknown = {}) => request<T>("POST", p, body),
  put: <T = unknown>(p: string, body: unknown) => request<T>("PUT", p, body),
  patch: <T = unknown>(p: string, body: unknown) => request<T>("PATCH", p, body),
  del: (p: string) => request("DELETE", p),
};

/** Load a path and keep it fresh. Passing null loads nothing. */
export function useApi<T>(path: string | null, every = 0) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: string }>({ path });
  const current = useRef(path);
  current.current = path;

  const reload = useCallback(async () => {
    if (path === null) return;
    try {
      const data = await api.get<T>(path);
      if (current.current === path) setState({ path, data });
    } catch (e) {
      // Keep showing what we have when a refresh fails.
      if (current.current === path)
        setState((s) => ({ path, data: s.path === path ? s.data : undefined, error: (e as Error).message }));
    }
  }, [path]);

  useEffect(() => {
    void reload();
    if (!every) return;
    const t = setInterval(() => document.visibilityState === "visible" && void reload(), every);
    return () => clearInterval(t);
  }, [reload, every]);

  const fresh = state.path === path;
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, stale: state.data, reload };
}

// --- shapes returned by the backend

export type JobRow = {
  id: number; company: string; title: string; location: string; remote: boolean | null; url: string; category: string;
  seniority: string; industry: string; min_years: number | null; comp_min: number | null; comp_max: number | null;
  comp_currency: string; posted_at: string | null; discovered_at: string; closed: boolean; source: string;
  score: number | null; decision: string; application_id: number; status: string; status_reason: string; skipped: boolean;
};
export type JobFull = JobRow & {
  description: string; department: string; score_engine: string;
  score_detail: { dimensions: Record<string, { score: number; reason: string }>; concerns: string[]; summary: string } | null;
};
export type AppRow = {
  id: number; job_id: number; company: string; title: string; location: string; url: string; category: string;
  score: number | null; status: string; status_reason: string; submit_state: string; submitted_at: string | null;
  updated_at: string; confirmation: string; ats: string; open_questions: number; notes: string;
};
export type Answer = {
  id: number; question: string; type: string; options: string[]; required: boolean; value: string; source: string;
  status: string; sensitivity: string; reason: string; page: number;
};
export type AppFull = AppRow & {
  resume_id: number | null; resume_name: string; resume_reason: string; cover_letter: string; cover_letter_flags: string[];
  cover_letter_approved: boolean; approved_at: string | null; validation_errors: string[]; last_step: string;
  submit_started_at: string | null; answers: Answer[];
  events: { id: number; at: string; kind: string; message: string; screenshot: string }[];
  account: { id: number; employer: string; status: string } | null;
};
export type LiveRun = {
  id: number; application_id: number; company: string; title: string; state: string; reason: string; step: string;
  command: string; started_at: string; stale: boolean;
};
export type Resume = {
  id: number; name: string; filename: string; categories: string[]; is_default: boolean; created_at: string; words: number;
};
export type Settings = {
  mode: "discovery" | "assisted" | "automatic";
  filters: {
    categories: string[]; locations: string[]; include_remote: boolean; us_only: boolean; seniorities: string[]; industries: string[]; excluded_titles: string[];
    min_compensation: number | null; max_required_years: number | null; posted_within_days: number | null;
    keywords: string[]; excluded_keywords: string[];
  };
  thresholds: { eligible: number; review: number };
  limits: {
    daily_applications: number; daily_submissions: number; browser_concurrency: number;
    seconds_between_applications: number; seconds_between_requests: number;
  };
  ai: {
    enabled: boolean; model: string; effort: "low" | "medium" | "high"; screen_jobs: boolean; screen_min_local_score: number;
    draft_answers: boolean; interpret_forms: boolean; cover_letters: boolean;
  };
  approval: { auto_submit_categories: string[]; allow_account_creation: boolean; account_username: string };
  browser: { manual_hold_minutes: number; screenshot_retention_days: number };
  notifications: { webhook_kind: string; notify_info: boolean; notify_action: boolean; notify_error: boolean };
  security: { backup_retention: number };
};
export type SettingsResponse = {
  settings: Settings; options: { categories: string[]; seniorities: string[] }; anthropic_key: string;
  webhook_set: boolean; live_submission: boolean; timezone: string;
};
export type Overview = {
  jobs_discovered: number; jobs_this_week: number; submitted: number; pending_review: number; interviews: number;
  rejections: number; offers: number; response_rate: number | null; weeks: { week: string; count: number }[];
  prepared_today: number; submitted_today: number; mode: Settings["mode"]; live_submission: boolean;
};
