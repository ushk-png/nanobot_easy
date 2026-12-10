import pytest

from nanobot.config.loader import ConfigConflictError, load_config, save_config


def test_stale_config_cannot_overwrite_settings_saved_by_another_editor(tmp_path):
    path = tmp_path / "config.json"
    first = load_config(path)
    other = load_config(path)
    first.agents.defaults.temperature = 0.4
    save_config(first, path)

    other.agents.defaults.max_tokens = 3000
    with pytest.raises(ConfigConflictError, match="Reload settings"):
        save_config(other, path)

    fresh = load_config(path)
    assert fresh.agents.defaults.temperature == 0.4
    fresh.agents.defaults.max_tokens = 3000
    save_config(fresh, path)
    assert load_config(path).agents.defaults.max_tokens == 3000
