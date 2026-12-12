import { useEffect, useState, type ReactNode } from "react";
import { Check, ChevronDown, ChevronRight, Loader2, Plus } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fetchProviderModels } from "@/lib/api";
import { providerDisplayLabel } from "@/lib/provider-brand";
import { cn } from "@/lib/utils";
import type { ModelRef, ProviderModelsPayload, SettingsPayload } from "@/lib/types";

import {
  currentModelRef,
  modelKey,
  OAUTH_CATALOG_PROVIDERS,
  recentModels,
  sameModel,
  selectableModelProviders,
  savedModels,
} from "@/components/settings/model-selection";
import { connectionProblem } from "@/components/settings/provider-connection";
import {
  modelPresetValue,
  normalizeContextWindowTokens,
  settingsProviderConfigured,
  settingsProviderRow,
} from "@/components/settings/settings-helpers";
import {
  SegmentedControl,
  SettingsGroup,
  SettingsRow,
} from "@/components/settings/settings-primitives";
import {
  DEFERRED_MODEL_LIST_PROVIDERS,
  DEFERRED_MODEL_LIST_QUERY_MIN_LENGTH,
  ProviderPickerIcon,
} from "@/components/settings/settings-provider-picker";

const CONTEXT_WINDOW_OPTIONS = [
  { value: "8192", label: "8K" },
  { value: "32768", label: "32K" },
  { value: "65536", label: "64K" },
  { value: "131072", label: "128K" },
  { value: "200000", label: "200K" },
  { value: "262144", label: "256K" },
  { value: "500000", label: "500K" },
];
const MODEL_LIST_LIMIT = 80;
const FALLBACK_EFFORTS = ["", "low", "medium", "high"];
// Catalogs list levels in different orders; always show them from least to most effort.
const EFFORT_ORDER = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max", "adaptive"];

type ProviderRow = SettingsPayload["providers"][number];

export interface ModelOptions {
  contextWindowTokens?: number;
  reasoningEffort?: string;
}

// A saved value outside the presets (e.g. written straight into config.json) stays visible
// and selected, so the screen never shows a window nobody chose.
function contextWindowOptions(tokens: number): Array<{ value: string; label: string }> {
  if (CONTEXT_WINDOW_OPTIONS.some((option) => option.value === String(tokens))) {
    return CONTEXT_WINDOW_OPTIONS;
  }
  const custom = { value: String(tokens), label: tokens.toLocaleString("en-US") };
  const at = CONTEXT_WINDOW_OPTIONS.findIndex((option) => Number(option.value) > tokens);
  return at < 0
    ? [...CONTEXT_WINDOW_OPTIONS, custom]
    : [...CONTEXT_WINDOW_OPTIONS.slice(0, at), custom, ...CONTEXT_WINDOW_OPTIONS.slice(at)];
}

function contextWindowLabel(tokens: number): string {
  return (
    CONTEXT_WINDOW_OPTIONS.find((option) => option.value === String(tokens))?.label ??
    `${Math.round(tokens / 1000)}K`
  );
}

export function ModelsSettings({
  token,
  settings,
  saving,
  showBrandLogos,
  providerSaving,
  onProviderOAuthLogin,
  onSelectModel,
  onSaveModelOptions,
  onDeleteModel,
  onAddProvider,
}: {
  token: string;
  settings: SettingsPayload;
  saving: boolean;
  showBrandLogos: boolean;
  providerSaving: string | null;
  onProviderOAuthLogin: (provider: string) => void;
  onSelectModel: (ref: ModelRef) => Promise<boolean>;
  onSaveModelOptions: (options: ModelOptions) => void;
  onDeleteModel: (name: string) => void;
  onAddProvider: () => void;
}) {
  const { t } = useTranslation();
  const tx = (key: string, fallback: string, values?: Record<string, unknown>) =>
    t(key, { defaultValue: fallback, ...(values ?? {}) });

  const current = currentModelRef(settings);
  const currentProvider = settingsProviderRow(settings, current.provider);
  const currentReady = settingsProviderConfigured(settings, current.provider);
  const needsSignIn = currentProvider?.auth_type === "oauth" && !currentProvider.configured;
  const signingIn = providerSaving !== null && providerSaving === currentProvider?.name;
  const contextTokens = normalizeContextWindowTokens(settings.agent.context_window_tokens);
  const recent = recentModels(settings);
  const selectableProviders = selectableModelProviders(settings);

  const [selected, setSelected] = useState<ModelRef | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [applied, setApplied] = useState(false);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const pick = (ref: ModelRef) => {
    setSelected(ref);
    setApplied(false);
  };

  const apply = async () => {
    if (!selected) return;
    if (await onSelectModel(selected)) {
      setSelected(null);
      setApplied(true);
    }
  };

  const providerLabel = (provider: string) => providerDisplayLabel(settings.providers, provider);
  const unavailableReason = (provider: string) => {
    if (settingsProviderRow(settings, provider)?.configured) return null;
    return settingsProviderRow(settings, provider)?.auth_type === "oauth"
      ? tx("settings.models.signInNeeded", "Sign in required")
      : tx("settings.models.setupNeeded", "Setup required");
  };
  const modelOption = (ref: ModelRef, detail?: string) => {
    const reason = unavailableReason(ref.provider);
    const inUse = sameModel(ref, current);
    return (
      <ModelOption
        key={`${ref.provider}:${ref.model}`}
        label={ref.model}
        detail={reason ?? (inUse ? tx("settings.models.inUseBadge", "In use") : detail)}
        checked={sameModel(ref, selected)}
        disabled={inUse || Boolean(reason)}
        onSelect={() => pick(ref)}
      />
    );
  };

  return (
    <div className="space-y-7">
      <section aria-label={tx("settings.models.inUse", "In use now")} className="space-y-2">
        <SectionTitle>{tx("settings.models.inUse", "In use now")}</SectionTitle>
        <SettingsGroup>
          <div className="flex items-center gap-3 px-4 py-3.5">
            <ProviderPickerIcon
              provider={current.provider}
              showBrandLogos={showBrandLogos}
              unconfigured={!currentReady}
            />
            <div className="min-w-0 leading-tight">
              <p className="truncate text-[14px] font-semibold text-foreground">
                {current.model || tx("settings.values.notConfigured", "Not configured")}
              </p>
              <p className="mt-1 text-[12px] text-muted-foreground">
                {providerLabel(current.provider)}
                {" · "}
                {!currentReady
                  ? tx("settings.values.notConfigured", "Not configured")
                  : currentProvider?.auth_type === "oauth"
                    ? tx("settings.oauth.signedIn", "Signed in")
                    : tx("settings.values.configured", "Configured")}
              </p>
              <p className="mt-0.5 text-[12px] text-muted-foreground">
                {tx("settings.rows.contextWindow", "Context window")}{" "}
                {contextWindowLabel(contextTokens)}
                {" · "}
                {tx("settings.models.reasoningEffort", "Reasoning effort")}{" "}
                {settings.agent.reasoning_effort ||
                  tx("settings.models.reasoningDefault", "default")}
              </p>
            </div>
          </div>
          {needsSignIn ? (
            <SettingsRow
              title={tx("settings.oauth.signInRequired", "Sign in required")}
              description={tx(
                "settings.oauth.signInBeforeSaving",
                "Sign in before saving this OAuth provider as the active model provider.",
              )}
            >
              <Button
                size="sm"
                variant="outline"
                className="rounded-full"
                onClick={() => currentProvider && onProviderOAuthLogin(currentProvider.name)}
                disabled={!currentProvider?.oauth_login_supported || signingIn}
              >
                {signingIn ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden />
                ) : null}
                {signingIn
                  ? tx("settings.oauth.signingIn", "Signing in...")
                  : tx("settings.oauth.signIn", "Sign in")}
              </Button>
            </SettingsRow>
          ) : null}
        </SettingsGroup>
        <p className="px-1 text-[11.5px] leading-5 text-muted-foreground">
          {tx(
            "settings.models.inUseHelp",
            "The saved default for new replies. A temporary /model switch in chat is not shown here.",
          )}
        </p>
      </section>

      <section aria-label={tx("settings.models.change", "Change model")} className="space-y-2">
        <SectionTitle>{tx("settings.models.change", "Change model")}</SectionTitle>
        <SettingsGroup>
          {recent.length ? (
            <div role="radiogroup" aria-label={tx("settings.models.recent", "Recently used")}>
              <GroupLabel>{tx("settings.models.recent", "Recently used")}</GroupLabel>
              {recent.map((ref) => modelOption(ref, providerLabel(ref.provider)))}
            </div>
          ) : null}

          <div>
            <GroupLabel>{tx("settings.models.others", "Choose another model")}</GroupLabel>
            {selectableProviders.length ? null : (
              <p className="px-4 pb-2 text-[12px] text-muted-foreground">
                {tx("settings.byok.noConfiguredProviders", "No configured providers")}
              </p>
            )}
            {selectableProviders.map((provider) => {
              const open = expanded === provider.name;
              const Chevron = open ? ChevronDown : ChevronRight;
              return (
                <div key={provider.name}>
                  <button
                    type="button"
                    aria-expanded={open}
                    onClick={() => setExpanded(open ? null : provider.name)}
                    className="flex w-full items-center gap-2.5 px-4 py-2 text-left text-[13px] hover:bg-accent/55"
                  >
                    <Chevron className="h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                    <ProviderPickerIcon provider={provider.name} showBrandLogos={showBrandLogos} />
                    <span className="min-w-0 flex-1 truncate font-medium">{provider.label}</span>
                    <span className="text-[11.5px] text-muted-foreground">
                      {provider.auth_type === "oauth"
                        ? tx("settings.oauth.signedIn", "Signed in")
                        : tx("settings.values.configured", "Configured")}
                    </span>
                  </button>
                  {open ? (
                    <ProviderModelList
                      token={token}
                      settings={settings}
                      provider={provider}
                      renderOption={modelOption}
                    />
                  ) : null}
                </div>
              );
            })}
            <button
              type="button"
              onClick={onAddProvider}
              className="flex w-full items-center gap-2.5 px-4 py-2 text-left text-[13px] font-medium hover:bg-accent/55"
            >
              <Plus className="h-3.5 w-3.5 text-muted-foreground" aria-hidden />
              {tx("settings.byok.notConfiguredSection", "Add model provider")}
            </button>
          </div>

          <div className="flex min-h-[58px] flex-wrap items-center justify-between gap-3 px-4 py-3">
            <p role="status" className="min-w-0 break-all text-[12.5px] text-muted-foreground">
              {selected
                ? tx("settings.models.selected", "Selected: {{model}} · {{provider}}", {
                    model: selected.model,
                    provider: providerLabel(selected.provider),
                  })
                : applied
                  ? tx("settings.models.applied", "Changed. It applies from the next message.")
                  : tx("settings.models.pickHint", "Pick a model to change to.")}
            </p>
            <Button
              size="sm"
              variant="outline"
              className="rounded-full"
              disabled={!selected || saving}
              onClick={() => void apply()}
            >
              {saving ? <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden /> : null}
              {tx("settings.models.apply", "Use this model")}
            </Button>
          </div>
        </SettingsGroup>
      </section>

      <section className="space-y-2">
        <button
          type="button"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen((value) => !value)}
          className="flex items-center gap-1.5 px-1 text-[13px] font-semibold text-foreground/85"
        >
          {advancedOpen ? (
            <ChevronDown className="h-3.5 w-3.5" aria-hidden />
          ) : (
            <ChevronRight className="h-3.5 w-3.5" aria-hidden />
          )}
          {tx("settings.models.advanced", "Advanced")}
        </button>
        {advancedOpen ? (
          <AdvancedModelSettings
            token={token}
            settings={settings}
            saving={saving}
            onSave={onSaveModelOptions}
            onDelete={onDeleteModel}
          />
        ) : null}
      </section>
    </div>
  );
}

function AdvancedModelSettings({
  token,
  settings,
  saving,
  onSave,
  onDelete,
}: {
  token: string;
  settings: SettingsPayload;
  saving: boolean;
  onSave: (options: ModelOptions) => void;
  onDelete: (name: string) => void;
}) {
  const { t } = useTranslation();
  const tx = (key: string, fallback: string) => t(key, { defaultValue: fallback });
  const current = currentModelRef(settings);
  const activeName = modelPresetValue(settings);
  const contextTokens = normalizeContextWindowTokens(settings.agent.context_window_tokens);
  const effort = settings.agent.reasoning_effort ?? "";
  const [contextDraft, setContextDraft] = useState(contextTokens);
  const [effortDraft, setEffortDraft] = useState(effort);
  const [catalogEfforts, setCatalogEfforts] = useState<string[] | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  useEffect(() => {
    setContextDraft(contextTokens);
    setEffortDraft(effort);
  }, [contextTokens, effort, current.model]);

  const providerReady = settingsProviderRow(settings, current.provider)?.configured;
  useEffect(() => {
    setCatalogEfforts(null);
    if (!providerReady || !OAUTH_CATALOG_PROVIDERS.has(current.provider)) return;
    let cancelled = false;
    const wanted = modelKey(current.provider, current.model);
    fetchProviderModels(token, current.provider)
      .then((payload) => {
        const found = payload.models.find(
          (model) => modelKey(current.provider, model.id) === wanted,
        );
        if (!cancelled) setCatalogEfforts(found?.reasoning_efforts ?? null);
      })
      // The generic choices below stay usable without the catalog.
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [current.model, current.provider, providerReady, token]);

  const known = catalogEfforts
    ? ["", ...catalogEfforts]
    : (settings.model_presets.find((preset) => preset.name === activeName)
        ?.reasoning_effort_values ?? FALLBACK_EFFORTS);
  const efforts = (known.includes(effort) ? [...known] : [...known, effort]).sort(
    (left, right) => EFFORT_ORDER.indexOf(left) - EFFORT_ORDER.indexOf(right),
  );
  const options: ModelOptions = {
    ...(contextDraft !== contextTokens ? { contextWindowTokens: contextDraft } : {}),
    ...(effortDraft !== effort ? { reasoningEffort: effortDraft } : {}),
  };
  const saved = settings.model_presets.filter((preset) => !preset.is_default);

  return (
    <>
      <SettingsGroup>
        <SettingsRow
          title={tx("settings.rows.contextWindow", "Context window")}
          description={tx(
            "settings.help.contextWindow",
            "Choose the default context budget for this model configuration.",
          )}
        >
          <SegmentedControl
            value={String(contextDraft)}
            options={contextWindowOptions(contextTokens)}
            onChange={(value) => setContextDraft(Number(value))}
          />
        </SettingsRow>
        <SettingsRow
          title={tx("settings.models.reasoningEffort", "Reasoning effort")}
          description={tx(
            "settings.models.reasoningHelp",
            "How long the model in use thinks before answering.",
          )}
        >
          <SegmentedControl
            value={effortDraft}
            options={efforts.map((value) => ({
              value,
              label: value || tx("settings.models.reasoningDefault", "default"),
            }))}
            onChange={setEffortDraft}
          />
        </SettingsRow>
        <div className="flex justify-end px-4 py-3">
          <Button
            size="sm"
            variant="outline"
            className="rounded-full"
            disabled={saving || Object.keys(options).length === 0}
            onClick={() => onSave(options)}
          >
            {tx("settings.actions.save", "Save")}
          </Button>
        </div>
      </SettingsGroup>

      {saved.length ? (
        <SettingsGroup>
          <GroupLabel>{tx("settings.models.savedModels", "Saved models")}</GroupLabel>
          <ul aria-label={tx("settings.models.savedModels", "Saved models")}>
            {saved.map((preset) => (
              <li key={preset.name} className="flex items-center gap-3 px-4 py-2 text-[13px]">
                <span className="min-w-0 flex-1">
                  <span className="block break-all">{preset.label}</span>
                  <span className="block break-all text-[11.5px] text-muted-foreground">
                    {providerDisplayLabel(settings.providers, preset.provider)} · {preset.model}
                  </span>
                </span>
                {preset.name === activeName ? (
                  <span className="text-[11.5px] text-muted-foreground">
                    {tx("settings.models.inUseBadge", "In use")}
                  </span>
                ) : (
                  <Button
                    size="sm"
                    variant="ghost"
                    className={cn("rounded-full", confirming === preset.name && "text-destructive")}
                    disabled={saving}
                    aria-label={`${
                      confirming === preset.name
                        ? tx("settings.models.confirmDelete", "Confirm delete")
                        : tx("settings.models.delete", "Delete")
                    }: ${preset.label}`}
                    onClick={() => {
                      if (confirming !== preset.name) {
                        setConfirming(preset.name);
                        return;
                      }
                      setConfirming(null);
                      onDelete(preset.name);
                    }}
                  >
                    {confirming === preset.name
                      ? tx("settings.models.confirmDelete", "Confirm delete")
                      : tx("settings.models.delete", "Delete")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </SettingsGroup>
      ) : null}
    </>
  );
}

function SectionTitle({ children }: { children: ReactNode }) {
  return (
    <h2 className="px-1 text-[13px] font-semibold tracking-[-0.01em] text-foreground/85">
      {children}
    </h2>
  );
}

function GroupLabel({ children }: { children: ReactNode }) {
  return (
    <p className="px-4 pb-1 pt-3 text-[11.5px] font-medium text-muted-foreground">{children}</p>
  );
}

export function ModelOption({
  label,
  detail,
  checked,
  disabled,
  onSelect,
}: {
  label: string;
  detail?: string;
  checked: boolean;
  disabled: boolean;
  onSelect: () => void;
}) {
  return (
    <button
      type="button"
      role="radio"
      aria-checked={checked}
      disabled={disabled}
      onClick={onSelect}
      className={cn(
        "flex w-full items-center gap-2.5 px-4 py-2 text-left text-[13px]",
        checked ? "bg-muted/80" : "hover:bg-accent/55",
        disabled && "cursor-default text-muted-foreground hover:bg-transparent",
      )}
    >
      <span
        className={cn(
          "grid h-4 w-4 shrink-0 place-items-center rounded-full border",
          checked ? "border-foreground" : "border-border",
        )}
        aria-hidden
      >
        {checked ? <Check className="h-2.5 w-2.5" /> : null}
      </span>
      <span className="min-w-0 flex-1 break-all">{label}</span>
      {detail ? (
        <span className="shrink-0 text-[11.5px] text-muted-foreground">{detail}</span>
      ) : null}
    </button>
  );
}

/** Saved models of one provider, its fetched catalog when available, and a typed ID. */
export function ProviderModelList({
  token,
  settings,
  provider,
  renderOption,
  allowCustomId = true,
}: {
  token: string;
  settings: SettingsPayload;
  provider: ProviderRow;
  allowCustomId?: boolean;
  renderOption: (ref: ModelRef) => ReactNode;
}) {
  const { t } = useTranslation();
  const tx = (key: string, fallback: string) => t(key, { defaultValue: fallback });
  const [query, setQuery] = useState("");
  const [payload, setPayload] = useState<ProviderModelsPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const normalized = query.trim().toLowerCase();
  const canFetch = provider.auth_type !== "oauth" || OAUTH_CATALOG_PROVIDERS.has(provider.name);
  const deferred = allowCustomId && DEFERRED_MODEL_LIST_PROVIDERS.has(provider.name);
  const shouldFetch =
    canFetch && (!deferred || normalized.length >= DEFERRED_MODEL_LIST_QUERY_MIN_LENGTH);

  useEffect(() => {
    if (!shouldFetch) return;
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetchProviderModels(token, provider.name)
      .then((next) => {
        if (!cancelled) setPayload(next);
      })
      .catch((err) => {
        if (!cancelled) setError((err as Error).message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [provider.name, shouldFetch, token]);

  // The model in use is listed even when no saved configuration names this provider.
  const saved = [currentModelRef(settings), ...savedModels(settings)]
    .filter((ref) => ref.provider === provider.name && ref.model)
    .map((ref) => ref.model);
  const waitForCatalogSearch = allowCustomId && payload?.catalog_kind === "catalog" && !normalized;
  const fetched =
    payload?.status === "available" && !waitForCatalogSearch
      ? payload.models.map((model) => model.id)
      : [];
  // Saved IDs come first, so a fetched model already saved under another prefix is dropped.
  const byKey = new Map<string, string>();
  const catalogKeys = new Set(fetched.map((id) => modelKey(provider.name, id)));
  const includeSaved = allowCustomId || !canFetch || payload?.status === "unsupported";
  const savedOptions = includeSaved ? saved : saved.filter((id) => catalogKeys.has(modelKey(provider.name, id)));
  for (const id of [...savedOptions, ...fetched]) {
    const key = modelKey(provider.name, id);
    if (!byKey.has(key)) byKey.set(key, id);
  }
  const ids = [...byKey.values()];
  const visible = ids
    .filter((id) => !normalized || id.toLowerCase().includes(normalized))
    .slice(0, MODEL_LIST_LIMIT);
  const typed = query.trim();
  const searchLabel = allowCustomId
    ? tx("settings.models.searchModels", "Search or type model ID")
    : tx("thread.modelPicker.search", "Search models");

  let note: string | null = null;
  if (!canFetch && allowCustomId) {
    note = tx(
      "settings.models.savedOnly",
      "Saved models are listed. Type a model ID to use another one.",
    );
  } else if (loading) {
    note = tx("settings.models.loadingModels", "Loading models...");
  } else if (error || (payload && payload.status !== "available")) {
    note =
      (payload && connectionProblem(payload, t)) ||
      payload?.message ||
      error ||
      tx("settings.models.loadFailed", "Model list unavailable.");
  } else if ((deferred && !shouldFetch) || waitForCatalogSearch) {
    note = tx("settings.models.searchCatalog", "Search provider catalog to choose a model.");
  }

  return (
    <div className="pb-2 pl-6">
      <div role="radiogroup" aria-label={provider.label} className="max-h-[16rem] overflow-y-auto">
        {visible.map((id) => renderOption({ provider: provider.name, model: id }))}
        {allowCustomId && typed && !byKey.has(modelKey(provider.name, typed))
          ? renderOption({ provider: provider.name, model: typed })
          : null}
      </div>
      {!allowCustomId && !visible.length && !note ? (
        <p className="px-4 py-1 text-xs text-muted-foreground">{tx("thread.modelPicker.empty", "No models found")}</p>
      ) : null}
      {note ? <p className="px-4 py-1 text-[11.5px] text-muted-foreground">{note}</p> : null}
      <div className="px-4 pt-1">
        <Input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          aria-label={searchLabel}
          placeholder={searchLabel}
          className="h-8 rounded-full text-[12px]"
        />
      </div>
    </div>
  );
}
