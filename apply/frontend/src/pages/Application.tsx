import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { type Answer, api, type AppFull, type Resume, useApi } from "../api";
import { ago, atsName, dateTime, plural, STATUS, words } from "../format";
import { Action, Button, Check, Confirm, Dialog, External, Field, Input, Load, Notice, Select, Status, Textarea } from "../ui";

const SOURCE: Record<string, string> = {
  profile: "From your profile", memory: "From a saved answer", ai: "Drafted by AI", resume: "Document", user: "Entered by you", none: "",
};
const DECIDED = ["submitted", "interview", "offer", "rejected"];

/** One application: what needs answering, what will be sent, and what has happened. */
export function Application({ id, onChange }: { id: number; onChange: () => void }) {
  const q = useApi<AppFull>(`/applications/${id}`, 10000);
  const changed = async () => {
    await q.reload();
    onChange();
  };
  return <Load q={q}>{(a) => <Body key={id} a={a} changed={changed} />}</Load>;
}

type Edit = { value: string; remember: boolean };

function Body({ a, changed }: { a: AppFull; changed: () => Promise<void> }) {
  const [edits, setEdits] = useState<Record<number, Edit>>({});
  const go = useNavigate();
  const sent = a.submit_state !== "none";
  const running = a.status === "in_progress";
  const locked = sent || running;
  const open = a.answers.filter((x) => x.status === "needs_review");
  const rest = a.answers.filter((x) => x.status !== "needs_review");
  const payload = () => Object.entries(edits).map(([id, e]) => ({ id: Number(id), ...e }));
  const save = async (action: "save" | "continue" | "approve") => {
    await api.post(`/applications/${a.id}/answers`, { answers: payload(), action, interactive: true });
    setEdits({});
    await changed();
    if (action !== "save") void go("/browser");
  };
  const setEdit = (x: Answer, patch: Partial<Edit>) =>
    setEdits((s) => ({ ...s, [x.id]: { value: x.value, remember: false, ...s[x.id], ...patch } }));
  // An answer that was proposed counts once the user has accepted or changed it.
  const unanswered = open.filter((x) => !edits[x.id]?.value && (x.required || !edits[x.id])).length;
  const letterOpen = !!a.cover_letter && !a.cover_letter_approved;
  const shot = [...a.events].reverse().find((e) => e.screenshot);

  return (
    <div className="space-y-8">
      <div>
        <div className="flex flex-wrap items-baseline justify-between gap-x-4">
          <h2 className="text-lg font-semibold">{a.title}</h2>
          <Status value={a.status} />
        </div>
        <p className="text-dim">
          {[a.company, a.location, a.ats && atsName(a.ats)].filter(Boolean).join(" · ")} · <External href={a.url}>Posting</External>
        </p>
        {a.status_reason && <p className="mt-2">{a.status_reason}</p>}
        {a.confirmation && <p className="mt-1 text-dim">Confirmation number {a.confirmation}</p>}
      </div>

      {a.submit_state === "submitting" && !running && (
        <Notice>
          <p className="mb-3">
            Submit was pressed {a.submit_started_at && ago(a.submit_started_at)}, but no confirmation was found. APPLY will not press it again. Check the employer's site or your email, then record what happened.
          </p>
          <div className="flex flex-wrap gap-2 text-ink">
            <Action run={async () => { await api.post(`/applications/${a.id}/outcome`, { submitted: true }); await changed(); }}>It was submitted</Action>
            <Confirm
              kind="plain"
              label="It was not submitted"
              title="Allow another attempt?"
              body="Only continue if you have checked. If the employer did receive it, trying again sends a second application."
              run={async () => { await api.post(`/applications/${a.id}/outcome`, { submitted: false }); await changed(); }}
            />
          </div>
        </Notice>
      )}

      {a.status === "account_required" && (
        <Notice>
          <p className="mb-3">
            APPLY can create an account at {a.company} with your profile email and a generated password, which it stores encrypted. Or add a login you already have.
          </p>
          <div className="flex flex-wrap gap-2 text-ink">
            <Action
              run={async () => {
                await api.post(`/jobs/${a.job_id}/apply`, { interactive: true, authorize_account: true });
                await changed();
                void go("/browser");
              }}
            >
              {a.account ? "Try again with this account" : "Create the account"}
            </Action>
            <Button onClick={() => void go("/accounts")}>Go to accounts</Button>
          </div>
        </Notice>
      )}

      {!!a.validation_errors.length && (
        <Notice tone="bad">
          The employer's form reported:
          <ul className="list-disc pl-5">
            {a.validation_errors.map((e) => (
              <li key={e}>{e}</li>
            ))}
          </ul>
        </Notice>
      )}

      {!!open.length && (
        <section>
          <h3 className="mb-3 font-semibold">{plural(open.length, "answer")} to confirm</h3>
          <div className="space-y-5">
            {open.map((x) => (
              <Question key={x.id} x={x} edit={edits[x.id]} onEdit={(p) => setEdit(x, p)} locked={locked} />
            ))}
          </div>
        </section>
      )}

      {(a.resume_id || a.cover_letter) && <Documents a={a} locked={locked} changed={changed} />}

      {!!rest.length && (
        <section>
          <h3 className="mb-1 font-semibold">{sent ? "Answers sent" : "Answers filled in"}</h3>
          <dl className="divide-y divide-line border-y border-line">
            {rest.map((x) =>
              edits[x.id] ? (
                <div key={x.id} className="py-3">
                  <Question x={x} edit={edits[x.id]} onEdit={(p) => setEdit(x, p)} locked={locked} />
                </div>
              ) : (
                <div key={x.id} className="grid items-baseline gap-x-4 py-2 sm:grid-cols-[minmax(0,2fr)_minmax(0,3fr)_2rem]">
                  <dt className="text-dim">{x.question}</dt>
                  <dd className="min-w-0 break-words whitespace-pre-line">
                    {x.value || <span className="text-dim">{x.reason || "Left blank"}</span>}
                    {x.value && <span className="block text-sm text-dim">{SOURCE[x.source]}</span>}
                  </dd>
                  {!locked && x.type !== "file" && (
                    <button type="button" className="justify-self-start text-link" aria-label={`Edit: ${x.question}`} onClick={() => setEdit(x, {})}>
                      Edit
                    </button>
                  )}
                </div>
              ),
            )}
          </dl>
        </section>
      )}

      {!locked && (
        <div className="sticky bottom-0 -mx-1 flex flex-wrap items-center gap-2 border-t border-line bg-bg px-1 py-3 in-[dialog]:bg-surface">
          {a.status === "ready_for_review" && (
            <Action kind="primary" disabled={unanswered > 0 || letterOpen} run={() => save("approve")}>
              Approve and submit
            </Action>
          )}
          {["ready_for_review", "manual_intervention_required", "verification_pending", "failed", "shortlisted", "discovered"].includes(a.status) && (
            <Action kind={a.status === "ready_for_review" ? "plain" : "primary"} run={() => save("continue")}>
              {a.answers.length ? "Save and continue filling in" : "Prepare application"}
            </Action>
          )}
          {!!Object.keys(edits).length && (
            <Action kind="quiet" run={() => save("save")} done="Saved.">
              Save answers
            </Action>
          )}
          {a.status === "ready_for_review" && (unanswered > 0 || letterOpen) && (
            <p className="text-sm text-dim">
              {unanswered > 0 ? `Confirm ${plural(unanswered, "answer")} to approve.` : "Approve or clear the cover letter first."}
            </p>
          )}
        </div>
      )}
      {running && (
        <p>
          The browser is working on this now. <Link to="/browser" className="text-link">Watch it</Link>
        </p>
      )}

      {shot && <Shots a={a} />}
      <Record a={a} changed={changed} />
    </div>
  );
}

function Question({ x, edit, onEdit, locked }: { x: Answer; edit?: Edit; onEdit: (p: Partial<Edit>) => void; locked: boolean }) {
  const value = edit?.value ?? x.value;
  const set = (v: string) => onEdit({ value: v });
  const label = (
    <>
      {x.question}
      {!x.required && <span className="text-dim"> (optional)</span>}
    </>
  );
  const why = [x.reason, x.value && x.source !== "none" && SOURCE[x.source]].filter(Boolean).join(". ");
  if (x.type === "file")
    return (
      <div>
        {label}
        <p className="text-sm text-dim">{x.reason}. {x.value ? "" : "Attach it in the live browser."}</p>
      </div>
    );
  return (
    <div>
      {x.type === "checkbox" ? (
        <Check label={label} hint={why} checked={value === "Yes"} disabled={locked} onChange={(on) => set(on ? "Yes" : "No")} />
      ) : x.type === "checkboxes" ? (
        <fieldset disabled={locked}>
          <legend>{label}</legend>
          {x.options.map((o) => {
            const on = value.split("; ").includes(o);
            return (
              <Check
                key={o}
                label={o}
                checked={on}
                onChange={() => set(x.options.filter((y) => (y === o ? !on : value.split("; ").includes(y))).join("; "))}
              />
            );
          })}
          <p className="text-sm text-dim">{why}</p>
        </fieldset>
      ) : (
        <Field label={label} hint={why}>
          {x.options.length ? (
            <Select disabled={locked} value={value} onChange={(e) => set(e.target.value)} options={[["", "Choose…"], ...x.options]} />
          ) : x.type === "textarea" ? (
            <Textarea rows={6} disabled={locked} value={value} onChange={(e) => set(e.target.value)} />
          ) : (
            <Input disabled={locked} value={value} onChange={(e) => set(e.target.value)} />
          )}
        </Field>
      )}
      {!locked && (
        <div className="mt-1 flex flex-wrap items-center gap-x-5">
          {x.status === "needs_review" && !!x.value && !edit && (
            <button type="button" className="py-1 text-link" onClick={() => onEdit({})}>
              Use this answer
            </button>
          )}
          {x.status === "needs_review" && edit && !!value && <span className="py-1 text-good">Confirmed</span>}
          {edit && !!value && x.type !== "checkbox" && (
            <Check label="Remember for other applications" checked={edit.remember} onChange={(remember) => onEdit({ remember })} />
          )}
        </div>
      )}
    </div>
  );
}

function Documents({ a, locked, changed }: { a: AppFull; locked: boolean; changed: () => Promise<void> }) {
  const resumes = useApi<Resume[]>("/resumes");
  const [letter, setLetter] = useState<string | null>(null);
  const patch = (body: object) => async () => {
    await api.patch(`/applications/${a.id}`, body);
    setLetter(null);
    await changed();
  };
  const dirty = letter !== null && letter !== a.cover_letter;
  return (
    <section className="space-y-4">
      <h3 className="font-semibold">Documents</h3>
      <Field label="Resume" hint={a.resume_reason}>
        <Select
          disabled={locked}
          value={String(a.resume_id ?? "")}
          onChange={(e) => void patch({ resume_id: Number(e.target.value) })()}
          options={resumes.data?.map((r): [string, string] => [String(r.id), r.name]) ?? [[String(a.resume_id ?? ""), a.resume_name]]}
        />
      </Field>
      {a.cover_letter && (
        <div>
          <Field label="Cover letter">
            <Textarea rows={12} disabled={locked} value={letter ?? a.cover_letter} onChange={(e) => setLetter(e.target.value)} />
          </Field>
          {a.cover_letter_flags.map((f) => (
            <p key={f} className="mt-1 text-warn">
              {f}
            </p>
          ))}
          {!locked && (
            <div className="mt-2 flex flex-wrap items-center gap-2">
              {dirty ? (
                <Action run={patch({ cover_letter: letter, approve_cover_letter: !!letter })}>{letter ? "Save and approve letter" : "Send no letter"}</Action>
              ) : a.cover_letter_approved ? (
                <span className="text-dim">Approved</span>
              ) : (
                <Action run={patch({ approve_cover_letter: true })}>Approve letter</Action>
              )}
              {!dirty && (
                <Action kind="quiet" run={patch({ cover_letter: "" })}>
                  Send no letter
                </Action>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Shots({ a }: { a: AppFull }) {
  const shots = a.events.filter((e) => e.screenshot).reverse();
  const [open, setOpen] = useState<(typeof shots)[number] | null>(null);
  return (
    <section>
      <h3 className="mb-2 font-semibold">Screenshots</h3>
      <ul className="flex gap-3 overflow-x-auto pb-2">
        {shots.map((s) => (
          <li key={s.id} className="w-52 shrink-0">
            <button type="button" className="block w-full text-left" onClick={() => setOpen(s)}>
              <img src={`/api/screenshots/${s.screenshot}`} alt="" loading="lazy" className="h-32 w-full rounded-md border border-line bg-white object-cover object-top" />
              <span className="mt-1 block text-sm">{s.message}</span>
              <span className="block text-sm text-dim">{dateTime(s.at)}</span>
            </button>
          </li>
        ))}
      </ul>
      {open && (
        <Dialog side title={open.message} onClose={() => setOpen(null)}>
          <img src={`/api/screenshots/${open.screenshot}`} alt={open.message} className="w-full bg-white" />
        </Dialog>
      )}
    </section>
  );
}

function Record({ a, changed }: { a: AppFull; changed: () => Promise<void> }) {
  const [notes, setNotes] = useState(a.notes);
  useEffect(() => setNotes(a.notes), [a.notes]);
  const to = DECIDED.includes(a.status)
    ? DECIDED.concat("withdrawn").filter((s) => s !== a.status && s !== "submitted")
    : a.status === "withdrawn"
      ? a.submit_state === "none" ? ["discovered"] : []
      : a.status === "in_progress" ? [] : ["submitted", "withdrawn"];
  return (
    <>
      <section className="grid gap-4 sm:grid-cols-2">
        {!!to.length && (
          <Field label="Change status" hint={DECIDED.includes(a.status) ? undefined : "Choose Submitted if you applied yourself."}>
            <Select
              value=""
              onChange={(e) => e.target.value && void api.patch(`/applications/${a.id}`, { status: e.target.value }).then(changed)}
              options={[["", STATUS[a.status]?.label ?? a.status], ...to.map((s): [string, string] => [s, STATUS[s]!.label])]}
            />
          </Field>
        )}
        <div>
          <Field label="Notes">
            <Textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} />
          </Field>
          {notes !== a.notes && (
            <Action className="mt-2" run={async () => { await api.patch(`/applications/${a.id}`, { notes }); await changed(); }} done="Saved.">
              Save note
            </Action>
          )}
        </div>
      </section>
      <section>
        <h3 className="mb-2 font-semibold">History</h3>
        {a.events.length ? (
          <ol className="space-y-1.5">
            {[...a.events].reverse().map((e) => (
              <li key={e.id} className="grid grid-cols-[8.5rem_1fr] gap-3">
                <time className="num text-dim">{dateTime(e.at)}</time>
                <span className="min-w-0 break-words">{e.kind === "status" ? statusLine(e.message) : words(e.message)}</span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="text-dim">Nothing has happened yet.</p>
        )}
      </section>
    </>
  );
}

function statusLine(m: string) {
  const [s, ...why] = m.split(": ");
  const label = STATUS[s?.trim() ?? ""]?.label;
  return label ? [label, why.join(": ")].filter((x) => x.trim()).join(". ") : m;
}
