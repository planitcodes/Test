import { useSearchParams } from "react-router";
import { Page, Tabs } from "../ui";
import { Documents } from "./settings/Documents";
import { Gmail } from "./settings/Gmail";
import { Ai, Approval, Filters, General, NotificationSettings, Security } from "./settings/Options";
import { Profile } from "./settings/Profile";
import { SavedAnswers } from "./settings/SavedAnswers";
import { Schedule } from "./settings/Schedule";

const TABS = {
  general: ["Mode and limits", General],
  profile: ["Profile", Profile],
  documents: ["Resumes and letters", Documents],
  answers: ["Saved answers", SavedAnswers],
  filters: ["Job filters", Filters],
  approval: ["Approval", Approval],
  schedule: ["Schedule", Schedule],
  ai: ["AI", Ai],
  gmail: ["Gmail", Gmail],
  notifications: ["Notifications", NotificationSettings],
  security: ["Security", Security],
} as const;
type Key = keyof typeof TABS;

export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const tab = (params.get("tab") ?? "general") as Key;
  const [, View] = TABS[tab] ?? TABS.general;
  return (
    <Page title="Settings">
      <Tabs value={tab} onChange={(t) => setParams({ tab: t })} items={Object.entries(TABS).map(([k, [label]]) => [k, label])} />
      <View />
    </Page>
  );
}
