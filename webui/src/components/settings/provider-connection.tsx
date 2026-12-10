import { useEffect, useRef, useState } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";

import { fetchProviderModels } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { ProviderModelsPayload, SettingsPayload } from "@/lib/types";
import { useClient } from "@/providers/ClientProvider";

type ProviderRow = SettingsPayload["providers"][number];

export const API_BASE_EXAMPLE = "http://192.168.0.10:8000/v1";

/** Servers the user runs (custom, vLLM, Ollama...): the address matters, a key may not. */
export function isSelfHostedProvider(provider: ProviderRow): boolean {
  return (
    provider.auth_type !== "oauth" &&
    provider.api_key_required === false &&
    !["azure_openai", "bedrock"].includes(provider.name)
  );
}

/** Mirrors `_validate_api_base` in nanobot/webui/settings_api.py. */
export function isValidApiBase(value: string): boolean {
  return value.includes("${") || /^https?:\/\/[^\s/?#]+([/?#]\S*)?$/i.test(value);
}

/** What went wrong with the server, in the user's language; null when unknown. */
export function connectionProblem(payload: ProviderModelsPayload, t: TFunction): string | null {
  switch (payload.reason) {
    case "unauthorized":
      return t("settings.byok.connectionUnauthorized", {
        defaultValue: "The server refused the API key. Enter the key set on that server.",
      });
    case "unreachable":
      return t("settings.byok.connectionUnreachable", {
        defaultValue:
          "Could not reach the server. Check the address and port, that the server is running, and that it accepts connections from other computers.",
      });
    case "not_found":
      return t("settings.byok.connectionNotFound", {
        defaultValue: "No model list at this address. Check that it ends with /v1.",
      });
    case "http_error":
    case "bad_response":
      return t("settings.byok.connectionFailed", {
        defaultValue: "The server did not return a model list.",
      });
    default:
      return null;
  }
}

/** Asks the saved server for its models once, so a bad address or key shows right here. */
export function ProviderConnectionStatus({ provider }: { provider: string }) {
  const { t } = useTranslation();
  const { token } = useClient();
  const [payload, setPayload] = useState<ProviderModelsPayload | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setPayload(null);
    setError(null);
    fetchProviderModels(token, provider)
      .then((next) => {
        if (!cancelled) setPayload(next);
      })
      .catch((err) => {
        if (!cancelled) setError((err as Error).message);
      });
    return () => {
      cancelled = true;
    };
  }, [provider, token]);

  const connected = payload?.status === "available";
  const message = error
    ? error
    : !payload
      ? t("settings.byok.connectionChecking", { defaultValue: "Checking the connection..." })
      : connected
        ? t("settings.byok.connectionOk", {
            total: payload.model_count,
            defaultValue: "Connected · {{total}} models",
          })
        : (connectionProblem(payload, t) ?? payload.message ?? null);

  // Saving moves the provider up into the configured list, which can leave the result off screen.
  const line = useRef<HTMLParagraphElement>(null);
  useEffect(() => {
    line.current?.scrollIntoView?.({ block: "center" });
  }, [message]);

  if (!message) return null;

  return (
    <p
      ref={line}
      role="status"
      className={cn(
        "text-[12px] leading-5",
        error || (payload && !connected) ? "text-destructive" : "text-muted-foreground",
      )}
    >
      {message}
    </p>
  );
}
