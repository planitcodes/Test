import { type FormEvent, useState } from "react";
import { api } from "../api";
import { Button, Field, Input } from "../ui";

export function SignIn({ configured, onDone }: { configured: boolean; onDone: () => void }) {
  const [key, setKey] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!configured && password !== again) return setError("The two passwords are not the same.");
    setBusy(true);
    setError("");
    try {
      await api.post(configured ? "/auth/login" : "/auth/setup", configured ? { password } : { setup_key: key.trim(), password });
      onDone();
    } catch (x) {
      setError((x as Error).message);
      setBusy(false);
    }
  };

  return (
    <main className="grid min-h-dvh place-items-center px-5 py-10">
      <form onSubmit={submit} className="w-full max-w-sm space-y-4">
        <h1 className="mb-8 text-2xl font-semibold tracking-[0.14em]">APPLY</h1>
        {!configured && (
          <>
            <p className="text-dim">Choose the password for this dashboard. The setup key proves you run this server: it is in the backend container's log.</p>
            <Field label="Setup key" hint={<code>docker compose logs backend | grep "setup key"</code>}>
              <Input required autoFocus autoComplete="off" spellCheck={false} value={key} onChange={(e) => setKey(e.target.value)} />
            </Field>
          </>
        )}
        {/* Lets password managers file the login under a name. */}
        <input type="text" name="username" autoComplete="username" defaultValue="apply" hidden />
        <Field label="Password" hint={configured ? undefined : "At least 12 characters."}>
          <Input
            required
            type="password"
            autoFocus={configured}
            autoComplete={configured ? "current-password" : "new-password"}
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </Field>
        {!configured && (
          <Field label="Repeat password">
            <Input required type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} />
          </Field>
        )}
        {error && (
          <p role="alert" className="text-bad">
            {error}
          </p>
        )}
        <Button type="submit" kind="primary" className="w-full" disabled={busy}>
          {configured ? "Sign in" : "Set password"}
        </Button>
      </form>
    </main>
  );
}
