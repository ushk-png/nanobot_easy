"""The self-updater against throwaway git repositories; no real gateway is touched."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from nanobot.webui import update_api
from nanobot.webui import update_runner as runner

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the updater is POSIX only")

# Stands in for importing the real package: a commit that adds `broken` fails the preflight.
FAKE_IMPORT_CHECK = (
    "import pathlib, sys; sys.exit((pathlib.Path(sys.argv[1]) / 'broken').exists())"
)
PYPROJECT = '[project]\nname = "x"\ndependencies = ["a"]\n'


def git(path: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip


def commit(path: Path, name: str, content: str, message: str) -> str:
    (path / name).parent.mkdir(parents=True, exist_ok=True)
    (path / name).write_text(content)
    git(path, "add", name)
    git(path, "commit", "-qm", message)
    return git(path, "rev-parse", "HEAD")


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "_IMPORT_CHECK", FAKE_IMPORT_CHECK)
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    commit(origin, "pyproject.toml", PYPROJECT, "start")
    commit(origin, ".gitignore", "nanobot/web/dist/\n", "ignore build")
    root = tmp_path / "install"
    subprocess.run(["git", "clone", "-q", str(origin), str(root)], check=True)
    return origin, root.resolve()


class FakeGateways:
    """Two gateways whose restarts succeed unless told otherwise."""

    def __init__(self, monkeypatch, root: Path, failing: dict[str, int] | None = None):
        self.root = root
        self.failing = dict(failing or {})  # name -> how many restarts of it fail
        self.calls: list[tuple[str, str]] = []
        self.gateways = [
            runner.Gateway("testy", "/c/config.testy.json", "/w/t", 1, 11),
            runner.Gateway("main", "/c/config.json", "/w/m", 2, 22),
        ]
        monkeypatch.setattr(runner, "find_gateways", lambda *a, **k: self.gateways)
        monkeypatch.setattr(runner, "running_processes", lambda *a: [])
        monkeypatch.setattr(runner, "restart_gateway", self.restart)

    def restart(self, root: Path, gateway: runner.Gateway) -> bool:
        self.calls.append((gateway.name, git(self.root, "rev-parse", "HEAD")))
        if self.failing.get(gateway.name, 0) > 0:
            self.failing[gateway.name] -= 1
            return False
        return True


def run(root: Path, **kwargs):
    kwargs.setdefault("restart", True)
    return runner.run_update(root, report=lambda line: None, **kwargs)


def test_inspect_lists_new_commits(repos):
    origin, root = repos
    assert runner.inspect(root)["available"] is False

    commit(origin, "a.txt", "1", "feat: something new")
    info = runner.inspect(root)

    assert info["available"] is True
    assert info["commits"] == ["feat: something new"]
    assert info["blocker"] is None


def test_update_applies_then_restarts_one_at_a_time(repos, monkeypatch):
    origin, root = repos
    latest = commit(origin, "a.txt", "1", "new")
    fake = FakeGateways(monkeypatch, root)

    result = run(root)

    assert result["state"] == "succeeded"
    assert fake.calls == [("testy", latest), ("main", latest)]
    assert result["restarted"] == ["testy", "main"]
    assert runner.read_status(root)["state"] == "succeeded"
    assert git(root, "worktree", "list").count("\n") == 0  # the trial copy is gone


@pytest.mark.parametrize(
    ("break_it", "code"),
    [
        (lambda origin, root: (root / "pyproject.toml").write_text("edited"), "dirty"),
        (lambda origin, root: commit(root, "local.txt", "x", "only here"), "diverged"),
        (
            lambda origin, root: commit(
                origin, "pyproject.toml", PYPROJECT.replace('"a"', '"a", "b"'), "dep"
            ),
            "dependencies",
        ),
        (lambda origin, root: commit(origin, "broken", "x", "crashes on import"), "test"),
    ],
)
def test_unsafe_update_changes_nothing(repos, monkeypatch, break_it, code):
    origin, root = repos
    commit(origin, "a.txt", "1", "new")
    break_it(origin, root)
    before = git(root, "rev-parse", "HEAD")
    fake = FakeGateways(monkeypatch, root)

    result = run(root)

    assert (result["state"], result["error"]) == ("failed", code)
    assert git(root, "rev-parse", "HEAD") == before
    assert fake.calls == []


def test_failed_restart_returns_to_old_code_and_stops(repos, monkeypatch):
    origin, root = repos
    before = git(root, "rev-parse", "HEAD")
    latest = commit(origin, "a.txt", "1", "new")
    fake = FakeGateways(monkeypatch, root, failing={"testy": 1})

    result = run(root)

    assert result["state"] == "rolled_back"
    assert git(root, "rev-parse", "HEAD") == before
    # main was never restarted; testy came back on the old code.
    assert fake.calls == [("testy", latest), ("testy", before)]


def test_later_failure_restarts_everything_already_updated(repos, monkeypatch):
    origin, root = repos
    before = git(root, "rev-parse", "HEAD")
    latest = commit(origin, "a.txt", "1", "new")
    fake = FakeGateways(monkeypatch, root, failing={"main": 1})

    result = run(root)

    assert result["state"] == "rolled_back"
    assert fake.calls == [("testy", latest), ("main", latest), ("main", before), ("testy", before)]


def test_reports_when_rollback_cannot_bring_a_gateway_back(repos, monkeypatch):
    origin, root = repos
    commit(origin, "a.txt", "1", "new")
    FakeGateways(monkeypatch, root, failing={"testy": 2})

    result = run(root)

    assert result["state"] == "broken"
    assert "testy" in result["message"]


def test_web_build_is_swapped_and_restored(repos, monkeypatch, tmp_path):
    origin, root = repos
    live = root / "nanobot" / "web" / "dist"
    live.mkdir(parents=True)
    (live / "index.html").write_text("old")
    commit(origin, "a.txt", "1", "new")

    def fake_preflight(*args, **kwargs):
        staged = runner.state_dir(root) / "dist.new"
        staged.mkdir()
        (staged / "index.html").write_text("new")
        return staged

    monkeypatch.setattr(runner, "preflight", fake_preflight)
    seen = []
    fake = FakeGateways(monkeypatch, root, failing={"testy": 1})
    monkeypatch.setattr(
        runner,
        "restart_gateway",
        lambda r, g: seen.append((live / "index.html").read_text()) or fake.restart(r, g),
    )

    assert run(root)["state"] == "rolled_back"
    assert seen == ["new", "old"]
    assert (live / "index.html").read_text() == "old"


def test_gateways_restart_personas_first_and_the_asking_one_last():
    root = Path("/repo")
    ps = "\n".join([
        "10 /v/Python -m nanobot gateway --foreground --port 18792 --workspace /repo/.local/workspace "
        "--config /repo/.local/config.json",
        "11 /v/python3.12 /repo/.venv/bin/nanobot gateway --config /repo/.local/config.rees.json --port 18793",
        "12 /v/python /repo/.venv/bin/nanobot gateway --config /repo/.local/config.testy.json --port 18797",
        "13 /usr/bin/python3 /other/bin/nanobot gateway --config /other/config.json --port 1",
        "14 vim /repo/nanobot/gateway",
        "15 /bin/zsh -c grep nanobot gateway --config /repo/.local/config.genie.json",
    ])  # fmt: skip

    names = [g.name for g in runner.parse_gateways(root, ps, None)]
    assert names == ["testy", "rees", "main"]

    asked_by_testy = runner.parse_gateways(root, ps, "/repo/.local/config.testy.json")
    assert [g.name for g in asked_by_testy] == ["rees", "main", "testy"]


def test_asking_gateway_is_found_even_without_a_config_argument():
    ps = "50 /usr/bin/python /usr/bin/nanobot gateway"

    found = runner.parse_gateways(Path("/repo"), ps, "/home/u/.nanobot/config.json", 50)

    assert [(g.name, g.pid) for g in found] == [("main", 50)]


def test_status_of_a_dead_updater_is_not_left_running(repos, monkeypatch):
    _, root = repos
    monkeypatch.setattr(update_api, "checkout_root", lambda: root)
    runner.write_status(root, {"state": "running", "step": "building"})

    assert update_api.update_status()["status"]["error"] == "interrupted"

    with runner.acquire_lock(root):
        assert update_api.update_status()["status"]["state"] == "running"


def test_updater_environment_drops_only_keys_exported_from_this_config(monkeypatch):
    from nanobot.config.schema import Config

    config = Config.model_validate({"providers": {"openai": {"apiKey": "from-config"}}})
    monkeypatch.setattr(update_api, "load_config", lambda: config)
    monkeypatch.setenv("OPENAI_API_KEY", "from-config")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")

    env = update_api._updater_env()

    assert "OPENAI_API_KEY" not in env
    assert env["ANTHROPIC_API_KEY"] == "from-the-shell"
