import json

import pytest

from nanobot.optional_features import OptionalFeatureError
from nanobot.webui import messenger_setup


@pytest.mark.parametrize(("channel", "fields", "checks"), [
    ("telegram", {"token": "123:example"}, 1),
    ("discord", {"token": "test.example"}, 1),
    ("slack", {"botToken": "xoxb-example", "appToken": "xapp-example"}, 2),
])
def test_messenger_checks_all_credentials(monkeypatch, channel, fields, checks):
    calls = []

    def check(host, path, authorization=None):
        calls.append(host)
        return {"ok": True, "bot": True, "bot_id": "B123"}

    monkeypatch.setattr(messenger_setup, "_check", check)
    assert messenger_setup.verified_credentials(channel, json.dumps(fields)) == fields
    assert len(calls) == checks


def test_rejected_token_is_not_returned(monkeypatch):
    monkeypatch.setattr(messenger_setup, "_check", lambda *_: {"ok": False})
    with pytest.raises(OptionalFeatureError) as error:
        messenger_setup.verified_credentials("telegram", '{"token":"private-token"}')
    assert "private-token" not in str(error.value)


def test_slack_setup_requires_a_bot_identity(monkeypatch):
    monkeypatch.setattr(messenger_setup, "_check", lambda *_: {"ok": True, "user_id": "U123"})
    with pytest.raises(OptionalFeatureError, match="rejected"):
        messenger_setup.verified_credentials(
            "slack", '{"botToken":"xoxp-user","appToken":"xapp-example"}'
        )


def test_saving_channel_credentials_preserves_access_list(tmp_path, monkeypatch):
    from nanobot import optional_features
    from nanobot.config import loader

    path = tmp_path / "config.json"
    path.write_text(json.dumps({"channels": {"telegram": {"enabled": False, "allowFrom": ["user"]}}}))
    monkeypatch.setattr(loader, "_current_config_path", path)
    monkeypatch.setattr(optional_features, "optional_dependency_groups", lambda: {})
    result = optional_features.enable_optional_feature("telegram", credentials={"token": "example"})
    channel = json.loads(path.read_text())["channels"]["telegram"]
    assert channel["enabled"] and channel["allowFrom"] == ["user"]
    assert channel["token"] == "example"
    assert result["requires_restart"] and "example" not in json.dumps(result)
