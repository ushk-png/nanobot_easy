import { createModelConfiguration, updateSettings } from "@/lib/api";
import type { ModelRef, SettingsPayload } from "@/lib/types";

import { defaultPreset, editableDefaultProvider } from "@/components/settings/settings-helpers";

const RECENT_LIMIT = 3;

/** Sign-in providers whose model list the gateway can load. */
export const OAUTH_CATALOG_PROVIDERS = new Set(["openai_codex", "xai_grok"]);

/**
 * Name to compare models of one provider by. Sign-in providers drop any routing prefix,
 * so `openai/gpt-x` and `openai-codex/gpt-x` are the same model there.
 */
export function modelKey(provider: string, model: string): string {
  return OAUTH_CATALOG_PROVIDERS.has(provider) ? (model.split("/").pop() ?? model) : model;
}

export function sameModel(left: ModelRef | null, right: ModelRef | null): boolean {
  return Boolean(
    left && right && left.provider === right.provider && left.model === right.model,
  );
}

export function currentModelRef(settings: SettingsPayload): ModelRef {
  const { provider, resolved_provider: resolved, model } = settings.agent;
  return { provider: provider === "auto" ? resolved || provider : provider, model };
}

/** Models of saved configurations (the default one included), without duplicates. */
export function savedModels(settings: SettingsPayload): ModelRef[] {
  const rows = settings.model_presets
    .map((preset) => ({
      provider: preset.is_default ? editableDefaultProvider(settings) : preset.provider,
      model: preset.model,
    }))
    .filter((ref) => ref.model && ref.provider && ref.provider !== "auto");
  return rows.filter((ref, index) => rows.findIndex((row) => sameModel(row, ref)) === index);
}

export function recentModels(settings: SettingsPayload): ModelRef[] {
  // A gateway that has not restarted yet sends no history, so fall back to saved models.
  const rows = settings.recent_models ?? savedModels(settings);
  const current = currentModelRef(settings);
  return rows.filter((ref) => !sameModel(ref, current)).slice(0, RECENT_LIMIT);
}

/** Mirrors `_model_configuration_slug` in nanobot/webui/settings_api.py. */
function configurationSlug(label: string): string {
  return label
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "")
    .slice(0, 48)
    .replace(/[-_]+$/, "");
}

function newConfigurationLabel(settings: SettingsPayload, ref: ModelRef): string {
  const short = (ref.model.split("/").pop() || ref.model).slice(0, 32);
  const taken = new Set(["default", ...settings.model_presets.map((preset) => preset.name)]);
  const free = (label: string) => {
    const slug = configurationSlug(label);
    return slug !== "" && !taken.has(slug);
  };
  const candidates = [short, `${short} ${ref.provider.slice(0, 12)}`];
  const found = candidates.find(free);
  if (found) return found;
  for (let index = 2; index < 100; index += 1) {
    if (free(`${index} ${short}`)) return `${index} ${short}`;
  }
  return `model ${Date.now()}`;
}

/**
 * How to make `ref` the default without rewriting any saved configuration:
 * reuse the one that already holds it, otherwise add a new one.
 */
export function planModelSwitch(
  settings: SettingsPayload,
  ref: ModelRef,
): { activate: string } | { create: ModelRef & { label: string } } {
  const named = settings.model_presets.find(
    (preset) => !preset.is_default && sameModel(preset, ref),
  );
  if (named) return { activate: named.name };
  const base = defaultPreset(settings);
  if (base && sameModel({ provider: editableDefaultProvider(settings), model: base.model }, ref)) {
    return { activate: base.name };
  }
  return { create: { ...ref, label: newConfigurationLabel(settings, ref) } };
}

export function selectableModelProviders(settings: SettingsPayload) {
  return settings.providers.filter(
    (provider, index, all) =>
      provider.configured &&
      provider.model_selectable !== false &&
      all.findIndex((other) => other.name === provider.name) === index,
  );
}

export function applyModelSelection(token: string, settings: SettingsPayload, ref: ModelRef) {
  const plan = planModelSwitch(settings, ref);
  return "activate" in plan
    ? updateSettings(token, { modelPreset: plan.activate })
    : createModelConfiguration(token, plan.create);
}
