import { useRef, useState } from "react";
import { api, type Resume, type SettingsResponse, useApi } from "../../api";
import { date, plural } from "../../format";
import { Action, Button, CheckGroup, Confirm, Dialog, Field, Input, Load, Section, Textarea, useAction } from "../../ui";

type Template = { id: number; name: string; categories: string[]; body: string };

export function Documents() {
  const resumes = useApi<Resume[]>("/resumes");
  const templates = useApi<Template[]>("/templates");
  const options = useApi<SettingsResponse>("/settings").data?.options.categories ?? [];
  const file = useRef<HTMLInputElement>(null);
  const [busy, act] = useAction();
  const [edit, setEdit] = useState<Resume | null>(null);
  const [letter, setLetter] = useState<Template | null>(null);

  return (
    <div className="max-w-3xl">
      <Section
        title="Resumes"
        note="APPLY picks the resume whose categories fit the job, or the default. PDF or Word, sent exactly as you upload it."
        actions={
          <>
            <input
              ref={file}
              type="file"
              hidden
              aria-label="Resume file"
              accept=".pdf,.docx"
              onChange={(e) => {
                const f = e.target.files?.[0];
                e.target.value = "";
                if (!f) return;
                const body = new FormData();
                body.append("file", f);
                void act(async () => {
                  const r = await api.post<Resume>("/resumes", body);
                  await resumes.reload();
                  setEdit(r);
                });
              }}
            />
            <Button disabled={busy} onClick={() => file.current?.click()}>
              {busy ? "Uploading…" : "Upload resume"}
            </Button>
          </>
        }
      >
        <Load q={resumes} empty="No resume yet. Upload at least one.">
          {(rows) => (
            <ul className="divide-y divide-line border-y border-line">
              {rows.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <span className="font-medium">{r.name}</span>
                    {r.is_default && <span className="text-dim"> (default)</span>}
                    <span className="block text-sm text-dim">
                      {r.filename}, {plural(r.words, "word")}, added {date(r.created_at)}
                    </span>
                    <span className="block text-sm text-dim">{r.categories.join(", ")}</span>
                  </div>
                  <div className="flex gap-1">
                    <a href={`/api/resumes/${r.id}/file`} className="inline-flex min-h-9 items-center rounded-md px-3 font-medium text-dim hover:bg-raised hover:text-ink">
                      Download
                    </a>
                    <Button kind="quiet" onClick={() => setEdit(r)}>
                      Edit
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </Load>
      </Section>

      <Section
        title="Cover letter templates"
        note="Without a template, applications go out with no cover letter."
        actions={<Button onClick={() => setLetter({ id: 0, name: "", categories: [], body: "" })}>Add template</Button>}
      >
        <Load q={templates} empty="No templates yet.">
          {(rows) => (
            <ul className="divide-y divide-line border-y border-line">
              {rows.map((t) => (
                <li key={t.id} className="flex items-center justify-between gap-3 py-3">
                  <div className="min-w-0">
                    <span className="font-medium">{t.name}</span>
                    <span className="block truncate text-sm text-dim">{t.categories.join(", ") || "Any category"}</span>
                  </div>
                  <Button kind="quiet" onClick={() => setLetter(t)}>
                    Edit
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </Load>
      </Section>
      {edit && <EditResume r={edit} options={options} onClose={() => setEdit(null)} reload={resumes.reload} />}
      {letter && <EditTemplate t={letter} options={options} onClose={() => setLetter(null)} reload={templates.reload} />}
    </div>
  );
}

function EditResume({ r, options, onClose, reload }: { r: Resume; options: string[]; onClose: () => void; reload: () => Promise<void> }) {
  const [name, setName] = useState(r.name);
  const [categories, setCategories] = useState(r.categories);
  const finish = async (p: Promise<unknown>) => {
    await p;
    await reload();
    onClose();
  };
  return (
    <Dialog title="Resume" onClose={onClose}>
      <div className="space-y-5">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <CheckGroup legend="Use for" options={options} value={categories} onChange={setCategories} />
        <div className="flex flex-wrap justify-between gap-2">
          <Confirm label="Delete" title={`Delete ${r.name}?`} body="Applications already sent keep their record." run={() => finish(api.del(`/resumes/${r.id}`))} />
          <span className="flex gap-2">
            {!r.is_default && (
              <Action run={() => finish(api.patch(`/resumes/${r.id}`, { name, categories, is_default: true }))} done="This is now the default resume.">
                Save as default
              </Action>
            )}
            <Action kind="primary" disabled={!name.trim()} run={() => finish(api.patch(`/resumes/${r.id}`, { name, categories }))}>
              Save
            </Action>
          </span>
        </div>
      </div>
    </Dialog>
  );
}

function EditTemplate({ t, options, onClose, reload }: { t: Template; options: string[]; onClose: () => void; reload: () => Promise<void> }) {
  const [v, setV] = useState({ name: t.name, categories: t.categories, body: t.body });
  const finish = async (p: Promise<unknown>) => {
    await p;
    await reload();
    onClose();
  };
  return (
    <Dialog title={t.id ? "Cover letter template" : "New cover letter template"} onClose={onClose}>
      <div className="space-y-5">
        <Field label="Name">
          <Input value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} />
        </Field>
        <CheckGroup legend="Use for" options={options} value={v.categories} onChange={(categories) => setV({ ...v, categories })} />
        <Field label="Letter" hint={PLACEHOLDERS}>
          <Textarea rows={12} value={v.body} onChange={(e) => setV({ ...v, body: e.target.value })} />
        </Field>
        <div className="flex justify-between">
          {t.id ? <Confirm label="Delete" title={`Delete ${t.name}?`} body="Letters already written are kept." run={() => finish(api.del(`/templates/${t.id}`))} /> : <span />}
          <Action kind="primary" disabled={!v.name.trim() || !v.body.trim()} run={() => finish(t.id ? api.put(`/templates/${t.id}`, v) : api.post("/templates", v))}>
            Save template
          </Action>
        </div>
      </div>
    </Dialog>
  );
}

const PLACEHOLDERS =
  "These are filled in for each job: {company}, {title}, {location}, {category}, {full_name}, {first_name}, {last_name}, {current_title}, {current_employer}.";
