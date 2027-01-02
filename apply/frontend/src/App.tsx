import { lazy, Suspense, useEffect, useState } from "react";
import { Link, NavLink, Route, Routes, useLocation } from "react-router";
import { api, type LiveRun, useApi } from "./api";
import { ago } from "./format";
import { Accounts } from "./pages/Accounts";
import { Activity } from "./pages/Activity";
import { Companies } from "./pages/Companies";
import { GmailCallback } from "./pages/GmailCallback";
import { Jobs } from "./pages/Jobs";
import { Overview } from "./pages/Overview";
import { Review } from "./pages/Review";
import { SettingsPage } from "./pages/Settings";
import { SignIn } from "./pages/SignIn";
import { Tracker } from "./pages/Tracker";
import { Button, Dialog, Page } from "./ui";

// noVNC is only needed on this page.
const Live = lazy(() => import("./pages/Live"));

export const WAITING = ["ready_for_review", "manual_intervention_required", "account_required", "verification_pending", "failed"];

export function App() {
  const auth = useApi<{ configured: boolean; signed_in: boolean }>("/auth/status");
  const { reload } = auth;
  useEffect(() => {
    const again = () => void reload();
    window.addEventListener("signed-out", again);
    return () => window.removeEventListener("signed-out", again);
  }, [reload]);

  if (!auth.data)
    return (
      <div className="grid min-h-dvh place-items-center p-6 text-center">
        {auth.error ? (
          <div>
            <p className="mb-4">{auth.error}</p>
            <Button onClick={reload}>Try again</Button>
          </div>
        ) : (
          <p className="text-dim">Loading…</p>
        )}
      </div>
    );
  if (!auth.data.signed_in) return <SignIn configured={auth.data.configured} onDone={reload} />;
  return <Shell onSignOut={reload} />;
}

function Shell({ onSignOut }: { onSignOut: () => void }) {
  const counts = useApi<Record<string, number>>("/applications/counts", 15000);
  const live = useApi<LiveRun[]>("/live", 10000);
  const [menu, setMenu] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => {
    setMenu(false);
    window.scrollTo(0, 0);
    void counts.reload();
  }, [pathname, counts.reload]);

  const waiting = WAITING.reduce((n, s) => n + (counts.data?.[s] ?? 0), 0);
  const held = live.data?.some((r) => r.state === "waiting");
  const nav: [string, string, string?][] = [
    ["/", "Overview"],
    ["/jobs", "Jobs"],
    ["/review", "Review", waiting ? String(waiting) : undefined],
    ["/tracker", "Applications"],
    ["/browser", "Live browser", held ? "Needs you" : live.data?.length ? "Running" : undefined],
    ["/companies", "Companies"],
    ["/accounts", "Accounts"],
    ["/activity", "Activity"],
    ["/settings", "Settings"],
  ];

  return (
    <div className="md:grid md:grid-cols-[13rem_minmax(0,1fr)]">
      <header className="sticky top-0 z-20 border-line bg-bg max-md:border-b md:h-dvh md:border-r">
        <div className="flex items-center justify-between px-4 py-2 md:px-5 md:pt-7 md:pb-5">
          <Link to="/" className="text-lg font-semibold tracking-[0.14em]">
            APPLY
          </Link>
          <Button kind="quiet" className="md:hidden" aria-expanded={menu} aria-controls="nav" onClick={() => setMenu(!menu)}>
            Menu{waiting ? ` (${waiting})` : ""}
          </Button>
        </div>
        <nav id="nav" aria-label="Main" className={`${menu ? "block" : "hidden"} px-2 pb-3 md:block`}>
          {nav.map(([to, label, note]) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) =>
                `flex items-center justify-between rounded-md px-3 py-1.5 pointer-coarse:py-3 ${isActive ? "bg-raised" : "text-dim hover:text-ink"}`
              }
            >
              {label}
              {note && <span className={`num text-sm ${note === "Running" ? "text-dim" : "text-warn"}`}>{note}</span>}
            </NavLink>
          ))}
          <div className="mt-3 border-t border-line pt-3">
            <Notifications />
            <button
              type="button"
              className="block w-full rounded-md px-3 py-1.5 text-left text-dim hover:text-ink pointer-coarse:py-3"
              onClick={() => void api.post("/auth/logout").finally(onSignOut)}
            >
              Sign out
            </button>
          </div>
        </nav>
      </header>
      <main className="min-w-0">
        <Suspense fallback={<p className="p-8 text-dim">Loading…</p>}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/jobs" element={<Jobs />} />
            <Route path="/review" element={<Review />} />
            <Route path="/tracker" element={<Tracker />} />
            <Route path="/browser" element={<Live />} />
            <Route path="/companies" element={<Companies />} />
            <Route path="/accounts" element={<Accounts />} />
            <Route path="/activity" element={<Activity />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/gmail/callback" element={<GmailCallback />} />
            <Route
              path="*"
              element={
                <Page title="Page not found">
                  <Link to="/" className="text-link">
                    Go to the overview
                  </Link>
                </Page>
              }
            />
          </Routes>
        </Suspense>
      </main>
    </div>
  );
}

type Note = { id: number; at: string; level: string; title: string; body: string; link: string; read: boolean };

function Notifications() {
  const q = useApi<{ unread: number; items: Note[] }>("/notifications", 20000);
  const [open, setOpen] = useState(false);
  const close = async () => {
    setOpen(false);
    if (q.data?.unread) {
      await api.post("/notifications/read").catch(() => {});
      await q.reload();
    }
  };
  return (
    <>
      <button
        type="button"
        className="flex w-full items-center justify-between rounded-md px-3 py-1.5 text-dim hover:text-ink pointer-coarse:py-3"
        onClick={() => setOpen(true)}
      >
        Notifications
        {!!q.data?.unread && <span className="num text-sm text-ink">{q.data.unread}</span>}
      </button>
      {open && (
        <Dialog side title="Notifications" onClose={close}>
          {!q.data?.items.length && <p className="text-dim">Nothing yet. APPLY tells you here when an application needs you.</p>}
          <ul className="divide-y divide-line">
            {q.data?.items.map((n) => (
              <li key={n.id} className="py-3">
                <div className="flex justify-between gap-4">
                  {n.link ? (
                    <Link to={n.link} onClick={close} className={`underline-offset-4 hover:underline ${n.read ? "" : "font-semibold"}`}>
                      {n.title}
                    </Link>
                  ) : (
                    <span className={n.read ? "" : "font-semibold"}>{n.title}</span>
                  )}
                  <time className="shrink-0 text-sm text-dim">{ago(n.at)}</time>
                </div>
                <p className={`whitespace-pre-line ${n.level === "error" ? "text-bad" : "text-dim"}`}>{n.body}</p>
              </li>
            ))}
          </ul>
        </Dialog>
      )}
    </>
  );
}
