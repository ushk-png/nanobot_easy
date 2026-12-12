import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { VersionCheckRow } from "@/components/settings/VersionCheckRow";
import * as api from "@/lib/api";

vi.mock("@/providers/ClientProvider", () => ({
  useClient: () => ({ token: "t" }),
}));

const status = (patch: Partial<api.UpdateStatus>): api.UpdateStatus => ({
  state: "running",
  step: "testing",
  gateway: null,
  message: null,
  updated_at: Date.now() / 1000,
  ...patch,
});

const checkout = (blocker: "dirty" | null = null): api.VersionCheckResult => ({
  updateAvailable: null,
  checkout: {
    available: true,
    current: "aaaaaaaaa",
    latest: "bbbbbbbbb",
    commits: ["fix: one thing"],
    commit_count: 1,
    blocker,
  },
});

describe("VersionCheckRow", () => {
  beforeEach(() => {
    vi.spyOn(api, "fetchUpdateStatus").mockResolvedValue({ status: null });
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("updates on click and keeps waiting while the gateway restarts", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.spyOn(api, "checkVersion").mockResolvedValue(checkout());
    const start = vi.spyOn(api, "startUpdate").mockResolvedValue({ status: status({}) });
    render(<VersionCheckRow currentVersion="1.0" />);

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));
    expect(await screen.findByText("fix: one thing")).toBeInTheDocument();

    vi.mocked(api.fetchUpdateStatus)
      .mockRejectedValueOnce(new Error("gateway is down"))
      .mockResolvedValue({ status: status({ state: "succeeded" }) });
    fireEvent.click(screen.getByRole("button", { name: "Update now" }));
    expect(await screen.findByText("Testing the new version separately…")).toBeInTheDocument();
    expect(start).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(2_100);
    expect(await screen.findByText("Waiting for nanobot to come back…")).toBeInTheDocument();
    await vi.advanceTimersByTimeAsync(2_100);
    expect(await screen.findByText("Update complete")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload page" })).toBeInTheDocument();
  });

  it("explains why it cannot update instead of offering the button", async () => {
    vi.spyOn(api, "checkVersion").mockResolvedValue(checkout("dirty"));
    render(<VersionCheckRow />);

    fireEvent.click(screen.getByRole("button", { name: "Check for updates" }));

    expect(await screen.findByText(/uncommitted edits/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Update now" })).not.toBeInTheDocument();
  });

  it("shows a recent rollback when the screen is opened again", async () => {
    vi.mocked(api.fetchUpdateStatus).mockResolvedValue({
      status: status({ state: "rolled_back", message: "testy did not start" }),
    });
    render(<VersionCheckRow />);

    expect(await screen.findByText("testy did not start")).toBeInTheDocument();
  });
});
