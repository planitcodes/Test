import { useState } from "react";
import { api, useApi } from "../../api";
import { ago } from "../../format";
import { Action, Confirm, Field, Input, Load, Section } from "../../ui";

type State = { has_client: boolean; scope: string; email?: string; last_sync?: string; error?: string };

export function Gmail() {
  const q = useApi<State>("/gmail", 15000);
  const [client, setClient] = useState({ client_id: "", client_secret: "" });
  const [link, setLink] = useState("");
  const [pasted, setPasted] = useState("");
  const redirect = ["localhost", "127.0.0.1"].includes(location.hostname) ? `${location.origin}/gmail/callback` : "http://127.0.0.1:8085/gmail/callback";

  return (
    <div className="max-w-3xl">
      <Section title="Gmail" note="Read-only. APPLY looks for verification emails, confirmations, interview invitations and rejections from employers. It cannot send, change or delete mail.">
        <Load q={q}>
          {(g) =>
            g.email ? (
              <div className="space-y-3">
                <p>
                  Connected to {g.email}.{g.last_sync && <span className="text-dim"> Last checked {ago(g.last_sync)}.</span>}
                </p>
                {g.error && <p className="text-bad">{g.error}</p>}
                <div className="flex gap-2">
                  <Action run={() => api.post("/run/gmail_sync")} done="Checking Gmail.">
                    Check now
                  </Action>
                  <Confirm label="Disconnect" title="Disconnect Gmail?" body="APPLY deletes its access and tells Google to revoke it. Verification emails will need you." run={async () => { await api.del("/gmail"); await q.reload(); }} />
                </div>
              </div>
            ) : (
              <ol className="space-y-8">
                <li>
                  <h3 className="mb-2 font-semibold">1. Add your Google OAuth client</h3>
                  {g.error && <p className="mb-2 text-bad">{g.error}</p>}
                  <p className="mb-3 text-dim">Create one of type Desktop app in the Google Cloud console. The steps are in docs/gmail.md.{g.has_client && " One is saved. Fill this in only to replace it."}</p>
                  <div className="space-y-3">
                    <Field label="Client ID">
                      <Input placeholder="….apps.googleusercontent.com" value={client.client_id} onChange={(e) => setClient({ ...client, client_id: e.target.value.trim() })} />
                    </Field>
                    <Field label="Client secret">
                      <Input type="password" autoComplete="off" value={client.client_secret} onChange={(e) => setClient({ ...client, client_secret: e.target.value.trim() })} />
                    </Field>
                    <Action disabled={!client.client_id || !client.client_secret} done="Saved." run={async () => { await api.put("/gmail/client", client); setClient({ client_id: "", client_secret: "" }); await q.reload(); }}>
                      Save client
                    </Action>
                  </div>
                </li>
                <li>
                  <h3 className="mb-2 font-semibold">2. Approve access at Google</h3>
                  {link ? (
                    <a href={link} target="_blank" rel="noopener noreferrer" className="inline-flex min-h-9 items-center rounded-md bg-ink px-3 font-medium text-bg hover:bg-white">
                      Continue to Google
                    </a>
                  ) : (
                    <Action disabled={!g.has_client} run={async () => setLink((await api.post<{ url: string }>("/gmail/connect", { redirect_uri: redirect })).url)}>
                      Get the sign-in link
                    </Action>
                  )}
                </li>
                <li>
                  <h3 className="mb-2 font-semibold">3. Paste the address you end on</h3>
                  <p className="mb-3 text-dim">
                    After you approve, Google sends your browser to an address starting with {redirect}. If that page does not load, that is expected when APPLY runs on another machine: copy the whole address and paste it here.
                  </p>
                  <Field label="Address">
                    <Input value={pasted} onChange={(e) => setPasted(e.target.value)} />
                  </Field>
                  <Action className="mt-3" disabled={!pasted} done="Gmail is connected." run={async () => { await api.post("/gmail/complete", { url: pasted }); setPasted(""); setLink(""); await q.reload(); }}>
                    Connect
                  </Action>
                </li>
              </ol>
            )
          }
        </Load>
      </Section>
    </div>
  );
}
