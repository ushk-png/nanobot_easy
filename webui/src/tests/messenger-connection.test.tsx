import { fireEvent, render, screen } from "@testing-library/react";
import { expect, it, vi } from "vitest";

import { MessengerConnection } from "@/components/settings/MessengerConnection";
import { ClientProvider } from "@/providers/ClientProvider";
import type { NanobotFeatureInfo } from "@/lib/types";

it("checks the token in the same form and clears it only after saving", async () => {
  const feature = { name: "telegram", display_name: "Telegram", installed: true } as NanobotFeatureInfo;
  const result = { features: [{ ...feature, enabled: true }], requires_restart: true };
  const fetch = vi.spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(new Response("Check the token", { status: 400 }))
    .mockResolvedValueOnce(new Response(JSON.stringify(result), { headers: { "Content-Type": "application/json" } }));
  const onSaved = vi.fn();
  try {
    render(<ClientProvider token="session" client={{} as never}>
      <MessengerConnection feature={feature} onSaved={onSaved} />
    </ClientProvider>);
    const input = screen.getByLabelText("Bot token");
    fireEvent.change(input, { target: { value: "123:example" } });
    const verify = screen.getByRole("button", { name: "Verify and save" });
    fireEvent.click(verify);
    expect(await screen.findByRole("alert")).toHaveTextContent("Check the token");
    expect(input).toHaveValue("123:example");
    expect(onSaved).not.toHaveBeenCalled();
    fireEvent.click(verify);
    expect(await screen.findByRole("status")).toHaveTextContent("Restart");
    expect(input).toHaveValue("");
    expect(onSaved).toHaveBeenCalledWith(result);
    expect(fetch.mock.calls[0][0]).toBe("/api/settings/nanobot-features/enable?name=telegram");
    expect(fetch.mock.calls[0][1]?.headers).toMatchObject({
      "X-Nanobot-Messenger-Credentials": '{"token":"123:example"}',
    });
  } finally {
    fetch.mockRestore();
  }
});
