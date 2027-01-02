import { useState } from "react";
import { useSearchParams } from "react-router";
import { api, useApi } from "../api";
import { ago, dateTime, words } from "../format";
import { Action, Load, Page, Select, Tabs } from "../ui";

type Task = {
  id: number; kind: string; status: string; attempts: number; max_attempts: number; payload: Record<string, unknown>; error: string;
  result: Record<string, unknown> | null; created_at: string; started_at: string | null; finished_at: string | null; run_after: string;
};
const TONE: Record<string, string> = { failed: "text-bad", running: "text-link", queued: "text-ink" };
const KIND: Record<string, string> = {
  apply: "Work on an application", discover: "Discover new postings", discover_company: "Check one company", score: "Score and shortlist",
  prepare: "Prepare eligible applications", gmail_sync: "Check Gmail", summary: "Daily summary", backup: "Back up the database", cleanup: "Clean up old files",
};

export function Activity() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") ?? "tasks";
  return (
    <Page title="Activity">
      <Tabs value={tab} onChange={(t) => setParams({ tab: t })} items={[["tasks", "Tasks"], ["audit", "Security and changes"], ["logs", "Logs"]]} />
      {tab === "audit" ? <Audit /> : tab === "logs" ? <Logs /> : <Tasks />}
    </Page>
  );
}

function outcome(t: Task): string {
  if (t.status === "queued" && t.attempts) return `Trying again ${dateTime(t.run_after)}. ${t.error}`;
  if (t.error && t.status !== "done") return t.error;
  return Object.entries(t.result ?? {})
    .filter(([k, v]) => k !== "status" && v !== "" && v !== null && typeof v !== "object")
    .map(([k, v]) => (typeof v === "string" ? v : `${v} ${k.replaceAll("_", " ")}`))
    .join(", ");
}

function Tasks() {
  const q = useApi<Task[]>("/tasks", 4000);
  return (
    <Load q={q} empty="Nothing has run yet.">
      {(rows) => (
        <ul className="divide-y divide-line border-y border-line">
          {rows.map((t) => (
            <li key={t.id} className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 py-2.5 md:grid-cols-[14rem_6rem_minmax(0,1fr)_7rem_5rem]">
              <span>{KIND[t.kind] ?? words(t.kind)}</span>
              <span className={TONE[t.status] ?? "text-dim"}>{words(t.status)}</span>
              <span className="min-w-0 break-words text-dim max-md:col-span-2">{outcome(t)}</span>
              <span className="text-sm text-dim md:text-right">{ago(t.finished_at ?? t.started_at ?? t.created_at)}</span>
              <span className="text-right">
                {t.status === "queued" && (
                  <Action kind="quiet" className="-my-2" run={async () => { await api.post(`/tasks/${t.id}/cancel`); await q.reload(); }}>
                    Cancel
                  </Action>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
    </Load>
  );
}

function Audit() {
  const q = useApi<{ id: number; at: string; actor: string; action: string; target: string; detail: Record<string, unknown>; ip: string }[]>("/audit?limit=200");
  return (
    <Load q={q} empty="Nothing recorded yet.">
      {(rows) => (
        <ul className="divide-y divide-line border-y border-line">
          {rows.map((x) => (
            <li key={x.id} className="grid gap-x-4 py-2 md:grid-cols-[9rem_15rem_minmax(0,1fr)_9rem]">
              <time className="num text-dim">{dateTime(x.at)}</time>
              <span>{words(x.action.replaceAll(".", " "))}</span>
              <span className="min-w-0 break-words text-dim">
                {Object.entries(x.detail ?? {}).map(([k, v]) => `${k.replaceAll("_", " ")}: ${Array.isArray(v) ? v.join(", ") || "none" : v}`).join("; ")}
              </span>
              <span className="text-dim md:text-right">{x.ip || (x.actor === "user" ? "You" : "Automatic")}</span>
            </li>
          ))}
        </ul>
      )}
    </Load>
  );
}

function Logs() {
  const [service, setService] = useState("browser");
  const [level, setLevel] = useState("ALL");
  const q = useApi<Record<string, unknown>[]>(`/logs?service=${service}&level=${level}`, 5000);
  return (
    <>
      <div className="mb-4 grid max-w-md grid-cols-2 gap-2">
        <Select aria-label="Service" value={service} onChange={(e) => setService(e.target.value)} options={[["browser", "Browser worker"], ["scheduler", "Scheduler"], ["api", "Dashboard server"]]} />
        <Select aria-label="Level" value={level} onChange={(e) => setLevel(e.target.value)} options={[["ALL", "Everything"], ["WARNING", "Warnings and errors"], ["ERROR", "Errors only"]]} />
      </div>
      <Load q={q} empty="No entries.">
        {(rows) => (
          <ul className="divide-y divide-line border-y border-line font-mono text-xs">
            {rows.map((r, i) => {
              const { ts, at, time, level: l, msg, message, logger: _, ...rest } = r as Record<string, string>;
              const extra = Object.entries(rest).map(([k, v]) => `${k}=${typeof v === "object" ? JSON.stringify(v) : v}`).join(" ");
              return (
                <li key={i} className="py-1.5 break-words whitespace-pre-wrap">
                  <span className="text-dim">{dateTime(ts ?? at ?? time ?? "")} </span>
                  <span className={l === "ERROR" ? "text-bad" : l === "WARNING" ? "text-warn" : ""}>{msg ?? message}</span> <span className="text-dim">{extra}</span>
                </li>
              );
            })}
          </ul>
        )}
      </Load>
    </>
  );
}
