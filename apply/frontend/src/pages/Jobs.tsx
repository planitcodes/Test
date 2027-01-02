import { type FormEvent, useDeferredValue, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, type JobFull, type JobRow, type SettingsResponse, useApi } from "../api";
import { ago, atsName, DECISION, pay, plural, words } from "../format";
import { Action, Button, Dialog, Empty, External, Field, Input, Load, Page, Select, Status, Textarea, useAction } from "../ui";

const SIZE = 50;
const NONE = {
  q: "", category: "", seniority: "", decision: "", min_score: "", company: "", location: "", industry: "", min_comp: "", max_years: "",
  posted_days: "", exclude: "", view: "open", sort: "score",
};
type Filters = typeof NONE;
const EXTRA: (keyof Filters)[] = ["company", "location", "industry", "min_comp", "max_years", "posted_days", "exclude", "min_score", "seniority"];

export function Jobs() {
  const [f, setF] = useState<Filters>(NONE);
  const [page, setPage] = useState(0);
  const [more, setMore] = useState(false);
  const [adding, setAdding] = useState(false);
  const [params, setParams] = useSearchParams();
  const settings = useApi<SettingsResponse>("/settings");
  const search = useDeferredValue(f);
  const query = new URLSearchParams(Object.entries(search).filter(([, v]) => v !== ""));
  query.set("limit", String(SIZE));
  query.set("offset", String(page * SIZE));
  const jobs = useApi<{ total: number; items: JobRow[] }>(`/jobs?${query}`, 30000);
  const data = jobs.data ?? jobs.stale;
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => {
    setF({ ...f, [k]: e.target.value });
    setPage(0);
  };
  const open = Number(params.get("id")) || null;
  const extra = EXTRA.filter((k) => f[k]).length;
  const filtered = Object.keys(NONE).some((k) => k !== "sort" && f[k as keyof Filters] !== NONE[k as keyof Filters]);

  return (
    <Page
      wide
      title="Jobs"
      actions={
        <>
          <Action run={() => api.post("/jobs/rescore")} done="Scoring all open jobs again.">
            Score again
          </Action>
          <Button onClick={() => setAdding(true)}>Add a job</Button>
          <Action kind="primary" run={() => api.post("/run/discover")} done="Looking for new postings.">
            Discover jobs
          </Action>
        </>
      }
    >
      <div className="mb-3 grid grid-cols-2 gap-2 md:grid-cols-[2fr_1.3fr_1fr_1fr_1fr_auto]">
        <Input type="search" aria-label="Search" placeholder="Search title, company or description" className="max-md:col-span-2" value={f.q} onChange={set("q")} />
        <Select aria-label="Category" value={f.category} onChange={set("category")} options={[["", "All categories"], ...(settings.data?.options.categories ?? [])]} />
        <Select aria-label="Decision" value={f.decision} onChange={set("decision")} options={[["", "Any decision"], ...(Object.entries(DECISION) as [string, string][])]} />
        <Select aria-label="Show" value={f.view} onChange={set("view")} options={[["open", "Open jobs"], ["skipped", "Skipped"], ["all", "All, with closed"]]} />
        <Select aria-label="Sort" value={f.sort} onChange={set("sort")} options={[["score", "Best match first"], ["posted", "Newest first"], ["company", "By company"]]} />
        <Button aria-expanded={more} onClick={() => setMore(!more)}>
          More filters{extra ? ` (${extra})` : ""}
        </Button>
      </div>
      {more && (
        <div className="mb-3 grid grid-cols-2 gap-3 rounded-lg border border-line bg-surface p-4 sm:grid-cols-3 lg:grid-cols-5">
          <Field label="Seniority">
            <Select value={f.seniority} onChange={set("seniority")} options={[["", "Any"], ...(settings.data?.options.seniorities ?? [])]} />
          </Field>
          <Field label="Minimum score">
            <Input type="number" min={0} max={100} value={f.min_score} onChange={set("min_score")} />
          </Field>
          <Field label="Company">
            <Input value={f.company} onChange={set("company")} />
          </Field>
          <Field label="Location">
            <Input value={f.location} onChange={set("location")} />
          </Field>
          <Field label="Industry">
            <Input value={f.industry} onChange={set("industry")} />
          </Field>
          <Field label="Pay of at least">
            <Input type="number" min={0} step={5000} placeholder="150000" value={f.min_comp} onChange={set("min_comp")} />
          </Field>
          <Field label="Asks for at most (years)">
            <Input type="number" min={0} value={f.max_years} onChange={set("max_years")} />
          </Field>
          <Field label="Posted within (days)">
            <Input type="number" min={1} value={f.posted_days} onChange={set("posted_days")} />
          </Field>
          <Field label="Exclude words" className="col-span-2">
            <Input placeholder="intern, audit" value={f.exclude} onChange={set("exclude")} />
          </Field>
        </div>
      )}
      {!data ? (
        <Load q={jobs}>{() => null}</Load>
      ) : !data.items.length ? (
        <Empty>
          {filtered ? (
            <>
              <p>No jobs match these filters.</p>
              <Button onClick={() => setF(NONE)}>Clear filters</Button>
            </>
          ) : (
            <p>
              No jobs yet. Add <Link to="/companies" className="text-link">target companies</Link>, then choose Discover jobs.
            </p>
          )}
        </Empty>
      ) : (
        <>
          <p className="mb-2 flex items-center justify-between text-sm text-dim">
            {plural(data.total, "job")}
            {filtered && (
              <button type="button" className="text-link" onClick={() => setF(NONE)}>
                Clear filters
              </button>
            )}
          </p>
          <ul className="divide-y divide-line border-y border-line">
            {data.items.map((j) => (
              <li key={j.id}>
                <button
                  type="button"
                  onClick={() => setParams({ id: String(j.id) })}
                  className="grid w-full grid-cols-[2.5rem_minmax(0,1fr)_auto] items-baseline gap-x-4 py-3 text-left hover:bg-surface md:grid-cols-[2.5rem_minmax(0,2.4fr)_minmax(0,1.5fr)_6.5rem_9rem_5rem]"
                >
                  <Score value={j.score} decision={j.decision} />
                  <span className="min-w-0">
                    <span className={`block truncate font-medium ${j.closed ? "text-dim line-through" : ""}`}>{j.title}</span>
                    <span className="block truncate text-sm text-dim">
                      {j.company}
                      {j.category && `, ${j.category.toLowerCase()}`}
                    </span>
                  </span>
                  <span className="hidden truncate text-dim md:block">{j.location || (j.remote ? "Remote" : "")}</span>
                  <span className="num hidden text-dim md:block">{pay(j.comp_min, j.comp_max, j.comp_currency)}</span>
                  <span className="hidden md:block">{j.skipped ? <span className="text-dim">Skipped</span> : <Status value={j.status} />}</span>
                  <span className="text-right text-sm text-dim">{ago(j.posted_at ?? j.discovered_at)}</span>
                </button>
              </li>
            ))}
          </ul>
          {data.total > SIZE && (
            <div className="mt-4 flex items-center justify-between">
              <Button disabled={!page} onClick={() => setPage(page - 1)}>
                Previous
              </Button>
              <span className="num text-dim">
                {page * SIZE + 1}–{Math.min((page + 1) * SIZE, data.total)} of {data.total}
              </span>
              <Button disabled={(page + 1) * SIZE >= data.total} onClick={() => setPage(page + 1)}>
                Next
              </Button>
            </div>
          )}
        </>
      )}
      {open && <JobPanel id={open} onClose={() => setParams({})} onChange={jobs.reload} />}
      {adding && (
        <AddJob
          onClose={() => setAdding(false)}
          onAdded={(id) => {
            setAdding(false);
            void jobs.reload();
            setParams({ id: String(id) });
          }}
        />
      )}
    </Page>
  );
}

export function Score({ value, decision }: { value: number | null; decision?: string }) {
  const title = value === null ? "Not scored yet" : `Score ${value} of 100${decision ? `, ${DECISION[decision]?.toLowerCase()}` : ""}`;
  return (
    <span title={title} className={`num text-lg font-semibold ${value === null || decision === "skip" ? "text-dim" : decision === "eligible" ? "text-good" : ""}`}>
      <span aria-hidden>{value ?? "–"}</span>
      <span className="sr-only">{title}</span>
    </span>
  );
}

const PREPARING = ["discovered", "shortlisted", "failed"];

function JobPanel({ id, onClose, onChange }: { id: number; onClose: () => void; onChange: () => void }) {
  const q = useApi<JobFull>(`/jobs/${id}`);
  const go = useNavigate();
  const j = q.data;
  return (
    <Dialog side title={j ? `${j.title}, ${j.company}` : "Job"} onClose={onClose}>
      <Load q={q}>
        {(j) => (
          <>
            <p className="mb-4 text-dim">
              {[j.location, j.remote ? "Remote" : "", pay(j.comp_min, j.comp_max, j.comp_currency), j.seniority, j.min_years !== null ? `${j.min_years}+ years` : "", j.category, j.industry]
                .filter(Boolean)
                .join(" · ")}
              <br />
              {j.posted_at ? `Posted ${ago(j.posted_at)}` : `Found ${ago(j.discovered_at)}`} on {atsName(j.source)}. <External href={j.url}>Open the posting</External>
            </p>
            <div className="mb-6 flex flex-wrap items-center gap-2">
              {j.closed ? (
                <p className="text-warn">This posting has closed.</p>
              ) : PREPARING.includes(j.status) ? (
                <Action
                  kind="primary"
                  run={async () => {
                    await api.post(`/jobs/${id}/apply`, { interactive: true });
                    onChange();
                    void go("/browser");
                  }}
                >
                  Prepare application
                </Action>
              ) : (
                <Button onClick={() => void go(`/review?id=${j.application_id}`)}>Open application</Button>
              )}
              {PREPARING.includes(j.status) && (
                <Action
                  run={async () => {
                    await api.post(`/jobs/${id}/skip?skipped=${!j.skipped}`);
                    onChange();
                    await q.reload();
                  }}
                >
                  {j.skipped ? "Stop skipping" : "Skip this job"}
                </Action>
              )}
              <Status value={j.status} />
            </div>
            <section className="mb-8">
              <h3 className="mb-2 flex items-baseline gap-3 font-semibold">
                Match <Score value={j.score} decision={j.decision} />
                <span className="font-normal text-dim">{DECISION[j.decision]}</span>
              </h3>
              {j.score_detail ? (
                <>
                  {j.score_detail.summary && <p className="mb-3">{j.score_detail.summary}</p>}
                  {j.score_detail.concerns.map((c) => (
                    <p key={c} className="mb-2 text-warn">
                      {c}
                    </p>
                  ))}
                  <dl className="divide-y divide-line border-y border-line">
                    {Object.entries(j.score_detail.dimensions).map(([k, d]) => (
                      <div key={k} className="grid grid-cols-[7rem_2rem_1fr] gap-3 py-2">
                        <dt>{words(k)}</dt>
                        <dd className="num text-right">{d.score}</dd>
                        <dd className="text-dim">{d.reason}</dd>
                      </div>
                    ))}
                  </dl>
                  <p className="mt-2 text-sm text-dim">{j.score_engine === "local" ? "Scored by local rules." : `Scored by ${j.score_engine}.`}</p>
                </>
              ) : (
                <p className="text-dim">Not scored yet.</p>
              )}
            </section>
            <h3 className="mb-2 font-semibold">Description</h3>
            <p className="whitespace-pre-line">{j.description || "The posting has no description."}</p>
          </>
        )}
      </Load>
    </Dialog>
  );
}

function AddJob({ onClose, onAdded }: { onClose: () => void; onAdded: (id: number) => void }) {
  const [v, setV] = useState({ url: "", company: "", title: "", location: "", description: "" });
  const [busy, act] = useAction();
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  const save = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => onAdded((await api.post<JobRow>("/jobs", v)).id));
  };
  return (
    <Dialog title="Add a job" onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        <Field label="Address of the posting">
          <Input required type="url" placeholder="https://" value={v.url} onChange={set("url")} />
        </Field>
        <p className="text-dim">APPLY reads the rest from the page when it can. Fill these in if it cannot.</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Company">
            <Input value={v.company} onChange={set("company")} />
          </Field>
          <Field label="Title">
            <Input value={v.title} onChange={set("title")} />
          </Field>
        </div>
        <Field label="Location">
          <Input value={v.location} onChange={set("location")} />
        </Field>
        <Field label="Description">
          <Textarea value={v.description} onChange={set("description")} />
        </Field>
        <div className="flex justify-end">
          <Button type="submit" kind="primary" disabled={busy}>
            Add job
          </Button>
        </div>
      </form>
    </Dialog>
  );
}
