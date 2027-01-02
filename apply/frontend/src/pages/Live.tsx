import RFB from "@novnc/novnc";
import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { api, type LiveRun, useApi } from "../api";
import { ago, plural } from "../format";
import { Action, Button, Confirm, Page } from "../ui";

export default function Live() {
  const q = useApi<LiveRun[]>("/live", 2000);
  const [control, setControl] = useState(false);
  const runs = q.data ?? [];
  const tasks = useApi<{ id: number; kind: string; status: string }[]>("/tasks?limit=20", 3000);
  const queued = tasks.data?.filter((t) => t.kind === "apply" && t.status === "queued").length ?? 0;
  const send = (id: number, command: string) => api.post(`/live/${id}/command`, { command }).then(q.reload);

  return (
    <Page wide title="Live browser">
      {q.error && <p className="mb-4 text-bad">{q.error}</p>}
      {!runs.length && q.data && <p className="mb-4 text-dim">{queued ? `${plural(queued, "application")} about to start…` : "No application is running. The browser opens here when one starts."}</p>}
      <ul className="mb-4 space-y-3">
        {runs.map((r) => {
          const held = r.state === "waiting" || r.state === "paused";
          return (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line bg-surface px-4 py-3">
              <div className="min-w-0">
                <p>
                  <Link to={`/review?id=${r.application_id}`} className="font-medium underline-offset-4 hover:underline">
                    {r.title}, {r.company}
                  </Link>
                </p>
                <p className={held ? "text-warn" : "text-dim"}>
                  {r.stale
                    ? "No sign of life from the browser. It restarts by itself if it has crashed."
                    : held
                      ? `${r.reason || "Paused"}. Do it below, then choose Resume.`
                      : `${r.step || "Starting"}, started ${ago(r.started_at)}`}
                </p>
              </div>
              <div className="flex gap-2">
                {held ? (
                  <Action kind="primary" disabled={r.command === "resume"} run={() => send(r.id, "resume").then(() => setControl(false))}>
                    Resume
                  </Action>
                ) : (
                  <Action disabled={!!r.command} run={() => send(r.id, "pause").then(() => setControl(true))}>
                    {r.command === "pause" ? "Pausing…" : "Pause and take control"}
                  </Action>
                )}
                <Confirm
                  label="Stop"
                  title="Stop this application?"
                  body="Answers so far are kept, and you can continue later from Review."
                  run={() => send(r.id, "stop")}
                />
              </div>
            </li>
          );
        })}
      </ul>
      <Screen control={control} setControl={setControl} running={runs.length} held={runs.some((r) => r.state === "waiting")} />
    </Page>
  );
}

function Screen({ control, setControl, running, held }: { control: boolean; setControl: (v: boolean) => void; running: number; held: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  const rfb = useRef<RFB | null>(null);
  const [state, setState] = useState<"connecting" | "on" | "off">("connecting");
  const [attempt, setAttempt] = useState(0);
  const [paste, setPaste] = useState("");

  useEffect(() => {
    let gone = false;
    let retry: ReturnType<typeof setTimeout>;
    setState("connecting");
    const again = () => {
      if (gone) return;
      setState("off");
      retry = setTimeout(() => setAttempt((n) => n + 1), 5000);
    };
    api
      .post<{ password: string }>("/live/ticket")
      .then(({ password }) => {
        if (gone || !box.current) return;
        const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/browser/websockify`;
        const r = new RFB(box.current, url, { credentials: { password } });
        r.scaleViewport = true;
        r.viewOnly = true;
        r.background = "#191919";
        r.addEventListener("connect", () => !gone && setState("on"));
        r.addEventListener("disconnect", again);
        rfb.current = r;
      })
      .catch(again);
    return () => {
      gone = true;
      clearTimeout(retry);
      rfb.current?.disconnect();
      rfb.current = null;
    };
  }, [attempt]);

  // When the page asks for a person, the person needs the keyboard.
  useEffect(() => {
    if (held) setControl(true);
  }, [held, setControl]);

  useEffect(() => {
    if (!rfb.current) return;
    rfb.current.viewOnly = !control;
    if (control) rfb.current.focus();
  }, [control, state]);

  return (
    <div>
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <p className="text-dim">
          {state === "on" ? (control ? "You have control. Clicks and typing go to the browser." : "View only.") : state === "connecting" ? "Connecting to the browser…" : "The browser is not reachable. Trying again every few seconds."}
          {running > 1 && ` ${plural(running, "application")} share this screen.`}
        </p>
        {state === "on" && <Button onClick={() => setControl(!control)}>{control ? "Switch to view only" : "Take control"}</Button>}
      </div>
      <div ref={box} className={`aspect-[1360/900] max-h-[calc(100dvh-13rem)] w-full overflow-hidden rounded-lg border ${control ? "border-accent" : "border-line"} bg-surface ${state === "on" ? "" : "hidden"}`} />
      {control && state === "on" && (
        <form
          className="mt-3 flex max-w-xl gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            rfb.current?.clipboardPasteFrom(paste);
            setPaste("");
            rfb.current?.focus();
          }}
        >
          <input
            aria-label="Text for the browser's clipboard"
            placeholder="Send text to the browser's clipboard, then press Ctrl+V there"
            className="control"
            value={paste}
            onChange={(e) => setPaste(e.target.value)}
          />
          <Button type="submit" disabled={!paste}>
            Send
          </Button>
        </form>
      )}
    </div>
  );
}
