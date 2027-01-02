import { useState } from "react";
import { api, useApi } from "../../api";
import { ago, plural, words } from "../../format";
import { Action, Button, Confirm, Dialog, Field, Input, Load, Section, Textarea } from "../../ui";

type Memory = { id: number; question: string; answer: string; company: string; sensitivity: string; times_used: number; updated_at: string };
const NEW: Memory = { id: 0, question: "", answer: "", company: "", sensitivity: "", times_used: 0, updated_at: "" };

export function SavedAnswers() {
  const q = useApi<Memory[]>("/answers");
  const [edit, setEdit] = useState<Memory | null>(null);
  return (
    <div className="max-w-3xl">
      <Section
        title="Saved answers"
        note="Used when another application asks the same thing in similar words. Sensitive answers are only ever suggested, never filled in without you."
        actions={<Button onClick={() => setEdit(NEW)}>Add answer</Button>}
      >
        <Load q={q} empty="Nothing saved. Tick Remember when you answer a question in Review, or add an answer here.">
          {(rows) => (
            <ul className="divide-y divide-line border-y border-line">
              {rows.map((m) => (
                <li key={m.id} className="flex items-start justify-between gap-4 py-3">
                  <div className="min-w-0">
                    <p className="text-dim">{m.question}</p>
                    <p className="whitespace-pre-line">{m.answer}</p>
                    <p className="text-sm text-dim">
                      {[m.company && `Only for ${m.company}`, m.sensitivity && words(m.sensitivity), `used ${plural(m.times_used, "time")}`, `changed ${ago(m.updated_at)}`].filter(Boolean).join(", ")}
                    </p>
                  </div>
                  <Button kind="quiet" onClick={() => setEdit(m)}>
                    Edit
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Load>
      </Section>
      {edit && <Edit m={edit} onClose={() => setEdit(null)} reload={q.reload} />}
    </div>
  );
}

function Edit({ m, onClose, reload }: { m: Memory; onClose: () => void; reload: () => Promise<void> }) {
  const [v, setV] = useState({ question: m.question, answer: m.answer, company: m.company });
  const finish = async (p: Promise<unknown>) => {
    await p;
    await reload();
    onClose();
  };
  return (
    <Dialog title={m.id ? "Saved answer" : "Add answer"} onClose={onClose}>
      <div className="space-y-4">
        <Field label="Question">
          <Input disabled={!!m.id} value={v.question} onChange={(e) => setV({ ...v, question: e.target.value })} />
        </Field>
        <Field label="Answer">
          <Textarea value={v.answer} onChange={(e) => setV({ ...v, answer: e.target.value })} />
        </Field>
        <Field label="Only for this company" hint="Empty: any company.">
          <Input disabled={!!m.id} value={v.company} onChange={(e) => setV({ ...v, company: e.target.value })} />
        </Field>
        <div className="flex justify-between">
          {m.id ? <Confirm label="Delete" title="Delete this answer?" body="Applications already filled in are not changed." run={() => finish(api.del(`/answers/${m.id}`))} /> : <span />}
          <Action kind="primary" disabled={v.question.trim().length < 3 || !v.answer.trim()} run={() => finish(m.id ? api.put(`/answers/${m.id}`, v) : api.post("/answers", v))}>
            Save
          </Action>
        </div>
      </div>
    </Dialog>
  );
}
