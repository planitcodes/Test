import { useState } from "react";
import { useSearchParams } from "react-router";
import { type AppRow, useApi } from "../api";
import { ago, atsName, date, STATUS } from "../format";
import { Dialog, Input, Load, Page, Select, Status } from "../ui";
import { Application } from "./Application";

export function Tracker() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "active";
  const id = Number(params.get("id")) || null;
  const [search, setSearch] = useState("");
  const q = useApi<AppRow[]>(`/applications${STATUS[status] ? `?status=${status}` : ""}`, 30000);
  const counts = useApi<Record<string, number>>("/applications/counts", 30000);
  const go = (p: Record<string, string>) => setParams({ ...(status !== "active" ? { status } : {}), ...p });
  const find = search.toLowerCase();
  const inPlay = (s: string) => status !== "active" || !["discovered", "shortlisted"].includes(s);

  return (
    <Page wide title="Applications">
      <div className="mb-3 grid gap-2 sm:grid-cols-[1fr_18rem]">
        <Input type="search" aria-label="Search" placeholder="Search company or title" value={search} onChange={(e) => setSearch(e.target.value)} />
        <Select
          aria-label="Status"
          value={status}
          onChange={(e) => setParams(e.target.value === "active" ? {} : { status: e.target.value })}
          options={[
            ["active", "All started applications"],
            ...Object.entries(STATUS).map(([k, s]): [string, string] => [k, `${s.label} (${counts.data?.[k] ?? 0})`]),
          ]}
        />
      </div>
      <Load q={q}>
        {(all) => {
          const rows = all.filter((a) => inPlay(a.status) && `${a.company} ${a.title}`.toLowerCase().includes(find));
          if (!rows.length) return <p className="border-t border-line py-8 text-dim">{search || status !== "active" ? "No applications match." : "No applications yet. Open a job and choose Prepare application."}</p>;
          return (
            <ul className="divide-y divide-line border-y border-line">
              {rows.map((a) => (
                <li key={a.id}>
                  <button
                    type="button"
                    onClick={() => go({ id: String(a.id) })}
                    className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 py-3 text-left hover:bg-surface md:grid-cols-[minmax(0,2fr)_minmax(0,2fr)_10rem_7rem_6rem]"
                  >
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{a.title}</span>
                      <span className="block truncate text-sm text-dim">{a.company}</span>
                    </span>
                    <span className="hidden truncate text-dim md:block">{a.status_reason}</span>
                    <Status value={a.status} />
                    <span className="hidden text-dim md:block">{atsName(a.ats)}</span>
                    <span className="hidden text-right text-sm text-dim md:block" title={a.submitted_at ? "Submitted" : "Updated"}>
                      {a.submitted_at ? date(a.submitted_at) : ago(a.updated_at)}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          );
        }}
      </Load>
      {id && (
        <Dialog side title="Application" onClose={() => go({})}>
          <Application id={id} onChange={q.reload} />
        </Dialog>
      )}
    </Page>
  );
}
