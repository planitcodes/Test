import { type ReactNode, useEffect, useState } from "react";
import { Link } from "react-router";
import { api, type Settings, type SettingsResponse, useApi } from "../../api";
import { Action, Button, Check, CheckGroup, Confirm, Field, Input, ListInput, Load, Notice, NumberInput, Section, Select, useAction } from "../../ui";

type FormProps = { v: Settings; set: <K extends keyof Settings>(k: K, patch: Partial<Settings[K]> | Settings[K]) => void; info: SettingsResponse; reload: () => Promise<void> };

/** A page of settings with one Save button, shown only when something changed. */
function Form({ children }: { children: (p: FormProps) => ReactNode }) {
  const q = useApi<SettingsResponse>("/settings");
  const [v, setV] = useState<Settings | null>(null);
  const [round, setRound] = useState(0);
  const [busy, act] = useAction();
  useEffect(() => {
    if (q.data) setV((old) => old ?? q.data!.settings);
  }, [q.data]);
  const dirty = !!v && !!q.data && JSON.stringify(v) !== JSON.stringify(q.data.settings);
  return (
    <Load q={q}>
      {(info) =>
        v && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act(async () => {
                await api.put("/settings", v);
                await q.reload();
              }, "Saved.");
            }}
          >
            <div key={round} className="max-w-3xl">
              {children({
                v,
                info,
                reload: q.reload,
                set: (k, patch) => setV((s) => s && { ...s, [k]: typeof patch === "object" ? { ...(s[k] as object), ...patch } : patch }),
              })}
            </div>
            {dirty && (
              <div className="sticky bottom-0 flex items-center gap-2 border-t border-line bg-bg py-3">
                <Button type="submit" kind="primary" disabled={busy}>
                  Save changes
                </Button>
                <Button
                  kind="quiet"
                  onClick={() => {
                    setV(info.settings);
                    setRound((n) => n + 1);
                  }}
                >
                  Discard
                </Button>
              </div>
            )}
          </form>
        )
      }
    </Load>
  );
}

const Grid = ({ children }: { children: ReactNode }) => <div className="grid gap-4 sm:grid-cols-2">{children}</div>;
const num = (f: (n: number) => void) => (n: number | null) => n !== null && f(n);

const MODES: [Settings["mode"], string, string][] = [
  ["discovery", "Discovery only", "Finds and scores jobs. Never opens an application."],
  ["assisted", "Assisted", "Fills in applications and stops before sending. You review and approve each one."],
  ["automatic", "Automatic", "Also sends applications by itself, but only in the categories you allow and only when nothing needs your judgment."],
];

export function General() {
  return (
    <Form>
      {({ v, set, info }) => (
        <>
          {!info.live_submission && (
            <div className="mb-8">
              <Notice tone="plain">
                Submitting to real employers is off on this server. APPLY prepares applications but will not press Submit. To turn it on, set <code>APPLY_LIVE_SUBMISSION=true</code> in <code>.env</code> and recreate the containers.
              </Notice>
            </div>
          )}
          <Section title="Mode">
            <div className="divide-y divide-line border-y border-line" role="radiogroup" aria-label="Mode">
              {MODES.map(([k, label, note]) => (
                <label key={k} className="flex gap-3 py-3">
                  <input type="radio" name="mode" className="mt-0.5 size-4 shrink-0" checked={v.mode === k} onChange={() => set("mode", k)} />
                  <span>
                    <span className="font-medium">{label}</span>
                    <span className="block text-dim">{note}</span>
                  </span>
                </label>
              ))}
            </div>
            {v.mode === "automatic" && !v.approval.auto_submit_categories.length && (
              <p className="mt-3 text-warn">
                No category is allowed yet, so nothing is sent automatically. Choose them in <Link to="/settings?tab=approval" className="underline">Approval</Link>.
              </p>
            )}
          </Section>
          <Section title="Match scores" note="Each job gets a score from 0 to 100.">
            <Grid>
              <Field label="Eligible from" hint="Shortlisted and prepared by the schedule.">
                <NumberInput min={0} max={100} required value={v.thresholds.eligible} onChange={num((eligible) => set("thresholds", { eligible }))} />
              </Field>
              <Field label="Worth a look from" hint="Listed for you to decide. Lower scores are not pursued.">
                <NumberInput min={0} max={100} required value={v.thresholds.review} onChange={num((review) => set("thresholds", { review }))} />
              </Field>
            </Grid>
          </Section>
          <Section title="Limits">
            <Grid>
              <Field label="Applications prepared per day">
                <NumberInput min={0} max={200} required value={v.limits.daily_applications} onChange={num((n) => set("limits", { daily_applications: n }))} />
              </Field>
              <Field label="Applications submitted per day">
                <NumberInput min={0} max={200} required value={v.limits.daily_submissions} onChange={num((n) => set("limits", { daily_submissions: n }))} />
              </Field>
              <Field label="Seconds between applications">
                <NumberInput min={0} max={3600} required value={v.limits.seconds_between_applications} onChange={num((n) => set("limits", { seconds_between_applications: n }))} />
              </Field>
              <Field label="Seconds between requests to one site">
                <NumberInput min={0} max={60} step={0.5} required value={v.limits.seconds_between_requests} onChange={num((n) => set("limits", { seconds_between_requests: n }))} />
              </Field>
              <Field label="Applications at the same time" hint="Each needs about 1 GB of memory. Takes effect when the browser container restarts.">
                <NumberInput min={1} max={4} required value={v.limits.browser_concurrency} onChange={num((n) => set("limits", { browser_concurrency: n }))} />
              </Field>
              <Field label="Minutes to wait for you in the live browser" hint="After that, the application moves to Review.">
                <NumberInput min={0} max={240} required value={v.browser.manual_hold_minutes} onChange={num((n) => set("browser", { manual_hold_minutes: n }))} />
              </Field>
            </Grid>
          </Section>
        </>
      )}
    </Form>
  );
}

export function Filters() {
  return (
    <Form>
      {({ v, set, info }) => (
        <>
          <Section title="Which jobs to keep" note="New postings that do not match are not added. Leave a field empty for no restriction.">
            <div className="space-y-5">
              <CheckGroup legend="Categories" options={info.options.categories} value={v.filters.categories} onChange={(categories) => set("filters", { categories })} />
              <CheckGroup legend="Seniority" options={info.options.seniorities} value={v.filters.seniorities} onChange={(seniorities) => set("filters", { seniorities })} />
              <Field label="Locations" hint="Separate with commas.">
                <ListInput placeholder="New York, San Francisco" value={v.filters.locations} onChange={(locations) => set("filters", { locations })} />
              </Field>
              <Check label="Only jobs in the United States" checked={v.filters.us_only} onChange={(us_only) => set("filters", { us_only })} />
              <Check label="Also keep remote jobs" checked={v.filters.include_remote} onChange={(include_remote) => set("filters", { include_remote })} />
              <Grid>
                <Field label="Industries">
                  <ListInput value={v.filters.industries} onChange={(industries) => set("filters", { industries })} />
                </Field>
                <Field label="Pay of at least" hint="Postings that state no pay are kept.">
                  <NumberInput min={0} step={5000} value={v.filters.min_compensation} onChange={(min_compensation) => set("filters", { min_compensation })} />
                </Field>
                <Field label="Asks for at most (years)">
                  <NumberInput min={0} step={0.5} value={v.filters.max_required_years} onChange={(max_required_years) => set("filters", { max_required_years })} />
                </Field>
                <Field label="Posted within (days)">
                  <NumberInput min={1} value={v.filters.posted_within_days} onChange={(posted_within_days) => set("filters", { posted_within_days })} />
                </Field>
                <Field label="Titles to leave out" hint="Other professions. Kept if the title also says pharmacist.">
                  <ListInput value={v.filters.excluded_titles} onChange={(excluded_titles) => set("filters", { excluded_titles })} />
                </Field>
                <Field label="Must mention one of">
                  <ListInput value={v.filters.keywords} onChange={(keywords) => set("filters", { keywords })} />
                </Field>
                <Field label="Must not mention">
                  <ListInput value={v.filters.excluded_keywords} onChange={(excluded_keywords) => set("filters", { excluded_keywords })} />
                </Field>
              </Grid>
            </div>
          </Section>
        </>
      )}
    </Form>
  );
}

export function Approval() {
  return (
    <Form>
      {({ v, set, info }) => (
        <>
          <Section title="Automatic submission" note={v.mode === "automatic" ? "APPLY may send applications in these categories by itself." : "Used only in Automatic mode, which is off."}>
            <CheckGroup legend="Allowed categories" options={info.options.categories} value={v.approval.auto_submit_categories} onChange={(auto_submit_categories) => set("approval", { auto_submit_categories })} />
            <p className="mt-4 mb-1">APPLY always stops for you when it meets:</p>
            <ul className="list-disc pl-5 text-dim">
              <li>a CAPTCHA, multi-factor sign-in or blocked access</li>
              <li>legal declarations, attestations and signatures</li>
              <li>background, disciplinary and conflict of interest questions</li>
              <li>required demographic and health questions, such as vaccination status</li>
              <li>non-compete and other employment restrictions</li>
              <li>answers drafted by AI, or that your profile does not cover</li>
            </ul>
          </Section>
          <Section title="Employer accounts">
            <div className="space-y-4">
              <Check
                label="Create accounts when a site requires one"
                hint="Uses a different generated password for each site, stored encrypted. When off, APPLY asks you for each employer."
                checked={v.approval.allow_account_creation}
                onChange={(allow_account_creation) => set("approval", { allow_account_creation })}
              />
              <Field label="Email address for new accounts" hint="Empty: the address in your profile.">
                <Input type="email" value={v.approval.account_username} onChange={(e) => set("approval", { account_username: e.target.value })} />
              </Field>
            </div>
          </Section>
        </>
      )}
    </Form>
  );
}

function Secret({ name, label, hint, saved, onSaved }: { name: string; label: string; hint: ReactNode; saved: string; onSaved: () => Promise<void> }) {
  const [value, setValue] = useState("");
  return (
    <div className="mb-4">
      <Field label={label} hint={hint}>
        <Input type="password" autoComplete="off" placeholder={saved} value={value} onChange={(e) => setValue(e.target.value)} />
      </Field>
      <div className="mt-2 flex gap-2">
        <Action disabled={!value} done="Saved." run={async () => { await api.put(`/secrets/${name}`, { value }); setValue(""); await onSaved(); }}>
          Save
        </Action>
        {saved.startsWith("Saved") && (
          <Confirm label="Delete" title={`Delete the saved ${label.toLowerCase()}?`} body="You can add it again at any time." run={async () => { await api.put(`/secrets/${name}`, { value: "" }); await onSaved(); }} />
        )}
      </div>
    </div>
  );
}

export function Ai() {
  return (
    <Form>
      {({ v, set, info, reload }) => (
        <>
          <Section title="Anthropic API" note="Used to score jobs, interpret unfamiliar forms and draft answers. Usage is billed by Anthropic to your key.">
            <Secret
              name="anthropic"
              label="API key"
              saved={info.anthropic_key === "saved" ? "Saved, encrypted" : info.anthropic_key === "environment" ? "Set on the server" : ""}
              hint="Create one in the Claude Console and set a monthly spending limit there."
              onSaved={reload}
            />
            <Action disabled={!info.anthropic_key} run={() => api.post("/settings/test-ai")} done="The API key and model work.">
              Test
            </Action>
          </Section>
          <Section title="Use">
            <div className="space-y-4">
              <Check label="Use AI" hint="When off, jobs are scored by local rules and unclear questions come to you." checked={v.ai.enabled} onChange={(enabled) => set("ai", { enabled })} />
              <Grid>
                <Field label="Model">
                  <Input required value={v.ai.model} onChange={(e) => set("ai", { model: e.target.value })} />
                </Field>
                <Field label="Effort" hint="Higher is more careful, slower and costs more.">
                  <Select value={v.ai.effort} onChange={(e) => set("ai", { effort: e.target.value as "low" })} options={[["low", "Low"], ["medium", "Medium"], ["high", "High"]]} />
                </Field>
              </Grid>
              <Check label="Score jobs" checked={v.ai.screen_jobs} onChange={(screen_jobs) => set("ai", { screen_jobs })} />
              <Field label="Only send jobs that score at least this by local rules" hint="Keeps clearly unsuitable jobs from costing anything.">
                <NumberInput min={0} max={100} required value={v.ai.screen_min_local_score} onChange={num((screen_min_local_score) => set("ai", { screen_min_local_score }))} />
              </Field>
              <Check label="Interpret unfamiliar form fields" hint="Sends the field's label, never your data." checked={v.ai.interpret_forms} onChange={(interpret_forms) => set("ai", { interpret_forms })} />
              <Check label="Draft answers to written questions" hint="From your resume and verified facts only. You always review drafts." checked={v.ai.draft_answers} onChange={(draft_answers) => set("ai", { draft_answers })} />
              <Check label="Tailor cover letters" hint="Starts from your template. You always review letters." checked={v.ai.cover_letters} onChange={(cover_letters) => set("ai", { cover_letters })} />
            </div>
          </Section>
        </>
      )}
    </Form>
  );
}

export function NotificationSettings() {
  return (
    <Form>
      {({ v, set, info, reload }) => (
        <Section title="Notifications" note="APPLY always lists notifications in the dashboard. It can also send them to one other service.">
          <div className="space-y-4">
            <Field label="Send to">
              <Select
                value={v.notifications.webhook_kind}
                onChange={(e) => set("notifications", { webhook_kind: e.target.value })}
                options={[["none", "Dashboard only"], ["synology_chat", "Synology Chat"], ["ntfy", "ntfy"], ["json", "Other webhook (JSON)"]]}
              />
            </Field>
            {v.notifications.webhook_kind !== "none" && (
              <>
                <Secret name="webhook" label="Webhook address" saved={info.webhook_set ? "Saved, encrypted" : ""} hint="Messages include the company and job title, so use a service you trust." onSaved={reload} />
                <Action disabled={!info.webhook_set || info.settings.notifications.webhook_kind === "none"} run={() => api.post("/settings/test-notification")} done="Test message sent.">
                  Send a test
                </Action>
              </>
            )}
            <div>
              <Check label="When something needs me" checked={v.notifications.notify_action} onChange={(notify_action) => set("notifications", { notify_action })} />
              <Check label="When something fails" checked={v.notifications.notify_error} onChange={(notify_error) => set("notifications", { notify_error })} />
              <Check label="Submissions, replies and the daily summary" checked={v.notifications.notify_info} onChange={(notify_info) => set("notifications", { notify_info })} />
            </div>
          </div>
        </Section>
      )}
    </Form>
  );
}

export function Security() {
  const [p, setP] = useState({ current: "", new: "", again: "" });
  const backups = useApi<{ name: string; bytes: number }[]>("/backups");
  const [busy, act] = useAction();
  return (
    <>
      <Section title="Dashboard password">
        <form
          className="max-w-sm space-y-4"
          onSubmit={(e) => {
            e.preventDefault();
            void act(async () => {
              if (p.new !== p.again) throw new Error("The two new passwords are not the same.");
              await api.post("/password", { current: p.current, new: p.new });
              setP({ current: "", new: "", again: "" });
            }, "Password changed. Other devices are signed out.");
          }}
        >
          <Field label="Current password">
            <Input required type="password" autoComplete="current-password" value={p.current} onChange={(e) => setP({ ...p, current: e.target.value })} />
          </Field>
          <Field label="New password" hint="At least 12 characters.">
            <Input required minLength={12} type="password" autoComplete="new-password" value={p.new} onChange={(e) => setP({ ...p, new: e.target.value })} />
          </Field>
          <Field label="Repeat new password">
            <Input required type="password" autoComplete="new-password" value={p.again} onChange={(e) => setP({ ...p, again: e.target.value })} />
          </Field>
          <Button type="submit" disabled={busy}>
            Change password
          </Button>
        </form>
      </Section>
      <Form>
        {({ v, set }) => (
          <Section title="Backups and retention" note="The nightly backup copies the database. It does not include the encryption key, which you must back up separately.">
            <Grid>
              <Field label="Backups to keep">
                <NumberInput min={1} max={365} required value={v.security.backup_retention} onChange={num((backup_retention) => set("security", { backup_retention }))} />
              </Field>
              <Field label="Days to keep screenshots">
                <NumberInput min={1} required value={v.browser.screenshot_retention_days} onChange={num((n) => set("browser", { screenshot_retention_days: n }))} />
              </Field>
            </Grid>
            <ul className="mt-5 space-y-1 text-dim">
              {backups.data?.map((b) => (
                <li key={b.name} className="num">
                  {b.name}, {(b.bytes / 1e6).toFixed(1)} MB
                </li>
              ))}
              {backups.data && !backups.data.length && <li>No backups yet.</li>}
            </ul>
            <Action className="mt-3" run={() => api.post("/run/backup").then(() => new Promise((r) => setTimeout(r, 3000))).then(backups.reload)} done="Backup requested.">
              Back up now
            </Action>
          </Section>
        )}
      </Form>
    </>
  );
}
