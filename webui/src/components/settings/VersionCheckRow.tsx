import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowUpCircle, Check, ExternalLink, Loader2 } from "lucide-react";
import { useTranslation } from "react-i18next";

import { Button } from "@/components/ui/button";
import {
  checkVersion,
  fetchUpdateStatus,
  startUpdate,
  type UpdateStatus,
  type VersionCheckResult,
} from "@/lib/api";
import { useClient } from "@/providers/ClientProvider";

const POLL_MS = 2_000;
const SHOW_PAST_PROBLEM_FOR_S = 600;
const LISTED_COMMITS = 5;

export function VersionCheckRow({ currentVersion }: { currentVersion?: string }) {
  const { t } = useTranslation();
  const { token } = useClient();
  // A restart replaces the token, so the polling loop must always read the latest one.
  const tokenRef = useRef(token);
  tokenRef.current = token;
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<VersionCheckResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [run, setRun] = useState<UpdateStatus | null>(null);
  const [waiting, setWaiting] = useState(false);
  const running = run?.state === "running";

  // Pick up an update that is still going, or one that just went wrong.
  useEffect(() => {
    let cancelled = false;
    Promise.resolve(fetchUpdateStatus(tokenRef.current))
      .then((response) => {
        const status = response?.status;
        if (cancelled || !status) return;
        const recentProblem =
          status.state !== "succeeded" &&
          Date.now() / 1000 - status.updated_at < SHOW_PAST_PROBLEM_FOR_S;
        if (status.state === "running" || recentProblem) setRun(status);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!running) return;
    let cancelled = false;
    let timer: number;
    const poll = async () => {
      try {
        const { status } = await fetchUpdateStatus(tokenRef.current);
        if (cancelled) return;
        setWaiting(false);
        if (status) setRun(status);
      } catch {
        // The gateway is restarting; keep asking until it is back.
        if (!cancelled) setWaiting(true);
      }
      if (!cancelled) timer = window.setTimeout(poll, POLL_MS);
    };
    timer = window.setTimeout(poll, POLL_MS);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [running]);

  const handleCheck = async () => {
    setChecking(true);
    setResult(null);
    setRun(null);
    setError(null);
    try {
      setResult(await checkVersion(tokenRef.current));
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const handleUpdate = async () => {
    setStarting(true);
    setError(null);
    try {
      const { status } = await startUpdate(tokenRef.current);
      if (status) setRun(status);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setStarting(false);
    }
  };

  const checkout = result?.checkout;
  const release = result?.updateAvailable;
  const upToDate = result && !release && !checkout?.available;
  const pending = !run && checkout?.available ? checkout : null;
  const hidden = pending ? pending.commit_count - LISTED_COMMITS : 0;

  return (
    <div className="px-4 py-3.5 sm:px-5">
      <div className="flex min-h-[34px] flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          <div className="text-[14px] font-medium leading-5 text-foreground">
            {t("settings.about.version", { defaultValue: "Version" })}
          </div>
          <div className="mt-0.5 text-[12px] leading-5 text-muted-foreground">
            {currentVersion ? `v${currentVersion}` : "nanobot"}
            {checkout
              ? ` · ${run?.state === "succeeded" ? checkout.latest : checkout.current}`
              : null}
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-2">
          <Button
            size="sm"
            variant="outline"
            onClick={() => void handleCheck()}
            disabled={checking || starting || running}
            className="rounded-full"
          >
            {checking ? (
              <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden />
            ) : (
              <ArrowUpCircle className="mr-1.5 h-3.5 w-3.5" aria-hidden />
            )}
            {checking
              ? t("settings.about.checking", { defaultValue: "Checking..." })
              : t("settings.about.checkForUpdates", { defaultValue: "Check for updates" })}
          </Button>
          {upToDate && !run ? (
            <span className="inline-flex items-center gap-1.5 text-[12px] text-emerald-600 dark:text-emerald-300">
              <Check className="h-3 w-3" aria-hidden />
              {t("settings.about.upToDate", { defaultValue: "You're up to date" })}
            </span>
          ) : null}
          {release ? (
            <span className="inline-flex items-center gap-1.5 text-[12px] text-blue-600 dark:text-blue-300">
              <ArrowUpCircle className="h-3 w-3" aria-hidden />
              {t("settings.about.updateAvailable", {
                defaultValue: "Update available v{{version}}",
                version: release.latestVersion,
              })}
              {release.pypiUrl ? (
                <a
                  href={release.pypiUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-0.5 underline-offset-2 hover:underline"
                >
                  PyPI
                  <ExternalLink className="h-2.5 w-2.5" aria-hidden />
                </a>
              ) : null}
            </span>
          ) : null}
        </div>
      </div>

      {pending ? (
        <div className="mt-3 rounded-[12px] bg-muted/60 p-3">
          <div className="text-[13px] font-medium text-foreground">
            {t("settings.about.newChanges", { total: pending.commit_count })}
          </div>
          <ul className="mt-1.5 list-disc space-y-0.5 pl-4 text-[12px] leading-5 text-muted-foreground">
            {pending.commits.slice(0, LISTED_COMMITS).map((subject, index) => (
              <li key={index} className="break-words">
                {subject}
              </li>
            ))}
          </ul>
          {hidden > 0 ? (
            <div className="mt-0.5 pl-4 text-[12px] text-muted-foreground">
              {t("settings.about.moreChanges", { total: hidden })}
            </div>
          ) : null}
          {pending.blocker ? (
            <p className="mt-2 text-[12px] leading-5 text-destructive">
              {t(`settings.about.blocker.${pending.blocker}`)}
            </p>
          ) : (
            <div className="mt-2.5 flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
              <p className="text-[12px] leading-5 text-muted-foreground">
                {t("settings.about.updateHint")}
              </p>
              <Button
                size="sm"
                onClick={() => void handleUpdate()}
                disabled={starting}
                className="shrink-0 rounded-full"
              >
                {starting ? (
                  <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" aria-hidden />
                ) : null}
                {t("settings.about.updateNow")}
              </Button>
            </div>
          )}
        </div>
      ) : null}

      {run ? (
        <div role="status" className="mt-3 rounded-[12px] bg-muted/60 p-3">
          {run.state === "running" ? (
            <div className="flex items-center gap-2 text-[13px] text-foreground">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden />
              {waiting
                ? t("settings.about.updateWaiting")
                : t(`settings.about.updateStep.${run.step}`, { name: run.gateway ?? "" })}
            </div>
          ) : (
            <>
              <div
                className={`flex items-center gap-2 text-[13px] font-medium ${
                  run.state === "succeeded"
                    ? "text-emerald-600 dark:text-emerald-300"
                    : "text-destructive"
                }`}
              >
                {run.state === "succeeded" ? (
                  <Check className="h-3.5 w-3.5 shrink-0" aria-hidden />
                ) : (
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0" aria-hidden />
                )}
                {t(`settings.about.updateResult.${run.state}`)}
              </div>
              {run.message ? (
                <p className="mt-1 break-words text-[12px] leading-5 text-muted-foreground">
                  {run.message}
                </p>
              ) : null}
              {run.state === "succeeded" ? (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => window.location.reload()}
                  className="mt-2 rounded-full"
                >
                  {t("settings.about.reloadPage")}
                </Button>
              ) : null}
            </>
          )}
        </div>
      ) : null}

      {error ? <p className="mt-2 break-words text-[12px] text-destructive">{error}</p> : null}
    </div>
  );
}
