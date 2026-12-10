import { useState } from "react";
import { useTranslation } from "react-i18next";

import { ModelOption, ProviderModelList } from "@/components/settings/ModelsSettings";
import {
  applyModelSelection,
  currentModelRef,
  sameModel,
  selectableModelProviders,
} from "@/components/settings/model-selection";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import type { ModelRef, SettingsPayload } from "@/lib/types";

export function ChatModelPicker({
  token,
  settings,
  onClose,
  onApplied,
  onOpenSettings,
}: {
  token: string;
  settings: SettingsPayload;
  onClose: () => void;
  onOpenSettings?: () => void;
  onApplied: (next: SettingsPayload) => void;
}) {
  const { t } = useTranslation();
  const providers = selectableModelProviders(settings);
  const current = currentModelRef(settings);
  const [providerName, setProviderName] = useState(current.provider);
  const provider = providers.find((row) => row.name === providerName) ?? providers[0];
  const [selected, setSelected] = useState<ModelRef | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  async function apply() {
    if (!selected || selected.provider !== provider?.name || saving) return;
    setSaving(true);
    setError("");
    try {
      onApplied(await applyModelSelection(token, settings, selected));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => {
      if (!open && !saving) onClose();
    }}>
      <DialogContent className="max-h-[85dvh] overflow-y-auto" showCloseButton={!saving}>
        <DialogTitle>{t("settings.models.change")}</DialogTitle>
        <DialogDescription>{t("thread.modelPicker.scope")}</DialogDescription>
        {provider ? (
          <fieldset disabled={saving} className="grid min-w-0 gap-3">
            <label className="grid gap-1 text-sm">
              {t("settings.rows.provider")}
              <select
                className="rounded-md border bg-background p-2"
                value={provider.name}
                onChange={(event) => {
                  setProviderName(event.target.value);
                  setSelected(null);
                  setError("");
                }}
              >
                {providers.map((row) => <option key={row.name} value={row.name}>{row.label}</option>)}
              </select>
            </label>
            <ProviderModelList
              key={provider.name}
              token={token}
              settings={settings}
              provider={provider}
              allowCustomId={false}
              renderOption={(ref) => (
                <ModelOption
                  key={ref.model}
                  label={ref.model}
                  detail={sameModel(ref, current) ? t("settings.models.inUseBadge") : undefined}
                  checked={sameModel(ref, selected ?? current)}
                  disabled={sameModel(ref, current)}
                  onSelect={() => {
                    setSelected(ref);
                    setError("");
                  }}
                />
              )}
            />
            {selected ? (
              <p role="status" className="break-all text-sm">
                {t("settings.models.selected", { model: selected.model, provider: provider.label })}
              </p>
            ) : null}
            {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
            <Button disabled={!selected || selected.provider !== provider.name || saving} onClick={() => void apply()}>
              {t("settings.models.apply")}
            </Button>
          </fieldset>
        ) : <p>{t("settings.byok.noConfiguredProviders")}</p>}
        {onOpenSettings ? (
          <Button variant="ghost" disabled={saving} onClick={() => {
            onClose();
            onOpenSettings();
          }}>
            {t("sidebar.settings")} · {t("settings.nav.models")}
          </Button>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
