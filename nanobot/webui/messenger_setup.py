"""Verify messenger credentials with the service before enabling the channel."""

from __future__ import annotations

import http.client
import json
import re
from contextlib import closing

from nanobot.optional_features import OptionalFeatureError

_FIELDS = {"telegram": {"token"}, "discord": {"token"}, "slack": {"botToken", "appToken"}}


def _check(host: str, path: str, authorization: str | None = None) -> dict:
    # Telegram includes its token in the required path. Do not log the request,
    # follow redirects, or return a provider response containing credentials.
    try:
        headers = {"Authorization": authorization} if authorization else {}
        if host == "slack.com":
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        with closing(http.client.HTTPSConnection(host, timeout=8)) as client:
            client.request("GET" if host == "discord.com" else "POST", path, headers=headers)
            response = client.getresponse()
            if response.status == 200:
                data = json.loads(response.read(65536))
                if isinstance(data, dict):
                    return data
    except (OSError, http.client.HTTPException, ValueError):
        pass
    raise OptionalFeatureError("Could not verify the messenger credentials. Check the tokens and connection.")


def verified_credentials(channel: str, raw: str) -> dict[str, str]:
    try:
        values = json.loads(raw)
    except ValueError:
        values = None
    if (
        channel not in _FIELDS
        or not isinstance(values, dict)
        or set(values) != _FIELDS[channel]
        or not all(
            isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,512}", value)
            for value in values.values()
        )
    ):
        raise OptionalFeatureError("Invalid messenger credentials")
    if channel == "telegram":
        valid = _check("api.telegram.org", f"/bot{values['token']}/getMe").get("ok")
    elif channel == "discord":
        valid = _check("discord.com", "/api/v10/users/@me", f"Bot {values['token']}").get("bot")
    else:
        identity = _check("slack.com", "/api/auth.test", f"Bearer {values['botToken']}")
        valid = (
            identity.get("ok") is True
            and bool(identity.get("bot_id"))
            and _check(
                "slack.com", "/api/apps.connections.open", f"Bearer {values['appToken']}"
            ).get("ok") is True
        )
    if valid is not True:
        raise OptionalFeatureError("Messenger rejected the credentials. Check the tokens and retry.")
    return values
