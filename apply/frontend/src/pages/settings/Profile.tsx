import { type ReactNode, useEffect, useState } from "react";
import { api, useApi } from "../../api";
import { Button, Check, Field, Input, ListInput, Load, NumberInput, Section, Select, Textarea, useAction } from "../../ui";

type Education = { school: string; degree: string; field: string; gpa: string; start: string; end: string; honors: string };
type Employment = { employer: string; title: string; location: string; start: string; end: string; current: boolean; description: string };
type P = {
  first_name: string; middle_name: string; last_name: string; preferred_name: string; email: string; phone: string;
  address: { line1: string; line2: string; city: string; state: string; postal_code: string; country: string };
  linkedin_url: string; website_url: string; education: Education[]; employment: Employment[]; years_experience: number | null;
  authorized_us: boolean | null; requires_sponsorship: boolean | null; willing_to_relocate: boolean | null; preferred_locations: string[];
  compensation: { minimum: number | null; target: number | null; less_if_remote: boolean; currency: string; statement: string }; career_objectives: string;
  target_seniorities: string[]; target_industries: string[]; skills: string[]; licenses: string[]; verified_facts: string[];
  notice_period: string; how_heard: string;
};
const SCHOOL: Education = { school: "", degree: "", field: "", gpa: "", start: "", end: "", honors: "" };
const JOB: Employment = { employer: "", title: "", location: "", start: "", end: "", current: false, description: "" };

const readJson = async (file: File): Promise<unknown> => {
  try {
    return JSON.parse(await file.text());
  } catch {
    throw new Error("That is not a profile file.");
  }
};

const YesNo = ({ value, onChange }: { value: boolean | null; onChange: (v: boolean | null) => void }) => (
  <Select
    value={value === null ? "" : value ? "yes" : "no"}
    onChange={(e) => onChange(e.target.value === "" ? null : e.target.value === "yes")}
    options={[["", "Not answered"], ["yes", "Yes"], ["no", "No"]]}
  />
);
const Grid = ({ children }: { children: ReactNode }) => <div className="grid gap-4 sm:grid-cols-2">{children}</div>;

export function Profile() {
  const q = useApi<{ profile: P; missing: string[]; computed_years: number | null }>("/profile");
  const [p, setP] = useState<P | null>(null);
  const [round, setRound] = useState(0);
  const [busy, act] = useAction();
  useEffect(() => {
    if (q.data) setP((old) => old ?? q.data!.profile);
  }, [q.data]);
  const set = (patch: Partial<P>) => setP((s) => s && { ...s, ...patch });
  const text = (k: keyof P) => ({ value: p![k] as string, onChange: (e: { target: { value: string } }) => set({ [k]: e.target.value }) });
  const dirty = !!p && !!q.data && JSON.stringify(p) !== JSON.stringify(q.data.profile);

  return (
    <Load q={q}>
      {(d) =>
        p && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void act(async () => {
                await api.put("/profile", p);
                await q.reload();
              }, "Profile saved.");
            }}
          >
            <div key={round} className="max-w-3xl">
              <p className="mb-6 text-dim">
                APPLY answers applications from these facts and nothing else. Anything you leave out becomes a question for you.
                {!!d.missing.length && <span className="mt-1 block text-warn">Still missing: {d.missing.join(", ").toLowerCase()}.</span>}
              </p>
              <label className="mb-6 block text-dim">
                Have a profile file? Load it here, check it, then save.
                <input
                  type="file"
                  accept=".json,application/json"
                  className="mt-2 block text-sm"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (!file) return;
                    void act(async () => {
                      const { profile } = await api.post<{ profile: P }>("/profile/check", await readJson(file));
                      setP(profile);
                      setRound((n) => n + 1);
                    }, "Loaded. Check it, then save.");
                  }}
                />
              </label>
              <Section title="Contact">
                <Grid>
                  <Field label="First name"><Input {...text("first_name")} /></Field>
                  <Field label="Last name"><Input {...text("last_name")} /></Field>
                  <Field label="Middle name"><Input {...text("middle_name")} /></Field>
                  <Field label="Preferred name"><Input {...text("preferred_name")} /></Field>
                  <Field label="Email"><Input type="email" {...text("email")} /></Field>
                  <Field label="Phone"><Input type="tel" {...text("phone")} /></Field>
                  {(
                    [["line1", "Street address"], ["line2", "Apartment or suite"], ["city", "City"], ["state", "State"], ["postal_code", "ZIP code"], ["country", "Country"]] as const
                  ).map(([k, label]) => (
                    <Field key={k} label={label}>
                      <Input value={p.address[k]} onChange={(e) => set({ address: { ...p.address, [k]: e.target.value } })} />
                    </Field>
                  ))}
                  <Field label="LinkedIn address"><Input type="url" {...text("linkedin_url")} /></Field>
                  <Field label="Website"><Input type="url" {...text("website_url")} /></Field>
                </Grid>
              </Section>

              <Items<Employment>
                title="Employment"
                add="Add job"
                blank={JOB}
                items={p.employment}
                onChange={(employment) => set({ employment })}
                name={(j) => j.title && `${j.title}, ${j.employer}`}
              >
                {(j, up) => (
                  <>
                    <Grid>
                      <Field label="Employer"><Input required value={j.employer} onChange={(e) => up({ employer: e.target.value })} /></Field>
                      <Field label="Title"><Input required value={j.title} onChange={(e) => up({ title: e.target.value })} /></Field>
                      <Field label="Location"><Input value={j.location} onChange={(e) => up({ location: e.target.value })} /></Field>
                      <div className="grid grid-cols-2 gap-4">
                        <Field label="Start"><Input pattern="\d{4}-\d{2}" placeholder="YYYY-MM" value={j.start} onChange={(e) => up({ start: e.target.value })} /></Field>
                        <Field label="End"><Input pattern="\d{4}-\d{2}" placeholder="YYYY-MM" disabled={j.current} value={j.end} onChange={(e) => up({ end: e.target.value })} /></Field>
                      </div>
                    </Grid>
                    <Check label="I work here now" checked={j.current} onChange={(current) => up({ current, ...(current ? { end: "" } : {}) })} />
                    <Field label="What you did"><Textarea value={j.description} onChange={(e) => up({ description: e.target.value })} /></Field>
                  </>
                )}
              </Items>

              <Items<Education>
                title="Education"
                add="Add school"
                blank={SCHOOL}
                items={p.education}
                onChange={(education) => set({ education })}
                name={(x) => x.school}
              >
                {(x, up) => (
                  <Grid>
                    <Field label="School"><Input required value={x.school} onChange={(e) => up({ school: e.target.value })} /></Field>
                    <Field label="Degree"><Input placeholder="Bachelor of Science" value={x.degree} onChange={(e) => up({ degree: e.target.value })} /></Field>
                    <Field label="Field of study"><Input value={x.field} onChange={(e) => up({ field: e.target.value })} /></Field>
                    <Field label="GPA"><Input value={x.gpa} onChange={(e) => up({ gpa: e.target.value })} /></Field>
                    <Field label="Start"><Input pattern="\d{4}-\d{2}" placeholder="YYYY-MM" value={x.start} onChange={(e) => up({ start: e.target.value })} /></Field>
                    <Field label="End"><Input pattern="\d{4}-\d{2}" placeholder="YYYY-MM" value={x.end} onChange={(e) => up({ end: e.target.value })} /></Field>
                    <Field label="Honors" className="sm:col-span-2"><Input value={x.honors} onChange={(e) => up({ honors: e.target.value })} /></Field>
                  </Grid>
                )}
              </Items>

              <Section title="Eligibility">
                <Grid>
                  <Field label="Years of experience" hint={d.computed_years !== null ? `Your employment dates add up to ${d.computed_years}.` : undefined}>
                    <NumberInput min={0} max={70} step={0.5} value={p.years_experience} onChange={(years_experience) => set({ years_experience })} />
                  </Field>
                  <Field label="Authorized to work in the US"><YesNo value={p.authorized_us} onChange={(authorized_us) => set({ authorized_us })} /></Field>
                  <Field label="Needs visa sponsorship, now or later"><YesNo value={p.requires_sponsorship} onChange={(requires_sponsorship) => set({ requires_sponsorship })} /></Field>
                  <Field label="Willing to relocate"><YesNo value={p.willing_to_relocate} onChange={(willing_to_relocate) => set({ willing_to_relocate })} /></Field>
                  <Field label="Notice period"><Input placeholder="2 weeks" {...text("notice_period")} /></Field>
                  <Field label="How you heard about jobs"><Input {...text("how_heard")} /></Field>
                </Grid>
              </Section>

              <Section title="Goals">
                <div className="space-y-4">
                  <Field label="Career objectives" hint="Used to score jobs. Name the kinds of roles you want."><Textarea {...text("career_objectives")} /></Field>
                  <Grid>
                    <Field label="Preferred locations" hint="Separate with commas."><ListInput value={p.preferred_locations} onChange={(preferred_locations) => set({ preferred_locations })} /></Field>
                    <Field label="Target seniority" hint="Such as Pharmacist or liaison, Manager. Use the names in Job filters."><ListInput value={p.target_seniorities} onChange={(target_seniorities) => set({ target_seniorities })} /></Field>
                    <Field label="Target industries"><ListInput value={p.target_industries} onChange={(target_industries) => set({ target_industries })} /></Field>
                    <Field label="Minimum pay (USD)" hint="A year, full time. $80 an hour is 166,400. Lower-paid jobs score lower. Not shown to employers."><NumberInput min={0} step={1} value={p.compensation.minimum} onChange={(minimum) => set({ compensation: { ...p.compensation, minimum } })} /></Field>
                    <Check label="Less is fine for remote jobs" checked={p.compensation.less_if_remote} onChange={(less_if_remote) => set({ compensation: { ...p.compensation, less_if_remote } })} />
                    <Field label="Target pay (USD)"><NumberInput min={0} step={1} value={p.compensation.target} onChange={(target) => set({ compensation: { ...p.compensation, target } })} /></Field>
                    <Field label="Answer to pay questions" hint="Sent when a form asks for free text. Empty: your target pay."><Input value={p.compensation.statement} onChange={(e) => set({ compensation: { ...p.compensation, statement: e.target.value } })} /></Field>
                  </Grid>
                </div>
              </Section>

              <Section title="Skills and facts">
                <div className="space-y-4">
                  <Field label="Skills" hint="Separate with commas."><ListInput value={p.skills} onChange={(skills) => set({ skills })} /></Field>
                  <Field label="Licenses and certifications" hint="Such as Pharmacist, California. Used for scoring; license numbers stay in your own answers."><ListInput value={p.licenses} onChange={(licenses) => set({ licenses })} /></Field>
                  <Field label="Verified facts" hint="One per line: programs, results and projects you can vouch for. AI drafts may use these and your resume, and nothing else. Leave out anything confidential.">
                    <ListInput lines rows={6} value={p.verified_facts} onChange={(verified_facts) => set({ verified_facts })} />
                  </Field>
                </div>
              </Section>
            </div>
            {dirty && (
              <div className="sticky bottom-0 flex items-center gap-2 border-t border-line bg-bg py-3">
                <Button type="submit" kind="primary" disabled={busy}>Save profile</Button>
                <Button kind="quiet" onClick={() => { setP(d.profile); setRound((n) => n + 1); }}>Discard</Button>
              </div>
            )}
          </form>
        )
      }
    </Load>
  );
}

function Items<T>({ title, add, blank, items, onChange, name, children }: { title: string; add: string; blank: T; items: T[]; onChange: (v: T[]) => void; name: (t: T) => string; children: (t: T, up: (p: Partial<T>) => void) => ReactNode }) {
  return (
    <Section title={title} note="Most recent first." actions={<Button onClick={() => onChange([...items, blank])}>{add}</Button>}>
      <div className="space-y-6">
        {items.map((t, i) => (
          <fieldset key={i} className="space-y-4 border-t border-line pt-4">
            <div className="flex items-center justify-between">
              <span className="text-dim">{name(t) || `${title} ${i + 1}`}</span>
              <span className="flex">
                {i > 0 && (
                  <Button kind="quiet" onClick={() => { const c = [...items]; [c[i - 1], c[i]] = [c[i]!, c[i - 1]!]; onChange(c); }}>
                    Move up
                  </Button>
                )}
                <Button kind="quiet" onClick={() => onChange(items.filter((_, k) => k !== i))}>Remove</Button>
              </span>
            </div>
            {children(t, (p) => onChange(items.map((x, k) => (k === i ? { ...x, ...p } : x))))}
          </fieldset>
        ))}
      </div>
    </Section>
  );
}
