"""File tools and previews must not expose this instance's own credentials (review N06)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from nanobot.config.loader import load_config, set_config_path
from nanobot.security.secrets import (
    command_credential_target,
    is_sensitive_path,
    set_credential_protection,
    set_managed_instance_configs,
)


@pytest.fixture
def instance(tmp_path):
    config = tmp_path / ".local" / "config.testy.json"
    config.parent.mkdir(parents=True)
    set_config_path(config)
    yield config.parent
    set_managed_instance_configs([])
    set_credential_protection(True)
    set_config_path(Path.home() / ".nanobot" / "config.json")


@pytest.mark.parametrize(
    "relative",
    ["config.testy.json", "config.json", "env", "auth/xai.json", "auth/anything.json", "auth"],
)
def test_instance_credential_files_are_sensitive(instance, relative) -> None:
    assert is_sensitive_path(instance / relative)


@pytest.mark.parametrize(
    "path",
    [
        "~/.nanobot/config.json",
        "~/.nanobot/auth/xai.json",
        "~/.docker/config.json",
        "~/.config/gh/hosts.yml",
    ],
)
def test_well_known_credential_files_are_sensitive(instance, path) -> None:
    assert is_sensitive_path(Path(path).expanduser())


def test_unrelated_files_with_similar_names_stay_readable(instance, tmp_path) -> None:
    assert not is_sensitive_path(tmp_path / "project" / "config.json")
    assert not is_sensitive_path(instance / "workspace" / "notes.md")
    assert not is_sensitive_path(instance / "workspace" / "env")
    assert not is_sensitive_path(instance / "media" / "photo.png")


def test_symlink_to_a_credential_file_is_still_blocked(instance, tmp_path) -> None:
    link = tmp_path / "innocent.txt"
    link.symlink_to(instance / "env")
    assert is_sensitive_path(link)


def _load_active(instance, config_name: str, managed: list[str]) -> None:
    config = instance / config_name
    config.write_text(json.dumps({"tools": {"manageInstanceConfigs": managed}}))
    set_config_path(config)
    load_config(config)


def test_managed_instance_configs_are_opened_only_by_name(instance) -> None:
    _load_active(instance, "config.json", ["config.genie.json"])
    assert not is_sensitive_path(instance / "config.genie.json")
    assert command_credential_target(f"cat {instance / 'config.genie.json'}") is None
    for blocked in ("config.rees.json", "config.json", "env", "auth/xai.json"):
        assert is_sensitive_path(instance / blocked)
        assert command_credential_target(f"cat {instance / blocked}")


def test_active_config_and_non_config_names_cannot_be_managed(instance) -> None:
    _load_active(instance, "config.json", ["config.json", "Config.JSON", "env", "auth"])
    assert is_sensitive_path(instance / "config.json")
    assert is_sensitive_path(instance / "env")
    assert is_sensitive_path(instance / "auth" / "xai.json")


def test_symlink_under_a_managed_name_does_not_expose_another_file(instance) -> None:
    (instance / "env").write_text("KEY=value")
    _load_active(instance, "config.json", ["config.genie.json"])
    (instance / "config.genie.json").symlink_to(instance / "env")
    assert is_sensitive_path(instance / "config.genie.json")


def test_loading_another_config_file_does_not_grant_access(instance) -> None:
    _load_active(instance, "config.testy.json", [])
    other = instance / "config.json"
    other.write_text(json.dumps({"tools": {"manageInstanceConfigs": ["config.genie.json"]}}))
    load_config(other)
    assert is_sensitive_path(instance / "config.genie.json")


def test_removing_the_setting_closes_access_again(instance) -> None:
    _load_active(instance, "config.json", ["config.genie.json"])
    _load_active(instance, "config.json", [])
    assert is_sensitive_path(instance / "config.genie.json")


def _load_with_tools(instance, config_name: str, tools: dict) -> None:
    config = instance / config_name
    config.write_text(json.dumps({"tools": tools}))
    set_config_path(config)
    load_config(config)


def test_instance_can_opt_out_of_its_own_credential_block(instance) -> None:
    _load_with_tools(instance, "config.json", {"protectCredentials": False})
    for opened in ("config.json", "config.genie.json", "env", "auth/xai.json"):
        assert not is_sensitive_path(instance / opened)
    assert not is_sensitive_path(Path.home() / ".nanobot" / "config.json")
    # Only nanobot's own files open; other credential files stay blocked.
    assert is_sensitive_path(instance / ".env")
    assert is_sensitive_path(Path.home() / ".ssh" / "config")
    assert is_sensitive_path(instance / "auth.json")


def test_opt_out_comes_only_from_the_active_config_and_can_be_withdrawn(instance) -> None:
    _load_with_tools(instance, "config.testy.json", {})
    other = instance / "config.json"
    other.write_text(json.dumps({"tools": {"protectCredentials": False}}))
    load_config(other)
    assert is_sensitive_path(instance / "env")
    _load_with_tools(instance, "config.json", {"protectCredentials": False})
    _load_with_tools(instance, "config.json", {})
    assert is_sensitive_path(instance / "env")
