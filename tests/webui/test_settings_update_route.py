"""Regression for P3-01: /api/settings/update must reach the general settings save.

The self-update handler was added under the same method name and shadowed the
general settings handler, so every save through this route failed with 500.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

from nanobot.config.loader import load_config, save_config
from nanobot.config.schema import Config
from nanobot.webui.settings_routes import WebUISettingsRouter


class _Logger:
    def exception(self, *_args, **_kwargs) -> None:
        pass


@pytest.fixture
def config_path(tmp_path, monkeypatch: pytest.MonkeyPatch):
    path = tmp_path / "config.json"
    config = Config()
    config.agents.defaults.model = "openai/gpt-4o"
    config.agents.defaults.timezone = "UTC"
    config.agents.defaults.tool_hint_max_length = 40
    save_config(config, path)
    monkeypatch.setattr("nanobot.config.loader._current_config_path", path)
    return path


def _router(*, authorized: bool = True) -> WebUISettingsRouter:
    return WebUISettingsRouter(
        bus=SimpleNamespace(),
        logger=_Logger(),
        check_api_token=lambda _request: authorized,
        parse_query=lambda path: {
            key: [value]
            for key, value in (
                pair.split("=", 1) for pair in unquote(path.partition("?")[2]).split("&") if "=" in pair
            )
        },
        json_response=lambda payload: ("json", payload),
        error_response=lambda status, message: ("error", status, message),
        runtime_surface="browser",
        runtime_capabilities={},
    )


def _dispatch(router: WebUISettingsRouter, path: str):
    request = SimpleNamespace(path=path, headers={})
    return asyncio.run(router.dispatch(None, request, path.partition("?")[0]))


def test_settings_update_route_saves_values(config_path) -> None:
    router = _router()

    response = _dispatch(
        router,
        "/api/settings/update?timezone=Asia%2FSeoul&bot_name=Nano&tool_hint_max_length=120",
    )

    assert response[0] == "json", response
    assert response[1]["agent"]["timezone"] == "Asia/Seoul"
    assert response[1]["agent"]["tool_hint_max_length"] == 120
    saved = load_config(config_path)
    assert saved.agents.defaults.timezone == "Asia/Seoul"
    assert saved.agents.defaults.bot_name == "Nano"
    assert saved.agents.defaults.tool_hint_max_length == 120


@pytest.mark.parametrize(
    ("query", "message"),
    [
        ("timezone=Not/AZone", "invalid timezone"),
        ("tool_hint_max_length=5", "tool_hint_max_length must be between 20 and 500"),
        ("tool_hint_max_length=abc", "tool_hint_max_length must be an integer"),
        ("model=", "model is required"),
    ],
)
def test_settings_update_route_still_rejects_invalid_values(config_path, query, message) -> None:
    router = _router()
    before = config_path.read_bytes()

    response = _dispatch(router, f"/api/settings/update?{query}")

    assert response[0] == "error", response
    assert response[1] == 400
    assert response[2] == message
    assert config_path.read_bytes() == before


def test_settings_update_route_still_requires_authorization(config_path) -> None:
    router = _router(authorized=False)
    before = config_path.read_bytes()

    response = _dispatch(router, "/api/settings/update?timezone=Asia%2FSeoul")

    assert response == ("error", 401, "Unauthorized")
    assert config_path.read_bytes() == before


def test_self_update_routes_still_reach_their_own_actions(config_path, monkeypatch) -> None:
    calls: list[str] = []

    def fake(name):
        def action():
            calls.append(name)
            return {"marker": name}

        return action

    monkeypatch.setattr("nanobot.webui.settings_routes.version_payload", fake("version"))
    monkeypatch.setattr("nanobot.webui.settings_routes.update_status", fake("status"))
    monkeypatch.setattr("nanobot.webui.settings_routes.start_update", fake("start"))
    monkeypatch.setattr(
        WebUISettingsRouter, "_allow_feature_package_install", lambda self, _c, _r: True
    )
    router = _router()

    assert _dispatch(router, "/api/settings/version-check") == ("json", {"marker": "version"})
    assert _dispatch(router, "/api/settings/update/status") == ("json", {"marker": "status"})
    assert _dispatch(router, "/api/settings/update/start") == ("json", {"marker": "start"})
    assert calls == ["version", "status", "start"]
