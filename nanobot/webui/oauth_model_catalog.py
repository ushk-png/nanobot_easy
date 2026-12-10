"""Model lists of the sign-in (OAuth) providers whose backends publish one.

Read-only metadata requests made with the stored login. Tokens and raw responses
are never returned or logged.
"""

from __future__ import annotations

from typing import Any

import httpx

CATALOG_PROVIDERS = frozenset({"openai_codex", "xai_grok"})

_CODEX_MODELS_URL = "https://chatgpt.com/backend-api/codex/models"
# The backend requires a client version; this value returned the current models.
_CODEX_CLIENT_VERSION = "1.0.0"
# "ultra" is a Codex CLI mode rather than a request effort nanobot can send.
_UNSENDABLE_EFFORTS = frozenset({"ultra"})


def _get(url: str, headers: dict[str, str], proxy: str | None, **params: str) -> Any:
    options: dict[str, Any] = {"timeout": 10.0, "follow_redirects": False}
    if proxy:
        options.update(proxy=proxy, trust_env=False)
    with httpx.Client(**options) as client:
        response = client.get(url, headers=headers, params=params or None)
    response.raise_for_status()
    return response.json()


def _rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        payload = payload.get("models") or payload.get("data")
    return [row for row in payload if isinstance(row, dict)] if isinstance(payload, list) else []


def _entry(model_id: str, context_window: Any, efforts: Any, value_key: str) -> dict[str, Any]:
    names = [
        item.get(value_key) if isinstance(item, dict) else item
        for item in (efforts if isinstance(efforts, list) else [])
    ]
    entry: dict[str, Any] = {"id": model_id}
    if isinstance(context_window, int) and context_window > 0:
        entry["context_window"] = context_window
    supported = [
        name for name in names if isinstance(name, str) and name not in _UNSENDABLE_EFFORTS
    ]
    if supported:
        entry["reasoning_efforts"] = supported
    return entry


def _codex_models(proxy: str | None) -> list[dict[str, Any]]:
    from oauth_cli_kit import get_token

    from nanobot.providers.openai_codex_provider import _build_headers

    token = get_token()
    headers = {**_build_headers(token.account_id, token.access), "accept": "application/json"}
    payload = _get(_CODEX_MODELS_URL, headers, proxy, client_version=_CODEX_CLIENT_VERSION)
    return [
        _entry(
            f"openai-codex/{row['slug']}",
            row.get("context_window"),
            row.get("supported_reasoning_levels"),
            "effort",
        )
        for row in _rows(payload)
        if isinstance(row.get("slug"), str) and row.get("visibility") != "hide"
    ]


def _xai_models(proxy: str | None) -> list[dict[str, Any]]:
    from nanobot.providers import xai_grok_provider as grok
    from nanobot.providers.xai_oauth import get_xai_oauth_token

    token = get_xai_oauth_token(proxy=proxy)
    payload = _get(grok.DEFAULT_XAI_GROK_MODELS_URL, grok._build_model_headers(token), proxy)
    return [
        _entry(
            f"xai-grok/{row['id']}",
            row.get("context_window"),
            row.get("reasoning_efforts"),
            "value",
        )
        for row in _rows(payload)
        if isinstance(row.get("id"), str)
    ]


def fetch_oauth_models(provider: str, proxy: str | None = None) -> list[dict[str, Any]]:
    """Models of a sign-in provider in ``CATALOG_PROVIDERS``; raises when unavailable."""
    return _codex_models(proxy) if provider == "openai_codex" else _xai_models(proxy)
