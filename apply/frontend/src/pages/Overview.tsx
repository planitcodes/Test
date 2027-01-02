import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { api, type AppRow, type Overview as Data, type Resume, type SettingsResponse, useApi } from "../api";
import { ago, day, plural } from "../format";
import { Action, Load, Page, Section, Status } from "../ui";

const MODES = { discovery: "Discovery only", assisted: "Assisted", automatic: "Automatic" };

export function Overview() {
  const q = useApi<Data>("/overview", 30000);
  const review = useApi<AppRow[]>("/applications?scope=review", 30000);
  return (
    <Page title="Overview">
      <Setup />
      <Load q={q}>
        {(d) => (
          <>
            <dl className="mb-10 grid grid-cols-2 gap-px overflow-hidden rounded-lg border border-line bg-line sm:grid-cols-3 lg:grid-cols-6">
              <Figure label="Jobs discovered" value={d.jobs_discovered} note={`${d.jobs_this_week} this week`} to="/jobs" />
              <Figure label="Submitted" value={d.submitted} note={`${d.submitted_today} today`} to="/tracker?status=submitted" />
              <Figure label="Pending review" value={d.pending_review} note={`${d.prepared_today} prepared today`} to="/review" />
              <Figure label="Interviews" value={d.interviews} note={d.offers ? plural(d.offers, "offer") : ""} to="/tracker?status=interview" />
              <Figure label="Rejections" value={d.rejections} to="/tracker?status=rejected" />
              <Figure label="Response rate" value={d.response_rate === null ? "–" : `${d.response_rate}%`} note={d.response_rate === null ? "No submissions yet" : "Of submitted"} />
            </dl>
            <div className="grid gap-x-10 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
              <Weeks data={d.weeks} />
              <Section
                title="Waiting for you"
                actions={
                  <Link to="/review" className="text-link">
                    Review queue
                  </Link>
                }
              >
                <Load q={review} empty="Nothing is waiting for you.">
                  {(rows) => (
                    <ul className="divide-y divide-line border-y border-line">
                      {rows.slice(0, 6).map((a) => (
                        <li key={a.id}>
                          <Link to={`/review?id=${a.id}`} className="flex justify-between gap-4 py-2.5 hover:bg-surface">
                            <span className="min-w-0">
                              <span className="block truncate">{a.title}</span>
                              <span className="block truncate text-sm text-dim">
                                {a.company}, {ago(a.updated_at)}
                              </span>
                            </span>
                            <Status value={a.status} />
                          </Link>
                        </li>
                      ))}
                    </ul>
                  )}
                </Load>
              </Section>
            </div>
            <Section
              title="Run now"
              note={
                <>
                  {MODES[d.mode]} mode. {d.live_submission ? "Submitting to real employers is on." : "Submitting to real employers is off, so nothing is sent until you turn it on in the server settings."}
                </>
              }
            >
              <RunNow />
            </Section>
          </>
        )}
      </Load>
    </Page>
  );
}

function Figure({ label, value, note, to }: { label: string; value: ReactNode; note?: string; to?: string }) {
  const body = (
    <>
      <dt className="text-sm text-dim">{label}</dt>
      <dd className="mt-1 text-[1.75rem] leading-tight font-semibold tracking-tight">{typeof value === "number" ? value.toLocaleString("en-US") : value}</dd>
      <dd className="mt-1 min-h-5 text-sm text-dim">{note}</dd>
    </>
  );
  return to ? (
    <div className="bg-bg">
      <Link to={to} className="block h-full p-4 hover:bg-surface">
        {body}
      </Link>
    </div>
  ) : (
    <div className="bg-bg p-4">{body}</div>
  );
}

export function RunNow() {
  const s = useApi<{ kinds: Record<string, string> }>("/schedules");
  return (
    <div className="flex flex-wrap gap-2">
      {Object.entries(s.data?.kinds ?? {}).map(([k, label]) => (
        <Action key={k} run={() => api.post(`/run/${k}`)} done={`${label}: started. Progress is in Activity.`}>
          {label}
        </Action>
      ))}
    </div>
  );
}

const niceMax = (n: number) => [4, 8, 12, 20, 40, 60, 80, 100, 200].find((x) => x >= n) ?? Math.ceil(n / 100) * 100;

function Weeks({ data }: { data: Data["weeks"] }) {
  const [table, setTable] = useState(false);
  const [active, setActive] = useState<number | null>(null);
  const max = niceMax(Math.max(...data.map((w) => w.count)));
  const shown = active === null ? undefined : data[active];
  const end = (w: string) => {
    const d = new Date(`${w}T12:00:00`);
    d.setDate(d.getDate() + 6);
    return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  };
  return (
    <Section
      title="Applications by week"
      actions={
        <button type="button" className="text-link" onClick={() => setTable(!table)}>
          {table ? "Show chart" : "Show table"}
        </button>
      }
    >
      {table ? (
        <table className="num w-full text-left">
          <thead className="text-sm text-dim">
            <tr>
              <th className="py-1.5 font-normal">Week of</th>
              <th className="py-1.5 text-right font-normal">Submitted</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line border-y border-line">
            {data.map((w) => (
              <tr key={w.week}>
                <td className="py-1.5">{day(w.week)}</td>
                <td className="py-1.5 text-right">{w.count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="rounded-lg border border-line bg-surface p-4 pt-5">
          <div className="num grid grid-cols-[auto_1fr] gap-x-3 text-xs text-dim">
            <div className="relative h-44 w-6 text-right">
              {[1, 0.5, 0].map((f) => (
                <span key={f} className="absolute right-0 translate-y-1/2" style={{ bottom: `${f * 100}%` }}>
                  {max * f}
                </span>
              ))}
            </div>
            <div className="relative h-44" onPointerLeave={() => setActive(null)}>
              {[1, 0.5, 0].map((f) => (
                <div key={f} className="absolute inset-x-0 border-t border-line" style={{ bottom: `${f * 100}%` }} />
              ))}
              <div className="absolute inset-0 flex">
                {data.map((w, i) => (
                  <button
                    key={w.week}
                    type="button"
                    aria-label={`Week of ${day(w.week)}: ${plural(w.count, "application")}`}
                    className="flex h-full flex-1 cursor-default items-end justify-center outline-offset-0"
                    onPointerEnter={() => setActive(i)}
                    onFocus={() => setActive(i)}
                    onBlur={() => setActive(null)}
                  >
                    <span
                      className={`w-[min(24px,70%)] rounded-t-[4px] ${active === i ? "bg-link" : "bg-accent"}`}
                      style={{ height: `${(w.count / max) * 100}%` }}
                    />
                  </button>
                ))}
              </div>
              {shown && (
                <div
                  className="pointer-events-none absolute z-10 -translate-x-1/2 rounded-md border border-edge bg-raised px-3 py-1.5 text-center whitespace-nowrap"
                  style={{
                    left: `clamp(4rem, ${((active! + 0.5) / data.length) * 100}%, calc(100% - 4rem))`,
                    bottom: `calc(${(shown.count / max) * 100}% + 8px)`,
                  }}
                >
                  <span className="block text-base font-semibold text-ink">{shown.count}</span>
                  {day(shown.week)} – {end(shown.week)}
                </div>
              )}
            </div>
            <span />
            <div className="mt-2 flex">
              {data.map((w, i) => (
                <span key={w.week} className="flex-1 text-center whitespace-nowrap">
                  {(data.length - 1 - i) % 3 === 0 && day(w.week)}
                </span>
              ))}
            </div>
          </div>
        </div>
      )}
    </Section>
  );
}

/** What is still missing before APPLY can work on its own. Gone once everything is in place. */
function Setup() {
  const profile = useApi<{ missing: string[] }>("/profile");
  const resumes = useApi<Resume[]>("/resumes");
  const settings = useApi<SettingsResponse>("/settings");
  const companies = useApi<unknown[]>("/companies");
  const gmail = useApi<{ email?: string }>("/gmail");
  if (!profile.data || !resumes.data || !settings.data || !companies.data || !gmail.data) return null;
  const steps: [boolean, string, string, string][] = [
    [!profile.data.missing.length, "Complete your profile", `Missing: ${profile.data.missing.join(", ").toLowerCase()}`, "/settings?tab=profile"],
    [!!resumes.data.length, "Upload a resume", "Needed before any application can be prepared", "/settings?tab=documents"],
    [!!companies.data.length, "Add target companies", "APPLY searches the careers pages on this list", "/companies"],
    [!!settings.data.anthropic_key, "Add an Anthropic API key", "Optional. Without it, jobs are scored by local rules only", "/settings?tab=ai"],
    [!!gmail.data.email, "Connect Gmail", "Optional. Read-only, for verification emails and replies", "/settings?tab=gmail"],
  ];
  const left = steps.filter((s) => !s[0]);
  if (!left.length) return null;
  return (
    <Section title="Finish setting up">
      <ul className="divide-y divide-line border-y border-line">
        {left.map(([, label, note, to]) => (
          <li key={to}>
            <Link to={to} className="flex flex-wrap items-baseline justify-between gap-x-6 py-2.5 hover:bg-surface">
              <span>{label}</span>
              <span className="text-sm text-dim">{note}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Section>
  );
}
