import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { enableNanobotFeature } from "@/lib/api";
import type { NanobotFeatureInfo, NanobotFeaturesPayload } from "@/lib/types";
import { useClient } from "@/providers/ClientProvider";

const guides: Record<string, string> = {
  telegram: "https://t.me/BotFather",
  discord: "https://discord.com/developers/applications",
  slack: "https://api.slack.com/apps",
};

export function MessengerConnection({ feature, onSaved }: {
  feature: NanobotFeatureInfo;
  onSaved: (payload: NanobotFeaturesPayload) => void;
}) {
  const { t } = useTranslation();
  const { token } = useClient();
  const [botToken, setBotToken] = useState("");
  const [appToken, setAppToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const slack = feature.name === "slack";
  async function connect() {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      const credentials: Record<string, string> = slack
        ? { botToken: botToken.trim(), appToken: appToken.trim() }
        : { token: botToken.trim() };
      const result = await enableNanobotFeature(token, feature.name, "", credentials);
      setBotToken("");
      setAppToken("");
      setSaved(true);
      onSaved(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <fieldset disabled={busy} className="grid min-w-0 gap-2 py-2 text-sm">
      <a href={guides[feature.name]} target="_blank" rel="noreferrer" className="underline">
        {t("messengerSetup.getToken", { name: feature.display_name })}
      </a>
      <label>{t("messengerSetup.botToken")}
        <Input type="password" autoComplete="off" value={botToken} onChange={(e) => setBotToken(e.target.value)} />
      </label>
      {slack ? <label>{t("messengerSetup.appToken")}
        <Input type="password" autoComplete="off" value={appToken} onChange={(e) => setAppToken(e.target.value)} />
      </label> : null}
      <Button disabled={!botToken.trim() || (slack && !appToken.trim()) || busy} onClick={() => void connect()}>
        {feature.installed ? t("messengerSetup.verify") : t("messengerSetup.installAndVerify")}
      </Button>
      {saved ? <p role="status">{t("messengerSetup.saved")}</p> : null}
      {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    </fieldset>
  );
}
