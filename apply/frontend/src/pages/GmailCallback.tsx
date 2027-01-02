import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api } from "../api";
import { Page } from "../ui";

export function GmailCallback() {
  const [result, setResult] = useState<{ email?: string; error?: string }>({});
  const sent = useRef(false);
  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    const url = window.location.href;
    // The code is single use, but there is no reason to leave it in the history.
    window.history.replaceState(null, "", "/gmail/callback");
    api
      .post<{ email: string }>("/gmail/complete", { url })
      .then((r) => setResult({ email: r.email }))
      .catch((e: Error) => setResult({ error: e.message }));
  }, []);
  return (
    <Page title="Connect Gmail">
      {result.email ? <p>Connected to {result.email}.</p> : result.error ? <p className="text-bad">{result.error}</p> : <p className="text-dim">Finishing the connection…</p>}
      {(result.email || result.error) && (
        <Link to="/settings?tab=gmail" className="mt-4 inline-block text-link">
          Back to Gmail settings
        </Link>
      )}
    </Page>
  );
}
