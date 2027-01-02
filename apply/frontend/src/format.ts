export const STATUS: Record<string, { label: string; tone: string }> = {
  discovered: { label: "Discovered", tone: "text-dim" },
  shortlisted: { label: "Shortlisted", tone: "text-ink" },
  account_required: { label: "Account required", tone: "text-warn" },
  verification_pending: { label: "Verification pending", tone: "text-warn" },
  in_progress: { label: "Application in progress", tone: "text-link" },
  manual_intervention_required: { label: "Needs you", tone: "text-warn" },
  ready_for_review: { label: "Ready for review", tone: "text-warn" },
  submitted: { label: "Submitted", tone: "text-ink" },
  interview: { label: "Interview", tone: "text-good" },
  rejected: { label: "Rejected", tone: "text-dim" },
  offer: { label: "Offer", tone: "text-good" },
  withdrawn: { label: "Withdrawn", tone: "text-dim" },
  failed: { label: "Failed", tone: "text-bad" },
};

export const DECISION: Record<string, string> = { eligible: "Eligible", review: "Review", skip: "Below threshold" };

export const ATS: Record<string, string> = {
  greenhouse: "Greenhouse", lever: "Lever", ashby: "Ashby", workday: "Workday", icims: "iCIMS", taleo: "Taleo",
  smartrecruiters: "SmartRecruiters", eightfold: "Eightfold", generic: "Other site", custom: "Custom site", manual: "Added by you",
};
export const atsName = (k: string) => ATS[k] ?? k;

export function ago(iso: string | null | undefined): string {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return s < -60 ? dateTime(iso) : "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 86400 * 14) return `${Math.floor(s / 86400)}d ago`;
  return date(iso);
}

export const date = (iso: string) =>
  new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    ...(Math.abs(Date.now() - new Date(iso).getTime()) > 300 * 86400e3 ? { year: "numeric" } : {}),
  });

export const dateTime = (iso: string) =>
  new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

/** A calendar date such as "2027-01-04", without shifting it by the time zone. */
export const day = (ymd: string) =>
  new Date(`${ymd}T12:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });

export function pay(min: number | null, max: number | null, currency = "USD"): string {
  const k = (n: number) =>
    n.toLocaleString("en-US", { style: "currency", currency: currency || "USD", notation: "compact", maximumFractionDigits: 0 });
  if (min && max && min !== max) return `${k(min)}–${k(max)}`;
  return min || max ? k((min || max)!) : "";
}

export const words = (s: string) => {
  const t = s.replaceAll("_", " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
};

export const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
