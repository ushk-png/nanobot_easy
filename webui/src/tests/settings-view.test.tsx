import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AgentManagementSettings } from "@/components/settings/AgentManagementSettings";
import {
  normalizeContextWindowTokens,
  type SettingsSectionKey,
} from "@/components/settings/settings-helpers";

import { SettingsView } from "@/components/settings/SettingsView";
import { ClientProvider } from "@/providers/ClientProvider";
import type { SettingsPayload } from "@/lib/types";

function jsonResponse(body: unknown): Response {
  return {
    ok: true,
    status: 200,
    json: async () => body,
  } as Response;
}

function settingsPayload(): SettingsPayload {
  return {
    agent: {
      model: "openai/gpt-4o",
      provider: "auto",
      resolved_provider: "openai",
      has_api_key: true,
      model_preset: "default",
      max_tokens: 8192,
      context_window_tokens: 200000,
      temperature: 0.1,
      reasoning_effort: null,
      timezone: "UTC",
      bot_name: "nanobot",
      bot_icon: "nb",
      tool_hint_max_length: 40,
    },
    model_presets: [{
      name: "default",
      label: "Default",
      active: true,
      is_default: true,
      model: "openai/gpt-4o",
      provider: "auto",
      max_tokens: 8192,
      context_window_tokens: 200000,
      temperature: 0.1,
      reasoning_effort: null,
    }],
    providers: [],
    web_search: {
      provider: "duckduckgo",
      api_key_hint: null,
      base_url: null,
      max_results: 5,
      timeout: 30,
      providers: [{ name: "duckduckgo", label: "DuckDuckGo", credential: "none" }],
    },
    web: {
      enable: true,
      proxy: null,
      user_agent: null,
      search: { max_results: 5, timeout: 30 },
      fetch: { use_jina_reader: true },
    },
    image_generation: {
      enabled: false,
      provider: "openrouter",
      provider_configured: false,
      model: "openai/gpt-5.4-image-2",
      default_aspect_ratio: "1:1",
      default_image_size: "1K",
      max_images_per_turn: 4,
      save_dir: "generated",
      providers: [],
    },
    runtime: {
      config_path: "/tmp/config.json",
      workspace_path: "/tmp/workspace",
      gateway_host: "127.0.0.1",
      gateway_port: 18790,
      heartbeat: {
        enabled: true,
        interval_s: 1800,
        keep_recent_messages: 8,
      },
      dream: {
        schedule: "every 2h",
      },
      unified_session: false,
    },
    advanced: {
      restrict_to_workspace: false,
      webui_allow_local_service_access: true,
      webui_default_access_mode: "default",
      private_service_protection_enabled: true,
      ssrf_whitelist_count: 0,
      mcp_server_count: 0,
      exec_enabled: true,
      exec_sandbox: null,
      exec_path_prepend_set: false,
      exec_path_append_set: false,
    },
    student_mode: {
      mode: "general",
      coach_name: "담임 선생님",
      review_teacher_name: "AGENT_A 선생님",
      study_log_path: "study_log.jsonl",
      review_queue_path: "review_queue.jsonl",
      daily_review_cron_name: "student-mode-daily-review",
    },
    agent_tools: {
      web_enabled: true,
      file_enabled: true,
      exec_enabled: false,
      cli_apps_enabled: false,
      image_generation_enabled: false,
    },
    requires_restart: false,
  };
}

function autoDynamicProviderPayload(
  options: {
    configured: boolean;
    hasApiKey: boolean;
    apiBase: string | null;
    apiKeyHint: string | null;
  },
): SettingsPayload {
  const base = settingsPayload();
  return {
    ...base,
    agent: {
      ...base.agent,
      model: "companyProxy/gpt-4o",
      provider: "companyProxy",
      resolved_provider: "companyProxy",
      has_api_key: options.hasApiKey,
    },
    model_presets: [
      {
        ...base.model_presets[0],
        model: "companyProxy/gpt-4o",
        provider: "auto",
      },
    ],
    providers: [
      {
        name: "companyProxy",
        label: "Company Proxy",
        configured: options.configured,
        auth_type: "api_key",
        api_key_required: false,
        api_key_hint: options.apiKeyHint,
        api_base: options.apiBase,
        default_api_base: null,
      },
    ],
  };
}

const installedAnyGen = {
  name: "anygen",
  display_name: "AnyGen",
  category: "generation",
  description: "Generate docs, slides, websites and more via AnyGen cloud API",
  requires: "ANYGEN_API_KEY",
  source: "harness",
  entry_point: "cli-anything-anygen",
  install_supported: true,
  installed: true,
  available: true,
  status: "installed",
  logo_url: "https://www.google.com/s2/favicons?domain=anygen.io&sz=64",
  brand_color: "#111827",
  skill_installed: true,
};

function renderSettingsView(
  options: {
    initialSection?: SettingsSectionKey;
    initialSettings?: SettingsPayload;
    showSidebar?: boolean;
    onSettingsChange?: (payload: SettingsPayload) => void;
    onNativeEngineRestart?: () => Promise<string>;
  } = {},
) {
  render(
    <ClientProvider client={{} as never} token="tok">
      <SettingsView
        theme="light"
        initialSection={options.initialSection ?? "apps"}
        initialSettings={options.initialSettings}
        showSidebar={options.showSidebar}
        onToggleTheme={() => {}}
        onBackToChat={() => {}}
        onModelNameChange={() => {}}
        onSettingsChange={options.onSettingsChange}
        onNativeEngineRestart={options.onNativeEngineRestart}
      />
    </ClientProvider>,
  );
}

describe("SettingsView Apps catalog", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("does not show the Settings kicker on the standalone Automations surface", async () => {
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(settingsPayload());
      if (url === "/api/webui/automations") return jsonResponse({ jobs: [] });
      return jsonResponse({});
    }));

    renderSettingsView({
      initialSection: "automations",
      initialSettings: settingsPayload(),
      showSidebar: false,
    });

    expect(screen.getByRole("heading", { name: "Automations" })).toBeInTheDocument();
    expect(await screen.findByText("No automations yet.")).toBeInTheDocument();
    expect(screen.queryByText("Settings")).not.toBeInTheDocument();
  });

  it("shows a visible uninstall button for installed CLI apps and calls uninstall", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") {
        return jsonResponse(settingsPayload());
      }
      if (url === "/api/settings/cli-apps") {
        return jsonResponse({
          apps: [installedAnyGen],
          installed_count: 1,
          catalog_updated_at: "2026-04-18",
        });
      }
      if (url === "/api/settings/mcp-presets") {
        return jsonResponse({ presets: [], installed_count: 0 });
      }
      if (url === "/api/settings/cli-apps/uninstall?name=anygen") {
        return jsonResponse({
          apps: [{ ...installedAnyGen, installed: false, status: "available" }],
          installed_count: 0,
          catalog_updated_at: "2026-04-18",
          last_action: {
            ok: true,
            message: "Uninstalled CLI for AnyGen.",
            still_available: false,
          },
        });
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView();

    expect(await screen.findByRole("heading", { name: "Connections" })).toBeInTheDocument();
    expect(await screen.findByText("AnyGen")).toBeInTheDocument();
    const uninstall = screen.getByRole("button", { name: "Uninstall CLI" });

    fireEvent.click(uninstall);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/cli-apps/uninstall?name=anygen",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
    expect(await screen.findByText("Uninstalled CLI for AnyGen.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Dismiss" }));

    expect(screen.queryByText("Uninstalled CLI for AnyGen.")).not.toBeInTheDocument();
  });

  it("shows nanobot optional features and enables one", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(settingsPayload());
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (url === "/api/settings/nanobot-features") {
        return jsonResponse({
          features: [{
            name: "matrix",
            display_name: "Matrix",
            type: "channel",
            enabled: false,
            installed: false,
            ready: false,
            status: "missing_dependency",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 0,
        });
      }
      if (url === "/api/settings/nanobot-features/enable?name=matrix") {
        return jsonResponse({
          features: [{
            name: "matrix",
            display_name: "Matrix",
            type: "channel",
            enabled: true,
            installed: true,
            ready: true,
            status: "enabled",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 1,
          last_action: { ok: true, message: "Enabled channel 'matrix'", enabled: true },
        });
      }
      if (url === "/api/settings/nanobot-features/disable?name=matrix") {
        return jsonResponse({
          features: [{
            name: "matrix",
            display_name: "Matrix",
            type: "channel",
            enabled: false,
            installed: true,
            ready: false,
            status: "not_enabled",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 0,
          requires_restart: true,
          last_action: { ok: true, message: "Disabled channel 'matrix'", enabled: false },
        });
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView();

    expect(await screen.findByText("Matrix")).toBeInTheDocument();
    expect(screen.queryByText(/Enabling Nanobot features may install Python packages/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Install support" }));
    expect(screen.getByRole("dialog", { name: "Install support for Matrix?" })).toBeInTheDocument();
    expect(screen.getByText("nanobot will add what Matrix needs, then turn it on. Continue?")).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalledWith(
      "/api/settings/nanobot-features/enable?name=matrix",
      expect.anything(),
    );
    fireEvent.click(screen.getByRole("button", { name: "Install and enable" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/nanobot-features/enable?name=matrix",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
    expect(await screen.findByText("Enabled channel 'matrix'")).toBeInTheDocument();
    expect(screen.getByText("Restart nanobot to apply updated apps and features.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Disable" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/nanobot-features/disable?name=matrix",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
    expect(await screen.findByText("Disabled channel 'matrix'")).toBeInTheDocument();
  });

  it("shows enabled nanobot channels with missing support as enabled", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(settingsPayload());
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (url === "/api/settings/nanobot-features") {
        return jsonResponse({
          features: [{
            name: "matrix",
            display_name: "Matrix",
            type: "channel",
            enabled: true,
            installed: false,
            ready: false,
            status: "missing_dependency",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 1,
        });
      }
      if (url === "/api/settings/nanobot-features/enable?name=matrix") {
        return jsonResponse({
          features: [{
            name: "matrix",
            display_name: "Matrix",
            type: "channel",
            enabled: true,
            installed: true,
            ready: true,
            status: "enabled",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 1,
          last_action: { ok: true, message: "Enabled channel 'matrix'", enabled: true },
        });
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView();

    expect(await screen.findByText("Matrix")).toBeInTheDocument();
    expect(screen.getByText("1 Plugin · 0 CLI · 0 MCP")).toBeInTheDocument();
    expect(screen.getByText("Support missing")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Install support" }));
    fireEvent.click(screen.getByRole("button", { name: "Install and enable" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/nanobot-features/enable?name=matrix",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
  });

  it("does not offer to disable the websocket channel", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(settingsPayload());
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (url === "/api/settings/nanobot-features") {
        return jsonResponse({
          features: [{
            name: "websocket",
            display_name: "Websocket",
            type: "channel",
            enabled: true,
            installed: true,
            ready: true,
            status: "enabled",
            install_supported: true,
            requires_restart: true,
          }],
          enabled_count: 1,
        });
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView();

    expect(await screen.findByText("Websocket")).toBeInTheDocument();
    expect(screen.getByText("Required for WebUI")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Disable" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Required for WebUI" })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalledWith(
      "/api/settings/nanobot-features/disable?name=websocket",
      expect.anything(),
    );
  });

  it("publishes the latest settings payload to the shell", async () => {
    const payload = settingsPayload();
    const onSettingsChange = vi.fn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(payload);
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({ apps: [], installed_count: 0 });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ onSettingsChange });

    await waitFor(() => expect(onSettingsChange).toHaveBeenCalledWith(payload));
  });

  it("does not keep Apps loading while an empty CLI catalog refresh is pending", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(settingsPayload());
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({
            apps: [],
            installed_count: 0,
            catalog_updated_at: null,
            catalog_refresh_pending: true,
          });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView();

    expect(await screen.findByText("No apps match this filter.")).toBeInTheDocument();
    expect(screen.queryByText("Loading Apps...")).not.toBeInTheDocument();
  });

  it("opens the messenger catalog directly from the overview", async () => {
    const telegram = {
      name: "telegram", display_name: "Telegram", type: "channel", enabled: true,
      installed: true, ready: true, status: "enabled", install_supported: true, requires_restart: true,
    };
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === "/api/settings") return jsonResponse(settingsPayload());
      if (String(input) === "/api/settings/nanobot-features") return jsonResponse({
        features: [telegram, { ...telegram, name: "websocket", display_name: "Websocket" }], enabled_count: 2,
      });
      return { ok: false, status: 404 } as Response;
    }));
    renderSettingsView({ initialSection: "overview" });
    expect(await screen.findByRole("button", { name: /set up a messenger.*telegram/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /language and appearance/i })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /set up a messenger.*telegram/i }));
    expect(await screen.findByRole("heading", { name: "Telegram" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Websocket" })).not.toBeInTheDocument();
  });

  it("shows token activity on the overview", async () => {
    const payload: SettingsPayload = {
      ...settingsPayload(),
      usage: {
        days: [
          {
            date: "2026-06-03",
            prompt_tokens: 1200,
            completion_tokens: 300,
            cached_tokens: 500,
            total_tokens: 1500,
            requests: 2,
          },
        ],
        total_tokens: 1500,
        total_tokens_30d: 1500,
        total_tokens_365d: 1500,
        peak_day_tokens: 1500,
        current_streak_days: 1,
        longest_streak_days: 1,
        active_days_30d: 1,
        requests_30d: 2,
        updated_at: "2026-06-03T00:00:00Z",
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(payload);
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({ apps: [], installed_count: 0 });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "overview" });

    expect(await screen.findByLabelText("Token activity")).toBeInTheDocument();
    expect(screen.getByText("Token Usage")).toBeInTheDocument();
    expect(screen.queryByText("Token activity")).not.toBeInTheDocument();
    expect(screen.queryByText("Total tokens")).not.toBeInTheDocument();
    expect(screen.queryByText("Peak tokens")).not.toBeInTheDocument();
  });

  it("aligns token activity days with the configured timezone", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-02T18:00:00Z"));
    const basePayload = settingsPayload();
    const payload: SettingsPayload = {
      ...basePayload,
      agent: {
        ...basePayload.agent,
        timezone: "Asia/Shanghai",
      },
      usage: {
        days: [
          {
            date: "2026-06-03",
            prompt_tokens: 1200,
            completion_tokens: 300,
            cached_tokens: 500,
            total_tokens: 1500,
            requests: 2,
          },
        ],
        total_tokens: 1500,
        total_tokens_30d: 1500,
        total_tokens_365d: 1500,
        peak_day_tokens: 1500,
        current_streak_days: 1,
        longest_streak_days: 1,
        active_days_30d: 1,
        requests_30d: 2,
        updated_at: "2026-06-03T00:00:00Z",
      },
    };
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));

    renderSettingsView({ initialSection: "overview", initialSettings: payload });

    expect(screen.getByLabelText("2026-06-03: 1.5K tokens, 2 requests")).toBeInTheDocument();
  });

  it("shows context window options in model settings", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(settingsPayload());
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({ apps: [], installed_count: 0 });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Advanced" }));
    expect(screen.getByRole("button", { name: "64K" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "200K" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "256K" })).toBeInTheDocument();
  });

  it("uses the resolved provider row for auto dynamic providers without api keys", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));

    renderSettingsView({
      initialSection: "models",
      initialSettings: autoDynamicProviderPayload({
        configured: true,
        hasApiKey: false,
        apiBase: "https://proxy.example.test/v1",
        apiKeyHint: null,
      }),
    });

    const inUse = await screen.findByRole("region", { name: "In use now" });
    expect(inUse).toHaveTextContent("companyProxy/gpt-4o");
    expect(inUse).toHaveTextContent("Company Proxy");
    expect(inUse).not.toHaveTextContent("Not configured");
  });

  it("does not treat auto dynamic provider api keys as configured without apiBase", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));

    renderSettingsView({
      initialSection: "models",
      initialSettings: autoDynamicProviderPayload({
        configured: false,
        hasApiKey: true,
        apiBase: null,
        apiKeyHint: "sk-...",
      }),
    });

    const inUse = await screen.findByRole("region", { name: "In use now" });
    expect(inUse).toHaveTextContent("Not configured");
    expect(inUse).toHaveTextContent("companyProxy/gpt-4o");
    expect(inUse).toHaveTextContent("Company Proxy");
  });

  it("marks the current model as unconfigured when its provider needs setup", async () => {
    const payload: SettingsPayload = {
      ...settingsPayload(),
      agent: {
        ...settingsPayload().agent,
        model: "openai-codex/gpt-5.1-codex",
        provider: "openai_codex",
        resolved_provider: "openai_codex",
        has_api_key: false,
      },
      model_presets: [
        {
          ...settingsPayload().model_presets[0],
          model: "openai-codex/gpt-5.1-codex",
          provider: "openai_codex",
        },
      ],
      providers: [
        {
          name: "openai_codex",
          label: "OpenAI Codex",
          configured: false,
          auth_type: "oauth",
          api_key_required: false,
          api_key_hint: null,
          api_base: null,
          default_api_base: null,
          oauth_account: null,
          oauth_expires_at: null,
          oauth_login_supported: true,
        },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(payload);
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({ apps: [], installed_count: 0 });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "models" });

    const inUse = await screen.findByRole("region", { name: "In use now" });
    expect(inUse).toHaveTextContent("Not configured");
    expect(inUse).toHaveTextContent("openai-codex/gpt-5.1-codex");
    expect(inUse).toHaveTextContent("OpenAI Codex");
    expect(await screen.findByRole("button", { name: "Sign in" })).toBeInTheDocument();
  });

  it("completes the two-step xAI Grok sign-in from the settings dialog", async () => {
    const provider = (configured: boolean) => ({
      name: "xai_grok",
      label: "xAI Grok",
      configured,
      auth_type: "oauth" as const,
      api_key_required: false,
      api_key_hint: null,
      api_base: null,
      default_api_base: null,
      oauth_account: configured ? "me@example.com" : null,
      oauth_expires_at: null,
      oauth_login_supported: true,
      oauth_login_mode: "authorization_url" as const,
      oauth_default_model: "xai-grok/grok-4.5",
    });
    const payload = (configured: boolean): SettingsPayload => ({
      ...settingsPayload(),
      agent: {
        ...settingsPayload().agent,
        model: "xai-grok/grok-4.5",
        provider: "xai_grok",
        resolved_provider: "xai_grok",
        has_api_key: false,
      },
      model_presets: [
        {
          ...settingsPayload().model_presets[0],
          model: "xai-grok/grok-4.5",
          provider: "xai_grok",
        },
      ],
      providers: [provider(configured)],
    });
    const completions: Array<string | undefined> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(payload(false));
        if (url === "/api/settings/cli-apps") {
          return jsonResponse({ apps: [], installed_count: 0 });
        }
        if (url === "/api/settings/mcp-presets") {
          return jsonResponse({ presets: [], installed_count: 0 });
        }
        if (url === "/api/settings/provider/oauth-login?provider=xai_grok") {
          return jsonResponse({
            status: "authorization_required",
            provider: "xai_grok",
            flow_id: "flow-1",
            authorization_url: "https://auth.x.ai/oauth2/auth?state=abc",
            expires_in: 600,
          });
        }
        if (url === "/api/settings/provider/oauth-login/complete?provider=xai_grok&flow_id=flow-1") {
          const code = (init?.headers as Record<string, string> | undefined)?.[
            "X-Nanobot-OAuth-Code"
          ];
          completions.push(code);
          return code
            ? jsonResponse(payload(true))
            : jsonResponse({ status: "pending", provider: "xai_grok", flow_id: "flow-1" });
        }
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );
    const popup = { closed: false, close: vi.fn(), location: { href: "" } };
    const open = vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);

    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Sign in" }));

    const link = await screen.findByRole("link", { name: /sign-in page/i });
    expect(link).toHaveAttribute("href", "https://auth.x.ai/oauth2/auth?state=abc");
    expect(open).toHaveBeenCalledWith("about:blank", "_blank");
    expect(popup.location.href).toBe("https://auth.x.ai/oauth2/auth?state=abc");

    fireEvent.change(screen.getByLabelText(/authorization code/i), {
      target: { value: "pasted-code" },
    });
    fireEvent.click(screen.getByRole("button", { name: /finish sign-in/i }));

    await waitFor(() => expect(completions).toContain("pasted-code"));
    await waitFor(() =>
      expect(screen.queryByTestId("provider-oauth-dialog")).not.toBeInTheDocument(),
    );
    open.mockRestore();
  });

  const providerRow = (name: string, label: string, extra: Record<string, unknown> = {}) => ({
    name,
    label,
    configured: true,
    auth_type: "api_key" as const,
    api_key_required: true,
    api_key_hint: null,
    api_base: null,
    default_api_base: null,
    ...extra,
  });
  const oauthRow = (name: string, label: string, configured: boolean) =>
    providerRow(name, label, {
      configured,
      auth_type: "oauth" as const,
      api_key_required: false,
      oauth_account: null,
      oauth_expires_at: null,
      oauth_login_supported: true,
    });
  /** Codex in use through a named configuration, DeepSeek configured, Copilot signed out. */
  const switcherPayload = (): SettingsPayload => {
    const base = settingsPayload();
    const preset = (name: string, model: string, provider: string) => ({
      ...base.model_presets[0],
      name,
      label: name,
      is_default: false,
      model,
      provider,
    });
    return {
      ...base,
      agent: {
        ...base.agent,
        model: "openai/gpt-sol",
        provider: "openai_codex",
        resolved_provider: "openai_codex",
        model_preset: "sol",
      },
      model_presets: [
        base.model_presets[0],
        preset("sol", "openai/gpt-sol", "openai_codex"),
        preset("terra", "openai/gpt-terra", "openai_codex"),
      ],
      recent_models: [
        { provider: "openai_codex", model: "openai/gpt-terra" },
        { provider: "github_copilot", model: "copilot-model" },
      ],
      providers: [
        oauthRow("openai_codex", "OpenAI Codex", true),
        providerRow("deepseek", "DeepSeek"),
        oauthRow("github_copilot", "GitHub Copilot", false),
      ],
    };
  };
  const switcherFetch = (payload: SettingsPayload) => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") {
        return jsonResponse({ presets: [], installed_count: 0 });
      }
      if (url === "/api/settings/provider-models?provider=deepseek") {
        return jsonResponse({
          provider: "deepseek",
          label: "DeepSeek",
          status: "available",
          catalog_kind: "official",
          models: [{ id: "deepseek-reasoner", owned_by: "deepseek", context_window: 65536 }],
          model_count: 1,
          fetched_at: 1,
        });
      }
      if (url === "/api/settings/provider-models?provider=openai_codex") {
        return jsonResponse({
          provider: "openai_codex",
          label: "OpenAI Codex",
          status: "available",
          catalog_kind: "official",
          models: [
            { id: "openai-codex/gpt-sol", reasoning_efforts: ["low", "max"] },
            { id: "openai-codex/gpt-astra" },
          ],
          model_count: 2,
          fetched_at: 1,
        });
      }
      if (url.startsWith("/api/settings")) return jsonResponse(payload);
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  };
  const changeSection = () => screen.findByRole("region", { name: "Change model" });
  const requested = (fetchMock: ReturnType<typeof switcherFetch>, prefix: string) =>
    fetchMock.mock.calls.map(([input]) => String(input)).filter((url) => url.startsWith(prefix));

  it("switches to a recent model by activating its saved configuration", async () => {
    const fetchMock = switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    const recent = await screen.findByRole("radiogroup", { name: "Recently used" });
    expect(within(recent).getByRole("radio", { name: /copilot-model/ })).toBeDisabled();
    fireEvent.click(within(recent).getByRole("radio", { name: /gpt-terra/ }));
    // Picking alone changes nothing; the button applies it.
    expect(requested(fetchMock, "/api/settings/update")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Use this model" }));

    await waitFor(() =>
      expect(requested(fetchMock, "/api/settings/update")).toEqual([
        "/api/settings/update?model_preset=terra",
      ]),
    );
    expect(requested(fetchMock, "/api/settings/model-configurations")).toHaveLength(0);
  });

  it("adds a configuration for a fetched model instead of rewriting the active one", async () => {
    const fetchMock = switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    fireEvent.click(within(await changeSection()).getByRole("button", { name: /^DeepSeek/ }));
    fireEvent.click(await screen.findByRole("radio", { name: /deepseek-reasoner/ }));
    fireEvent.click(screen.getByRole("button", { name: "Use this model" }));

    await waitFor(() =>
      expect(requested(fetchMock, "/api/settings/model-configurations")).toEqual([
        "/api/settings/model-configurations/create?label=deepseek-reasoner&provider=deepseek&model=deepseek-reasoner",
      ]),
    );
    expect(requested(fetchMock, "/api/settings/update")).toHaveLength(0);
  });

  it("merges the Codex catalog with saved models and accepts a typed ID", async () => {
    switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    const change = await changeSection();
    fireEvent.click(within(change).getByRole("button", { name: /^OpenAI Codex/ }));
    const models = screen.getByRole("radiogroup", { name: "OpenAI Codex" });
    await within(models).findByRole("radio", { name: /gpt-astra/ });
    // The saved `openai/gpt-sol` and the catalog's `openai-codex/gpt-sol` are one model.
    expect(within(models).getAllByRole("radio", { name: /gpt-sol/ })).toHaveLength(1);
    expect(within(models).getByRole("radio", { name: /openai\/gpt-sol.*In use/ })).toBeDisabled();

    fireEvent.change(screen.getByPlaceholderText("Search or type model ID"), {
      target: { value: "openai/gpt-new" },
    });
    expect(within(models).getByRole("radio", { name: /gpt-new/ })).toBeEnabled();

    // Signed-out providers are only offered for setup, not as model sources.
    expect(within(change).queryByRole("button", { name: /GitHub Copilot/ })).not.toBeInTheDocument();
  });

  it("saves context window and a catalog reasoning effort of the model in use", async () => {
    const fetchMock = switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Advanced" }));
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "256K" }));
    fireEvent.click(await screen.findByRole("button", { name: "max" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(requested(fetchMock, "/api/settings/model-configurations")).toEqual([
        "/api/settings/model-configurations/update?name=sol&context_window_tokens=262144&reasoning_effort=max",
      ]),
    );
  });

  it("offers local-model context windows and saves one the old four did not include", async () => {
    const fetchMock = switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Advanced" }));
    for (const label of ["8K", "32K", "64K", "128K", "200K", "256K", "500K"]) {
      expect(screen.getByRole("button", { name: label })).toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole("button", { name: "128K" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(requested(fetchMock, "/api/settings/model-configurations")).toEqual([
        "/api/settings/model-configurations/update?name=sol&context_window_tokens=131072",
      ]),
    );
  });

  it("shows a saved context window that is not one of the presets as the selected value", async () => {
    const payload = switcherPayload();
    payload.agent.context_window_tokens = 16384;
    switcherFetch(payload);
    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Advanced" }));
    expect(screen.getByRole("button", { name: "16,384" })).toHaveAttribute("aria-pressed", "true");
    for (const label of ["8K", "32K", "64K", "128K", "200K", "256K", "500K"]) {
      expect(screen.getByRole("button", { name: label })).toHaveAttribute("aria-pressed", "false");
    }
    // Nothing changed yet, so there is nothing to save.
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
  });

  it("keeps a context window from config.json instead of replacing it", () => {
    expect(normalizeContextWindowTokens(16384)).toBe(16384);
    expect(normalizeContextWindowTokens(8192)).toBe(8192);
    expect(normalizeContextWindowTokens(2_000_000)).toBe(2_000_000);
    expect(normalizeContextWindowTokens(0)).toBe(200_000);
    expect(normalizeContextWindowTokens(null)).toBe(200_000);
    expect(normalizeContextWindowTokens(undefined)).toBe(200_000);
  });

  it("deletes a saved model only after confirming, never the one in use", async () => {
    const fetchMock = switcherFetch(switcherPayload());
    renderSettingsView({ initialSection: "models" });

    fireEvent.click(await screen.findByRole("button", { name: "Advanced" }));
    expect(screen.queryByRole("button", { name: "Delete: sol" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete: terra" }));
    expect(requested(fetchMock, "/api/settings/model-configurations")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Confirm delete: terra" }));

    await waitFor(() =>
      expect(requested(fetchMock, "/api/settings/model-configurations")).toEqual([
        "/api/settings/model-configurations/delete?name=terra",
      ]),
    );
  });

  it("hides the student mode picker when general mode is active", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(settingsPayload());
        if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
        if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "advanced" });

    expect(await screen.findByText("Web safety")).toBeInTheDocument();
    expect(screen.queryByText("student_mode.mode")).not.toBeInTheDocument();
    expect(screen.queryByText("Student mode")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "학생" })).not.toBeInTheDocument();
  });

  it("shows only an unsupported warning and reset action for persisted student mode", async () => {
    const payload: SettingsPayload = {
      ...settingsPayload(),
      student_mode: {
        ...settingsPayload().student_mode!,
        mode: "student",
      },
    };
    const generalPayload: SettingsPayload = {
      ...payload,
      student_mode: {
        ...payload.student_mode!,
        mode: "general",
      },
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(payload);
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (url === "/api/settings/student-mode/update?mode=general&coach_name=%EB%8B%B4%EC%9E%84+%EC%84%A0%EC%83%9D%EB%8B%98&review_teacher_name=AGENT_A+%EC%84%A0%EC%83%9D%EB%8B%98&study_log_path=study_log.jsonl&review_queue_path=review_queue.jsonl&daily_review_cron_name=student-mode-daily-review") {
        return jsonResponse(generalPayload);
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView({ initialSection: "advanced" });

    expect(await screen.findByText("Student mode is no longer supported")).toBeInTheDocument();
    expect(screen.getByText("학생 모드는 지원이 중단되었고 도구 제한이 적용되지 않습니다")).toBeInTheDocument();
    expect(screen.queryByText("student_mode.mode")).not.toBeInTheDocument();
    expect(screen.queryByText("coach_name")).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "General로 되돌리기" }));

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/student-mode/update?mode=general&coach_name=%EB%8B%B4%EC%9E%84+%EC%84%A0%EC%83%9D%EB%8B%98&review_teacher_name=AGENT_A+%EC%84%A0%EC%83%9D%EB%8B%98&study_log_path=study_log.jsonl&review_queue_path=review_queue.jsonl&daily_review_cron_name=student-mode-daily-review",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
  });

  it("does not show a locked or approval badge on agent tool toggles", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(settingsPayload());
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "tools" });

    expect(await screen.findByText("Run commands")).toBeInTheDocument();
    expect(screen.queryByText("Needs approval")).not.toBeInTheDocument();
  });

  it("saves network safety without exposing technical SSRF copy", async () => {
    const payload = settingsPayload();
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(payload);
      if (url === "/api/settings/cli-apps") {
        return jsonResponse({ apps: [], installed_count: 0 });
      }
      if (url === "/api/settings/mcp-presets") {
        return jsonResponse({ presets: [], installed_count: 0 });
      }
      if (url === "/api/settings/network-safety/update?webui_allow_local_service_access=false&webui_default_access_mode=default") {
        return jsonResponse({
          ...payload,
          advanced: { ...payload.advanced, webui_allow_local_service_access: false },
          requires_restart: true,
          restart_required_sections: ["runtime"],
        });
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView({ initialSection: "advanced" });

    expect(await screen.findByText("Web safety")).toBeInTheDocument();
    expect(screen.queryByText(/SSRF/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Private Service Protection")).not.toBeInTheDocument();
    expect(screen.getByText("Default access")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restricted" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Default Permission" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Full Access" })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("switch", { name: "Local services" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/network-safety/update?webui_allow_local_service_access=false&webui_default_access_mode=default",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
  });

  it("saves optional-key web search providers without an API key", async () => {
    const payload = {
      ...settingsPayload(),
      web_search: {
        ...settingsPayload().web_search,
        provider: "duckduckgo",
        providers: [
          { name: "duckduckgo", label: "DuckDuckGo", credential: "none" as const },
          { name: "keenable", label: "Keenable", credential: "optional_api_key" as const },
        ],
      },
    };
    const updatedPayload = {
      ...payload,
      web_search: {
        ...payload.web_search,
        provider: "keenable",
      },
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/settings") return jsonResponse(payload);
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (
        url ===
        "/api/settings/web-search/update?provider=keenable&max_results=5&timeout=30&use_jina_reader=true"
      ) {
        return jsonResponse(updatedPayload);
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView({ initialSection: "browser" });

    fireEvent.pointerDown(await screen.findByRole("button", { name: /DuckDuckGo/ }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Keenable" }));
    const saveButton = screen
      .getAllByRole("button", { name: "Save" })
      .find((button) => !(button as HTMLButtonElement).disabled);
    if (!saveButton) throw new Error("enabled Save button was not found");
    fireEvent.click(saveButton);

    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings/web-search/update?provider=keenable&max_results=5&timeout=30&use_jina_reader=true",
        expect.objectContaining({
          headers: { Authorization: "Bearer tok" },
        }),
      ),
    );
  });

  it("uses native host safety copy on the native surface", async () => {
    const payload = {
      ...settingsPayload(),
      surface: "native" as const,
      runtime_surface: "native" as const,
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === "/api/settings") return jsonResponse(payload);
        if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
        if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
        return { ok: false, status: 404, json: async () => ({}) } as Response;
      }),
    );

    renderSettingsView({ initialSection: "advanced" });

    expect(await screen.findByText("App safety")).toBeInTheDocument();
    expect(screen.queryByText("Web safety")).not.toBeInTheDocument();
    expect(screen.getByText("Allow Full Access shell commands to reach services on this Mac.")).toBeInTheDocument();
  });

  it("refreshes settings with a fresh token after native engine restart", async () => {
    const payload = {
      ...settingsPayload(),
      surface: "native" as const,
      runtime_surface: "native" as const,
      runtime_capabilities: {
        can_restart_engine: true,
        can_pick_folder: true,
        can_open_logs: true,
        can_export_diagnostics: true,
      },
    };
    const restartedPayload = {
      ...payload,
      advanced: { ...payload.advanced, webui_allow_local_service_access: false },
      requires_restart: true,
      restart_required_sections: ["runtime"],
    };
    const refreshedPayload = {
      ...restartedPayload,
      requires_restart: false,
      restart_required_sections: [],
    };
    const restartEngine = vi.fn(async () => "fresh-token");
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
      if (url === "/api/settings" && auth === "Bearer fresh-token") {
        return jsonResponse(refreshedPayload);
      }
      if (url === "/api/settings") return jsonResponse(payload);
      if (url === "/api/settings/cli-apps") return jsonResponse({ apps: [], installed_count: 0 });
      if (url === "/api/settings/mcp-presets") return jsonResponse({ presets: [], installed_count: 0 });
      if (url === "/api/settings/network-safety/update?webui_allow_local_service_access=false&webui_default_access_mode=default") {
        return jsonResponse(restartedPayload);
      }
      return { ok: false, status: 404, json: async () => ({}) } as Response;
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSettingsView({
      initialSection: "advanced",
      onNativeEngineRestart: restartEngine,
    });

    expect(await screen.findByText("App safety")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("switch", { name: "Local services" }));
    fireEvent.click(screen.getAllByRole("button", { name: "Save" })[0]);

    await waitFor(() => expect(restartEngine).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/settings",
        expect.objectContaining({
          headers: { Authorization: "Bearer fresh-token" },
        }),
      ),
    );
  });
});


describe("management primitive adoption", () => {
  afterEach(() => vi.unstubAllGlobals());

  it.each<SettingsSectionKey>(["tools", "skills", "apps", "automations", "agent-management"])(
    "uses PageHeader only on the approved %s management surface",
    (initialSection) => {
      // Leave async loads pending: heading rendering must not depend on catalog responses.
      vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
      renderSettingsView({ initialSection, initialSettings: settingsPayload(), showSidebar: false });
      const heading = screen.getByRole("heading", { level: 1 });
      expect(heading.parentElement?.parentElement?.tagName).toBe("HEADER");
      expect(heading).toHaveClass("text-[22px]", "font-semibold");
    },
  );

  it.each<SettingsSectionKey>(["models", "overview", "browser", "advanced"])(
    "preserves the existing heading on %s",
    (initialSection) => {
      vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {})));
      renderSettingsView({ initialSection, initialSettings: settingsPayload(), showSidebar: false });
      const heading = screen.getByRole("heading", { level: 1 });
      expect(heading.closest("header")).toBeNull();
      expect(heading).toHaveClass("font-normal", "text-[24px]");
    },
  );

  it("retains independent accessible agent Edit/Delete actions without nested buttons", async () => {
    const settings = settingsPayload();
    const agent = { name: "Coach", icon: "💡", description: "Study helper", when_to_use: [], when_not_to_use: [], tools: null, skills: [], can_spawn: false };
    settings.agent_profiles = [agent];
    const fetchMock = vi.fn(async () => jsonResponse({ agents: [] }));
    vi.stubGlobal("fetch", fetchMock);
    const { container } = render(<ClientProvider client={{} as never} token="tok"><AgentManagementSettings settings={settings} /></ClientProvider>);
    const edit = screen.getByRole("button", { name: "Edit" });
    const card = edit.parentElement!;
    expect(card.tagName).toBe("DIV");
    expect(card).not.toHaveAttribute("role", "button");
    expect(card).not.toHaveAttribute("aria-pressed");
    expect(container.querySelector("button button")).toBeNull();
    fireEvent.click(edit);
    expect(screen.getByDisplayValue("Coach")).toBeInTheDocument();
    expect(screen.getByDisplayValue("Study helper")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(screen.getByText('Delete "Coach"?')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.getByRole("button", { name: "Edit" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Study helper")).not.toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock).toHaveBeenCalledWith("/api/settings/agents/delete?name=Coach", expect.objectContaining({ credentials: "same-origin" }));
  });
});

describe("custom provider setup", () => {
  const customPayload = (apiBase: string | null): SettingsPayload => ({
    ...settingsPayload(),
    providers: [
      ...settingsPayload().providers,
      {
        name: "custom",
        label: "Custom",
        configured: apiBase !== null,
        auth_type: "api_key",
        api_key_required: false,
        api_key_hint: null,
        api_base: apiBase,
        default_api_base: null,
      },
    ],
  });

  afterEach(() => vi.unstubAllGlobals());

  it("needs a complete address before it can be saved", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>(() => {})));
    renderSettingsView({ initialSection: "models", initialSettings: customPayload(null) });

    fireEvent.click(await screen.findByRole("button", { name: /^Custom/ }));
    const address = screen.getByPlaceholderText("http://192.168.0.10:8000/v1");
    const save = screen.getByRole("button", { name: "Save provider" });
    fireEvent.change(screen.getByPlaceholderText("Only if the server has a key set"), {
      target: { value: "key" },
    });
    expect(save).toBeDisabled();

    fireEvent.change(address, { target: { value: "http://10.145 30.56:30001/v1" } });
    expect(save).toBeDisabled();
    expect(screen.getByText(/Enter the full address without spaces/)).toBeInTheDocument();

    fireEvent.change(address, { target: { value: "http://10.145.30.56:30001/v1" } });
    expect(save).toBeEnabled();
    expect(screen.queryByText(/Enter the full address without spaces/)).not.toBeInTheDocument();
  });

  it("says why a saved server does not work", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) =>
        String(input).includes("provider-models")
          ? Promise.resolve(
              jsonResponse({
                provider: "custom",
                label: "Custom",
                status: "not_configured",
                reason: "unauthorized",
                catalog_kind: "custom",
                models: [],
                model_count: 0,
              }),
            )
          : new Promise<Response>(() => {}),
      ),
    );
    renderSettingsView({
      initialSection: "models",
      initialSettings: customPayload("http://192.168.0.10:8000/v1"),
    });

    const rows = await screen.findAllByRole("button", { name: /^Custom.*192\.168\.0\.10/ });
    fireEvent.click(rows[rows.length - 1]);

    expect(await screen.findByText(/The server refused the API key/)).toBeInTheDocument();
  });
});
