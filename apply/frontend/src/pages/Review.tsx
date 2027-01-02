import { useEffect } from "react";
import { useSearchParams } from "react-router";
import { type AppRow, useApi } from "../api";
import { ago, plural } from "../format";
import { Empty, Load, Page, Status } from "../ui";
import { Application } from "./Application";

export function Review() {
  const q = useApi<AppRow[]>("/applications?scope=review", 15000);
  const [params, setParams] = useSearchParams();
  const id = Number(params.get("id")) || null;
  const first = q.data?.[0]?.id;
  const wide = typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches;
  useEffect(() => {
    if (!id && first && wide) setParams({ id: String(first) }, { replace: true });
  }, [id, first, wide, setParams]);

  return (
    <Page wide title="Review">
      <Load q={q}>
        {(rows) =>
          !rows.length && !id ? (
            <Empty>Nothing needs you. Applications stop here when they are ready to send, or when a question, CAPTCHA or sign-in needs a person.</Empty>
          ) : (
            <div className="grid gap-x-10 lg:grid-cols-[19rem_minmax(0,1fr)]">
              <ul className={`divide-y divide-line self-start border-y border-line lg:sticky lg:top-8 ${id ? "max-lg:hidden" : ""}`}>
                {rows.map((a) => (
                  <li key={a.id}>
                    <button
                      type="button"
                      aria-current={a.id === id}
                      onClick={() => setParams({ id: String(a.id) })}
                      className={`w-full px-3 py-3 text-left ${a.id === id ? "bg-raised" : "hover:bg-surface"}`}
                    >
                      <span className="block truncate font-medium">{a.title}</span>
                      <span className="block truncate text-dim">{a.company}</span>
                      <span className="mt-1 flex justify-between gap-3 text-sm">
                        <span>
                          <Status value={a.status} />
                          {!!a.open_questions && <span className="text-dim">, {plural(a.open_questions, "answer")}</span>}
                        </span>
                        <span className="text-dim">{ago(a.updated_at)}</span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
              {id && (
                <div className="min-w-0 max-w-3xl">
                  <button type="button" className="mb-4 text-link lg:hidden" onClick={() => setParams({})}>
                    Back to the queue
                  </button>
                  <Application key={id} id={id} onChange={q.reload} />
                </div>
              )}
            </div>
          )
        }
      </Load>
    </Page>
  );
}
