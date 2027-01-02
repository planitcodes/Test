import {
  type ButtonHTMLAttributes, type ComponentProps, createContext, type ReactNode, useCallback, useContext, useEffect, useId, useRef,
  useState,
} from "react";
import { STATUS } from "./format";

const cx = (...c: (string | false | undefined)[]) => c.filter(Boolean).join(" ");

// --- buttons

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & { kind?: "primary" | "plain" | "quiet" | "danger" };

const KINDS = {
  primary: "bg-ink text-bg hover:bg-white",
  plain: "border border-edge hover:bg-raised",
  quiet: "text-dim hover:text-ink hover:bg-raised",
  danger: "border border-edge text-bad hover:bg-raised",
};

export function Button({ kind = "plain", className, ...p }: ButtonProps) {
  return (
    <button
      type="button"
      {...p}
      className={cx(
        "inline-flex min-h-9 items-center justify-center gap-2 rounded-md px-3 font-medium whitespace-nowrap transition-colors disabled:opacity-45 pointer-coarse:min-h-11",
        KINDS[kind],
        className,
      )}
    />
  );
}

/** Runs an async action once at a time and reports failure as a toast. */
export function Action({ run, done, children, ...p }: ButtonProps & { run: () => Promise<unknown>; done?: string }) {
  const [busy, act] = useAction();
  return (
    <Button {...p} disabled={busy || p.disabled} aria-busy={busy} onClick={() => void act(run, done)}>
      {children}
    </Button>
  );
}

export function useAction(): [boolean, (run: () => Promise<unknown>, done?: string) => Promise<boolean>] {
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const act = useCallback(
    async (run: () => Promise<unknown>, done?: string) => {
      setBusy(true);
      try {
        await run();
        if (done) toast(done);
        return true;
      } catch (e) {
        toast((e as Error).message, true);
        return false;
      } finally {
        setBusy(false);
      }
    },
    [toast],
  );
  return [busy, act];
}

// --- toasts

const ToastContext = createContext<(text: string, bad?: boolean) => void>(() => {});
export const useToast = () => useContext(ToastContext);

export function Toasts({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<{ id: number; text: string; bad: boolean }[]>([]);
  const next = useRef(0);
  const box = useRef<HTMLDivElement>(null);
  const push = useCallback((text: string, bad = false) => {
    const id = next.current++;
    setItems((x) => [...x.slice(-2), { id, text, bad }]);
    setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), bad ? 9000 : 4000);
  }, []);
  // A popover sits above open dialogs, where most errors happen.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (el.matches(":popover-open")) el.hidePopover();
    if (items.length) el.showPopover();
  }, [items]);
  return (
    <ToastContext value={push}>
      {children}
      <div
        ref={box}
        popover="manual"
        role="status"
        aria-live="polite"
        className="fixed inset-auto right-4 bottom-4 m-0 w-[min(26rem,calc(100vw-2rem))] space-y-2 bg-transparent text-ink"
      >
        {items.map((i) => (
          <div key={i.id} className={cx("rounded-md border border-edge bg-raised px-4 py-3 shadow-lg", i.bad && "text-bad")}>
            {i.text}
          </div>
        ))}
      </div>
    </ToastContext>
  );
}

// --- page structure

export function Page({ title, actions, children, wide }: { title: string; actions?: ReactNode; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    document.title = `${title} · APPLY`;
  }, [title]);
  return (
    <div className={cx("px-4 py-6 md:px-8 md:py-8", wide ? "max-w-[1400px]" : "max-w-[1120px]")}>
      <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">{title}</h1>
        {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
      </header>
      {children}
    </div>
  );
}

export function Section({ title, note, actions, children }: { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className="mb-10">
      <div className="mb-3 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">{title}</h2>
          {note && <p className="max-w-prose text-dim">{note}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

/** Loading, failure and empty states, in one place. */
export function Load<T>({ q, children, empty }: { q: { data?: T; error?: string; reload: () => void }; children: (d: T) => ReactNode; empty?: ReactNode }) {
  if (q.data === undefined)
    return q.error ? (
      <div className="py-10">
        <p className="mb-3 text-bad">{q.error}</p>
        <Button onClick={q.reload}>Try again</Button>
      </div>
    ) : (
      <p className="py-10 text-dim">Loading…</p>
    );
  if (empty && Array.isArray(q.data) && !q.data.length) return <Empty>{empty}</Empty>;
  return <>{children(q.data)}</>;
}

export const Empty = ({ children }: { children: ReactNode }) => (
  <div className="max-w-prose space-y-3 border-t border-line py-8 text-dim">{children}</div>
);

export function Status({ value }: { value: string }) {
  const s = STATUS[value];
  return <span className={cx("whitespace-nowrap", s?.tone)}>{s?.label ?? value}</span>;
}

export function Notice({ children, tone = "warn" }: { children: ReactNode; tone?: "warn" | "bad" | "plain" }) {
  return (
    <div className={cx("rounded-md border border-line bg-surface px-4 py-3", tone === "warn" && "text-warn", tone === "bad" && "text-bad")}>
      {children}
    </div>
  );
}

export function Tabs({ value, onChange, items }: { value: string; onChange: (v: string) => void; items: [string, ReactNode][] }) {
  return (
    <div role="tablist" className="mb-6 flex gap-5 overflow-x-auto border-b border-line">
      {items.map(([k, label]) => (
        <button
          key={k}
          type="button"
          role="tab"
          aria-selected={k === value}
          onClick={() => onChange(k)}
          className={cx(
            "-mb-px shrink-0 border-b-2 py-2 pointer-coarse:py-3",
            k === value ? "border-ink" : "border-transparent text-dim hover:text-ink",
          )}
        >
          {label}
        </button>
      ))}
    </div>
  );
}

// --- dialogs

export function Dialog({ title, onClose, children, side }: { title: string; onClose: () => void; children: ReactNode; side?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-labelledby={id}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onMouseDown={(e) => e.target === ref.current && side && onClose()}
      className={cx(
        "border-line bg-surface p-0",
        side
          ? "m-0 ml-auto h-dvh max-h-none w-[min(44rem,100vw)] max-w-none border-l"
          : "m-auto max-h-[calc(100dvh-2rem)] w-[min(34rem,calc(100vw-2rem))] rounded-lg border",
      )}
    >
      <div className="px-5 pb-6 sm:px-6">
        <div className="sticky top-0 z-10 -mx-5 mb-4 flex items-start justify-between gap-4 border-b border-line bg-surface px-5 py-4 sm:-mx-6 sm:px-6">
          <h2 id={id} className="text-lg font-semibold">
            {title}
          </h2>
          <Button kind="quiet" className="-my-1 -mr-2" onClick={onClose}>
            Close
          </Button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

/** Asks before something that cannot be undone. */
export function Confirm({ label, title, body, run, done, kind = "danger" }: { label: string; title: string; body: ReactNode; run: () => Promise<unknown>; done?: string; kind?: ButtonProps["kind"] }) {
  const [open, setOpen] = useState(false);
  const [busy, act] = useAction();
  return (
    <>
      <Button kind={kind} onClick={() => setOpen(true)}>
        {label}
      </Button>
      {open && (
        <Dialog title={title} onClose={() => setOpen(false)}>
          <div className="mb-5 text-dim">{body}</div>
          <div className="flex justify-end gap-2">
            <Button onClick={() => setOpen(false)}>Cancel</Button>
            <Button kind="primary" disabled={busy} onClick={async () => (await act(run, done)) && setOpen(false)}>
              {label}
            </Button>
          </div>
        </Dialog>
      )}
    </>
  );
}

// --- form controls

export function Field({ label, hint, children, className }: { label: ReactNode; hint?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={cx("block", className)}>
      <span className="mb-1 block">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-sm text-dim">{hint}</span>}
    </label>
  );
}

export const Input = ({ className, ...p }: ComponentProps<"input">) => <input {...p} className={cx("control", className)} />;
export const Textarea = ({ className, ...p }: ComponentProps<"textarea">) => (
  <textarea rows={4} {...p} className={cx("control", className)} />
);

export function Select({ options, className, ...p }: ComponentProps<"select"> & { options: (string | [string, string])[] }) {
  return (
    <select {...p} className={cx("control", className)}>
      {options.map((o) => {
        const [v, l] = typeof o === "string" ? [o, o] : o;
        return (
          <option key={v} value={v}>
            {l}
          </option>
        );
      })}
    </select>
  );
}

export function NumberInput({ value, onChange, ...p }: { value: number | null; onChange: (v: number | null) => void } & Omit<ComponentProps<"input">, "value" | "onChange">) {
  return (
    <Input {...p} type="number" value={value ?? ""} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} />
  );
}

export function Check({ label, hint, checked, onChange, disabled }: { label: ReactNode; hint?: ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="flex items-start gap-3 py-1 pointer-coarse:py-2">
      <input type="checkbox" className="mt-0.5 size-4 shrink-0" checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span>
        {label}
        {hint && <span className="block text-sm text-dim">{hint}</span>}
      </span>
    </label>
  );
}

export function CheckGroup({ legend, options, value, onChange }: { legend: string; options: string[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <fieldset>
      <legend className="mb-1">{legend}</legend>
      <div className="grid gap-x-4 sm:grid-cols-2 lg:grid-cols-3">
        {options.map((o) => (
          <Check key={o} label={o} checked={value.includes(o)} onChange={(on) => onChange(on ? [...value, o] : value.filter((x) => x !== o))} />
        ))}
      </div>
    </fieldset>
  );
}

/** A list edited as comma-separated text, or one item per line. */
export function ListInput({ value, onChange, lines, ...p }: { value: string[]; onChange: (v: string[]) => void; lines?: boolean; placeholder?: string; rows?: number }) {
  const sep = lines ? "\n" : ", ";
  const [text, setText] = useState(value.join(sep));
  const change = (t: string) => {
    setText(t);
    onChange(t.split(lines ? "\n" : ",").map((x) => x.trim()).filter(Boolean));
  };
  return lines ? (
    <Textarea {...p} value={text} onChange={(e) => change(e.target.value)} />
  ) : (
    <Input placeholder={p.placeholder} value={text} onChange={(e) => change(e.target.value)} />
  );
}

export const External = ({ href, children }: { href: string; children: ReactNode }) => (
  <a href={/^https?:\/\//.test(href) ? href : undefined} target="_blank" rel="noopener noreferrer" className="text-link underline-offset-4 hover:underline">
    {children}
  </a>
);
