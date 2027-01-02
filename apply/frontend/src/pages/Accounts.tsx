import { type FormEvent, useEffect, useState } from "react";
import { api, useApi } from "../api";
import { ago, atsName, date } from "../format";
import { Action, Button, Confirm, Dialog, External, Field, Input, Load, Page, useAction } from "../ui";

type Account = {
  id: number; employer: string; portal_url: string; ats: string; username: string; created_at: string; last_login_at: string | null;
  verification: string; status: string; last_error: string; session_state: string; session_saved_at: string | null; has_password: boolean;
};
const stateOf = (a: Account): [string, string] =>
  a.status === "active" && !a.last_login_at ? ["Not used yet", "text-dim"] : (STATE[a.status] ?? [a.status, "text-dim"]);
const STATE: Record<string, [string, string]> = {
  active: ["Working", "text-ink"],
  pending: ["Not finished", "text-warn"],
  login_failed: ["Sign-in failed", "text-bad"],
  locked: ["Locked by the employer", "text-bad"],
  disabled: ["No credentials", "text-dim"],
};
const VERIFIED: Record<string, string> = { verified: "Email verified", pending: "Email not verified", not_required: "No verification needed", unknown: "" };
const SESSION: Record<string, string> = { active: "Signed in", expired: "Session expired", none: "No saved session" };

export function Accounts() {
  const q = useApi<Account[]>("/accounts", 20000);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<number | null>(null);
  const a = q.data?.find((x) => x.id === open);
  return (
    <Page wide title="Accounts" actions={<Button kind="primary" onClick={() => setAdding(true)}>Add account</Button>}>
      <Load q={q} empty="Logins for employer career sites are kept here, encrypted. APPLY adds one when you let it create an account, or you can add a login you already have.">
        {(rows) => (
          <ul className="divide-y divide-line border-y border-line">
            {rows.map((x) => (
              <li key={x.id}>
                <button type="button" onClick={() => setOpen(x.id)} className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-4 py-3 text-left hover:bg-surface md:grid-cols-[minmax(0,2fr)_minmax(0,2fr)_10rem_9rem_7rem]">
                  <span className="min-w-0">
                    <span className="block truncate font-medium">{x.employer}</span>
                    <span className="block text-sm text-dim">{atsName(x.ats)}</span>
                  </span>
                  <span className="truncate text-dim max-md:hidden">{x.username}</span>
                  <span className={stateOf(x)[1]}>{stateOf(x)[0]}</span>
                  <span className="text-dim max-md:hidden">{SESSION[x.session_state]}</span>
                  <span className="text-right text-sm text-dim max-md:hidden">{x.last_login_at ? ago(x.last_login_at) : "Never used"}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Load>
      {a && <Details a={a} onClose={() => setOpen(null)} reload={q.reload} />}
      {adding && <Add onClose={() => setAdding(false)} onSaved={() => { setAdding(false); void q.reload(); }} />}
    </Page>
  );
}

function Details({ a, onClose, reload }: { a: Account; onClose: () => void; reload: () => Promise<void> }) {
  const [username, setUsername] = useState(a.username);
  const [password, setPassword] = useState("");
  return (
    <Dialog side title={a.employer} onClose={onClose}>
      <dl className="mb-8 grid grid-cols-[9rem_minmax(0,1fr)] gap-y-2">
        <dt className="text-dim">Site</dt>
        <dd className="truncate"><External href={a.portal_url}>{a.portal_url}</External></dd>
        <dt className="text-dim">State</dt>
        <dd className={stateOf(a)?.[1]}>{stateOf(a)?.[0]}{a.last_error && `. ${a.last_error}`}</dd>
        {VERIFIED[a.verification] && (<><dt className="text-dim">Verification</dt><dd>{VERIFIED[a.verification]}</dd></>)}
        <dt className="text-dim">Session</dt>
        <dd>{SESSION[a.session_state]}{a.session_saved_at && `, saved ${ago(a.session_saved_at)}`}</dd>
        <dt className="text-dim">Added</dt>
        <dd>{date(a.created_at)}</dd>
      </dl>

      {a.has_password && <Reveal id={a.id} />}

      <section className="mb-8 space-y-4">
        <h3 className="font-semibold">Change the saved login</h3>
        <p className="text-dim">This updates what APPLY uses. It does not change the password on the employer's site.</p>
        <Field label="Username">
          <Input autoComplete="off" value={username} onChange={(e) => setUsername(e.target.value)} />
        </Field>
        <Field label="New password">
          <Input type="password" autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </Field>
        <Action
          disabled={!password && username === a.username}
          done="Saved."
          run={async () => {
            await api.patch(`/accounts/${a.id}`, { username, ...(password ? { password } : {}) });
            setPassword("");
            await reload();
          }}
        >
          Save login
        </Action>
      </section>

      <section>
        <h3 className="mb-3 font-semibold">Remove</h3>
        <div className="flex flex-wrap gap-2">
          <Action disabled={a.session_state === "none"} run={async () => { await api.post(`/accounts/${a.id}/forget-session`); await reload(); }} done="Session deleted. APPLY signs in again next time.">
            Delete session
          </Action>
          <Confirm label="Delete credentials" title="Delete the saved password and session?" body={`APPLY cannot sign in to ${a.employer} until you add a password again.`} run={async () => { await api.del(`/accounts/${a.id}?credentials_only=true`); await reload(); }} />
          <Confirm label="Delete account" title={`Delete ${a.employer} from APPLY?`} body="The account on the employer's own site is not touched. If APPLY generated its password, reveal and save it first if you want to keep using it." run={async () => { await api.del(`/accounts/${a.id}`); onClose(); await reload(); }} />
        </div>
      </section>
    </Dialog>
  );
}

function Reveal({ id }: { id: number }) {
  const [mine, setMine] = useState("");
  const [shown, setShown] = useState("");
  const [busy, act] = useAction();
  useEffect(() => {
    if (!shown) return;
    const t = setTimeout(() => setShown(""), 30000);
    return () => clearTimeout(t);
  }, [shown]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => setShown((await api.post<{ password: string }>(`/accounts/${id}/reveal`, { dashboard_password: mine })).password)).then(() => setMine(""));
  };
  return (
    <section className="mb-8">
      <h3 className="mb-2 font-semibold">Saved password</h3>
      {shown ? (
        <div className="flex flex-wrap items-center gap-3">
          <code className="rounded-md border border-line bg-bg px-3 py-2 text-lg break-all select-all">{shown}</code>
          <Button onClick={() => setShown("")}>Hide</Button>
          <span className="text-sm text-dim">Hidden again after 30 seconds.</span>
        </div>
      ) : (
        <form onSubmit={submit} className="flex flex-wrap items-end gap-2">
          <Field label="Your dashboard password" className="w-64">
            <Input type="password" required autoComplete="current-password" value={mine} onChange={(e) => setMine(e.target.value)} />
          </Field>
          <Button type="submit" disabled={busy}>Reveal</Button>
        </form>
      )}
    </section>
  );
}

function Add({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [v, setV] = useState({ employer: "", portal_url: "", username: "", password: "" });
  const [busy, act] = useAction();
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV({ ...v, [k]: e.target.value });
  return (
    <Dialog title="Add account" onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); void act(() => api.post("/accounts", v), "Account saved.").then((ok) => ok && onSaved()); }}>
        <Field label="Employer"><Input required value={v.employer} onChange={set("employer")} /></Field>
        <Field label="Address of its career site" hint="Workday accounts belong to one employer, so use that employer's own address.">
          <Input required type="url" placeholder="https://company.wd5.myworkdayjobs.com/careers" value={v.portal_url} onChange={set("portal_url")} />
        </Field>
        <Field label="Username"><Input required autoComplete="off" value={v.username} onChange={set("username")} /></Field>
        <Field label="Password" hint="Stored encrypted. It is only ever typed into this employer's site.">
          <Input required type="password" autoComplete="new-password" value={v.password} onChange={set("password")} />
        </Field>
        <div className="flex justify-end"><Button type="submit" kind="primary" disabled={busy}>Save account</Button></div>
      </form>
    </Dialog>
  );
}
