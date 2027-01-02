import { type FormEvent, useState } from "react";
import { api, type SettingsResponse, useApi } from "../api";
import { ago, atsName, plural } from "../format";
import { Action, Button, Check, Confirm, Dialog, External, Field, Input, Load, Page, Select, Textarea, useAction } from "../ui";

type Company = {
  id: number; name: string; ats: string; board_url: string; industry: string; category: string; priority: number; enabled: boolean;
  notes: string; last_checked_at: string | null; last_error: string; jobs: number;
};
type Run = { at: string; found: number; new: number; duplicates: number; filtered: number; error: string };
const NEW = { id: 0, name: "", ats: "", board_url: "", industry: "", category: "", priority: 3, enabled: true, notes: "" };
const PRIORITY: [string, string][] = [["1", "1, highest"], ["2", "2"], ["3", "3, normal"], ["4", "4"], ["5", "5, lowest"]];

export function Companies() {
  const q = useApi<Company[]>("/companies", 15000);
  const [edit, setEdit] = useState<typeof NEW | Company | null>(null);
  return (
    <Page
      wide
      title="Companies"
      actions={
        <>
          <Action
            run={async () => {
              const { added } = await api.post<{ added: number }>("/companies/suggested");
              await q.reload();
              if (!added) throw new Error("All suggested employers are already on your list.");
            }}
            done="Added. Checking them for jobs now."
          >
            Add suggested employers
          </Action>
          <Action run={() => api.post("/run/discover")} done="Checking every enabled company.">
            Check all now
          </Action>
          <Button kind="primary" onClick={() => setEdit(NEW)}>
            Add company
          </Button>
        </>
      }
    >
      <Load q={q} empty="APPLY looks for jobs on the careers pages you list here. Start with the suggested employers (vaccine makers, insurers, pharmacy benefit managers and specialty pharma), or add a company with the address of its job board, for example boards.greenhouse.io/company or jobs.lever.co/company.">
        {(rows) => (
          <ul className="divide-y divide-line border-y border-line">
            {rows.map((c) => (
              <li key={c.id} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-4 gap-y-1 py-3 md:grid-cols-[minmax(0,2fr)_9rem_6rem_minmax(0,2fr)_auto]">
                <div className="min-w-0">
                  <span className={`font-medium ${c.enabled ? "" : "text-dim"}`}>{c.name}</span>
                  {!c.enabled && <span className="text-dim"> (paused)</span>}
                  <span className="block truncate text-sm text-dim">{[c.category || c.industry, c.priority < 3 ? "high priority" : ""].filter(Boolean).join(", ")}</span>
                </div>
                <span className="text-dim max-md:hidden">{atsName(c.ats)}</span>
                <span className="num text-dim max-md:hidden">{plural(c.jobs, "job")}</span>
                <span className={`min-w-0 truncate max-md:order-last max-md:col-span-2 ${c.last_error ? "text-bad" : "text-dim"}`} title={c.last_error}>
                  {c.last_error || (c.last_checked_at ? `Checked ${ago(c.last_checked_at)}` : "Not checked yet")}
                </span>
                <div className="flex gap-1">
                  <Action kind="quiet" run={() => api.post(`/companies/${c.id}/discover`)} done={`Checking ${c.name}.`}>
                    Check
                  </Action>
                  <Button kind="quiet" onClick={() => setEdit(c)}>
                    Edit
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Load>
      {edit && <Edit c={edit} onClose={() => setEdit(null)} onSaved={() => { setEdit(null); void q.reload(); }} />}
    </Page>
  );
}

function Edit({ c, onClose, onSaved }: { c: typeof NEW | Company; onClose: () => void; onSaved: () => void }) {
  const [v, setV] = useState({
    name: c.name, board_url: c.board_url, ats: c.ats, industry: c.industry, category: c.category, priority: c.priority, enabled: c.enabled, notes: c.notes,
  });
  const settings = useApi<SettingsResponse>("/settings");
  const runs = useApi<Run[]>(c.id ? `/companies/${c.id}/runs` : null);
  const [busy, act] = useAction();
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  const save = (e: FormEvent) => {
    e.preventDefault();
    void act(() => (c.id ? api.put(`/companies/${c.id}`, v) : api.post("/companies", v)), c.id ? "Saved." : `${v.name} added. Checking it now.`).then((ok) => ok && onSaved());
  };
  return (
    <Dialog title={c.id ? c.name : "Add company"} onClose={onClose}>
      <form onSubmit={save} className="space-y-4">
        <Field label="Company name">
          <Input required value={v.name} onChange={set("name")} />
        </Field>
        <Field label="Address of its job board" hint={c.id ? <External href={c.board_url}>Open job board</External> : "The page that lists its open jobs."}>
          <Input required placeholder="https://boards.greenhouse.io/company" value={v.board_url} onChange={set("board_url")} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Job board type" hint="Usually recognized from the address.">
            <Select value={v.ats} onChange={set("ats")} options={[["", "Recognize automatically"], ...["greenhouse", "lever", "ashby", "workday", "smartrecruiters", "eightfold", "icims", "taleo", "custom"].map((k): [string, string] => [k, atsName(k)])]} />
          </Field>
          <Field label="Priority">
            <Select value={String(v.priority)} onChange={(e) => setV({ ...v, priority: Number(e.target.value) })} options={PRIORITY} />
          </Field>
          <Field label="Category">
            <Select value={v.category} onChange={set("category")} options={[["", "From each job title"], ...(settings.data?.options.categories ?? [])]} />
          </Field>
          <Field label="Industry">
            <Input value={v.industry} onChange={set("industry")} />
          </Field>
        </div>
        <Field label="Notes">
          <Textarea rows={2} value={v.notes} onChange={set("notes")} />
        </Field>
        <Check label="Look for jobs here" checked={v.enabled} onChange={(enabled) => setV({ ...v, enabled })} />
        <div className="flex justify-between">
          {c.id ? (
            <Confirm label="Remove" title={`Remove ${c.name}?`} body="Jobs already found stay in your list." run={async () => { await api.del(`/companies/${c.id}`); onSaved(); }} />
          ) : (
            <span />
          )}
          <Button type="submit" kind="primary" disabled={busy}>
            {c.id ? "Save" : "Add company"}
          </Button>
        </div>
      </form>
      {!!runs.data?.length && (
        <>
          <h3 className="mt-6 mb-2 font-semibold">Recent checks</h3>
          <ul className="space-y-1 text-dim">
            {runs.data.map((r) => (
              <li key={r.at}>
                {ago(r.at)}: {r.error ? <span className="text-bad">{r.error}</span> : `${r.found} found, ${r.new} new, ${r.duplicates} already known, ${r.filtered} filtered out`}
              </li>
            ))}
          </ul>
        </>
      )}
    </Dialog>
  );
}
