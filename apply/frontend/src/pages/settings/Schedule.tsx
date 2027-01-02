import { useState } from "react";
import { api, useApi } from "../../api";
import { ago } from "../../format";
import { Action, Button, Check, Confirm, Dialog, Field, Input, Load, Section, Select } from "../../ui";
import { RunNow } from "../Overview";

type Item = { id: number; name: string; kind: string; time: string; days: string; enabled: boolean; last_enqueued_at: string | null };
const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const NEW: Item = { id: 0, name: "", kind: "discover", time: "09:00", days: DAYS.join(","), enabled: true, last_enqueued_at: null };

const clock = (t: string) => new Date(`2000-01-01T${t}:00`).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
const cap = (d: string) => d[0]!.toUpperCase() + d.slice(1);
function days(d: string) {
  if (d === DAYS.join(",")) return "Every day";
  if (d === DAYS.slice(0, 5).join(",")) return "Weekdays";
  return d.split(",").map(cap).join(", ");
}

export function Schedule() {
  const q = useApi<{ timezone: string; kinds: Record<string, string>; items: Item[] }>("/schedules");
  const [edit, setEdit] = useState<Item | null>(null);
  return (
    <div className="max-w-3xl">
      <Load q={q}>
        {(d) => (
          <Section title="Schedule" note={`Times are in ${d.timezone.replaceAll("_", " ")}.`} actions={<Button onClick={() => setEdit(NEW)}>Add</Button>}>
            <ul className="divide-y divide-line border-y border-line">
              {d.items.map((s) => (
                <li key={s.id} className={`grid grid-cols-[5rem_minmax(0,1fr)_auto] items-center gap-x-4 py-2 ${s.enabled ? "" : "text-dim"}`}>
                  <span className="num">{clock(s.time)}</span>
                  <span className="min-w-0">
                    {s.name}
                    {!s.enabled && " (off)"}
                    <span className="block text-sm text-dim">
                      {days(s.days)}
                      {s.last_enqueued_at && `, last run ${ago(s.last_enqueued_at)}`}
                    </span>
                  </span>
                  <Button kind="quiet" onClick={() => setEdit(s)}>
                    Edit
                  </Button>
                </li>
              ))}
            </ul>
          </Section>
        )}
      </Load>
      <Section title="Run now">
        <RunNow />
      </Section>
      {edit && q.data && <Edit s={edit} kinds={q.data.kinds} onClose={() => setEdit(null)} reload={q.reload} />}
    </div>
  );
}

function Edit({ s, kinds, onClose, reload }: { s: Item; kinds: Record<string, string>; onClose: () => void; reload: () => Promise<void> }) {
  const [v, setV] = useState({ name: s.name, kind: s.kind, time: s.time, days: s.days, enabled: s.enabled });
  const chosen = v.days.split(",").filter(Boolean);
  const finish = async (p: Promise<unknown>) => {
    await p;
    await reload();
    onClose();
  };
  const body = { ...v, name: v.name.trim() || kinds[v.kind] };
  return (
    <Dialog title={s.id ? s.name : "Add to schedule"} onClose={onClose}>
      <div className="space-y-4">
        <Field label="What to do">
          <Select value={v.kind} onChange={(e) => setV({ ...v, kind: e.target.value })} options={Object.entries(kinds)} />
        </Field>
        <Field label="Name">
          <Input placeholder={kinds[v.kind]} value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />
        </Field>
        <Field label="Time">
          <Input type="time" required value={v.time} onChange={(e) => setV({ ...v, time: e.target.value })} />
        </Field>
        <fieldset>
          <legend>Days</legend>
          <div className="flex flex-wrap gap-x-5">
            {DAYS.map((d) => (
              <Check key={d} label={cap(d)} checked={chosen.includes(d)} onChange={(on) => setV({ ...v, days: DAYS.filter((x) => (x === d ? on : chosen.includes(x))).join(",") })} />
            ))}
          </div>
        </fieldset>
        <Check label="On" checked={v.enabled} onChange={(enabled) => setV({ ...v, enabled })} />
        <div className="flex justify-between">
          {s.id ? <Confirm label="Delete" title={`Delete ${s.name}?`} body="You can still run this by hand." run={() => finish(api.del(`/schedules/${s.id}`))} /> : <span />}
          <Action kind="primary" disabled={!chosen.length || !v.time} run={() => finish(s.id ? api.put(`/schedules/${s.id}`, body) : api.post("/schedules", body))}>
            Save
          </Action>
        </div>
      </div>
    </Dialog>
  );
}
