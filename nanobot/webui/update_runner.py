"""Update this source checkout to ``origin/main`` and restart its gateways safely.

Runs as its own process (``python -I update_runner.py``): it replaces nanobot's code and
restarts the gateway that asked for it, so it imports only the standard library.

The order of work keeps nanobot running when something goes wrong:

1. Refuse anything that is not a plain fast-forward of a clean checkout.
2. Try the new code in a temporary worktree: import it, load every instance's config with
   it, and build the web screen. The running copy is untouched until all of that works.
3. Fast-forward and swap in the new web build.
4. Restart one gateway at a time and wait until each answers ``/health``.
5. If one does not come back, return to the old code and restart what had been restarted.
"""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BRANCH = "main"
HEALTH_TIMEOUT_S = 120
SETTLE_S = 5
RESTART_TIMEOUT_S = 240
# Personas that `.local/gateway-repo.sh` manages, in restart order. testy goes first so a
# problem shows up there before the others are touched.
PERSONAS = {
    "config.testy.json": "testy",
    "config.genie.json": "genie",
    "config.heart.json": "heart",
    "config.rees.json": "rees",
    "config.japanese-sentence-coach.json": "elle",
}
_IMPORT_CHECK = """
import pathlib, sys
import nanobot, nanobot.agent.loop, nanobot.channels.manager, nanobot.channels.websocket
import nanobot.cli.commands, nanobot.webui.settings_routes
from nanobot.config.loader import load_config
tree = pathlib.Path(sys.argv[1]).resolve()
assert pathlib.Path(nanobot.__file__).resolve().is_relative_to(tree), "tested the wrong copy"
for config in sys.argv[2:]:
    load_config(pathlib.Path(config))
"""

BLOCKERS = {
    "dirty": "커밋하지 않은 수정이 있어 업데이트할 수 없습니다.",
    "diverged": "이 폴더에만 있는 커밋이 있어 자동으로 합칠 수 없습니다.",
    "dependencies": "새 파이썬 패키지가 필요한 업데이트입니다. 터미널에서 직접 설치해 주세요.",
}


class UpdateError(Exception):
    """The update cannot continue. ``code`` lets the web screen explain it."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Gateway:
    name: str
    config: str
    workspace: str
    port: int
    pid: int


# ---------------------------------------------------------------------------
# Git
# ---------------------------------------------------------------------------


def git(root: Path, *args: str, timeout: int = 120) -> str:
    try:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError("git", f"git {args[0]} 실행 실패: {exc}") from exc
    if done.returncode:
        raise UpdateError("git", f"git {args[0]} 실패: {done.stderr.strip()[-300:]}")
    return done.stdout.strip()


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    done = subprocess.run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer],
        capture_output=True,
    )
    return done.returncode == 0


def _dependencies(root: Path, revision: str) -> tuple[Any, Any]:
    project = tomllib.loads(git(root, "show", f"{revision}:pyproject.toml")).get("project", {})
    return project.get("dependencies"), project.get("optional-dependencies")


def inspect(root: Path, *, fetch: bool = True) -> dict[str, Any]:
    """What an update would bring, and why it cannot run if it cannot."""
    if fetch:
        git(root, "fetch", "--quiet", "origin", BRANCH, timeout=60)
    current = git(root, "rev-parse", "HEAD")
    latest = git(root, "rev-parse", f"origin/{BRANCH}")
    available = not _is_ancestor(root, latest, current)
    commits: list[str] = []
    blocker = None
    if available:
        commits = git(root, "log", "--no-merges", "--format=%s", f"{current}..{latest}").splitlines()
        if git(root, "status", "--porcelain", "--untracked-files=no"):
            blocker = "dirty"
        elif not _is_ancestor(root, current, latest):
            blocker = "diverged"
        elif _dependencies(root, current) != _dependencies(root, latest):
            blocker = "dependencies"
    return {
        "available": available,
        "current": current,
        "latest": latest,
        "commits": commits[:20],
        "commit_count": len(commits),
        "blocker": blocker,
    }


# ---------------------------------------------------------------------------
# State shared with the web screen
# ---------------------------------------------------------------------------


def state_dir(root: Path) -> Path:
    """Inside ``.git``: shared by every instance of this checkout and never committed."""
    path = Path(git(root, "rev-parse", "--absolute-git-dir")) / "nanobot-update"
    path.mkdir(parents=True, exist_ok=True)
    return path


def write_status(root: Path, status: dict[str, Any]) -> None:
    status["updated_at"] = time.time()
    target = state_dir(root) / "status.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)


def read_status(root: Path) -> dict[str, Any] | None:
    try:
        return json.loads((state_dir(root) / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UpdateError):
        return None


def acquire_lock(root: Path):
    """An open file that holds the lock until closed, or None when an update is running."""
    handle = (state_dir(root) / "lock").open("a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


# ---------------------------------------------------------------------------
# Gateways
# ---------------------------------------------------------------------------


def _option(argv: list[str], name: str) -> str | None:
    for index, arg in enumerate(argv[:-1]):
        if arg == name:
            return argv[index + 1]
    return None


def _is_gateway_command(argv: list[str]) -> bool:
    """`nanobot gateway` being run, not a shell whose command text merely mentions it."""
    program = Path(argv[0]).name.lower() if argv else ""
    if not (program.startswith("python") or program == "nanobot"):
        return False
    return any(
        Path(arg).name == "nanobot" and argv[index + 1] == "gateway"
        for index, arg in enumerate(argv[:-1])
    )


def _same_file(first: str | None, second: str | None) -> bool:
    return bool(first and second) and os.path.realpath(first) == os.path.realpath(second)


def parse_gateways(
    root: Path, ps_output: str, initiator: str | None, initiator_pid: int | None = None
) -> list[Gateway]:
    """Gateways running this checkout, in restart order; the one that asked goes last."""
    found = []
    for line in ps_output.splitlines():
        pid, _, command = line.strip().partition(" ")
        try:
            argv = shlex.split(command)
        except ValueError:
            continue
        if not _is_gateway_command(argv):
            continue
        asked = pid.isdigit() and int(pid) == initiator_pid
        config = _option(argv, "--config") or (initiator if asked else None)
        if not config or not (asked or f"{root}/" in command or _same_file(config, initiator)):
            continue
        port = _option(argv, "--port")
        if port is None:
            try:
                port = json.loads(Path(config).read_text(encoding="utf-8"))["gateway"]["port"]
            except (OSError, ValueError, KeyError, TypeError):
                port = 18790
        workspace = _option(argv, "--workspace") or str(Path(config).parent / "workspace")
        name = PERSONAS.get(Path(config).name) or (
            "main" if Path(config).name == "config.json" else Path(config).stem
        )
        found.append(Gateway(name, config, workspace, int(port), int(pid)))

    order = list(PERSONAS.values())

    def rank(gateway: Gateway) -> tuple[bool, bool, int]:
        position = order.index(gateway.name) if gateway.name in order else len(order)
        return (_same_file(gateway.config, initiator), gateway.name == "main", position)

    return sorted(found, key=rank)


def find_gateways(
    root: Path, initiator: str | None, initiator_pid: int | None = None
) -> list[Gateway]:
    done = subprocess.run(
        ["ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, check=True
    )
    return parse_gateways(root, done.stdout, initiator, initiator_pid)


def running_processes(root: Path, gateway: Gateway) -> list[Gateway]:
    """The processes serving this gateway's config right now."""
    return [g for g in find_gateways(root, gateway.config) if _same_file(g.config, gateway.config)]


def healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2) as response:
            return response.status == 200
    except OSError:
        return False


def restart_command(root: Path, gateway: Gateway) -> tuple[list[str], dict[str, str]]:
    """The command this checkout already uses to restart that gateway, and its environment."""
    dropped = ("NANOBOT_RESTART_", "NANOBOT_DETACHED_", "CLAUDE")
    if "CLAUDECODE" in os.environ:  # run from a Claude Code shell, which sets its own API keys
        dropped += ("ANTHROPIC_",)
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(dropped)
        and key not in {"NANOBOT_CONFIG", "NANOBOT_WORKSPACE", "PYTHONPATH"}
    }
    env.update(NANOBOT_OPEN_BROWSER="0", PYTHONUNBUFFERED="1")
    persona_script = root / ".local" / "gateway-repo.sh"
    if gateway.name in PERSONAS.values() and persona_script.is_file():
        return ["bash", str(persona_script), "restart", gateway.name], env
    main_script = root / "scripts" / "restart-main-gateway.sh"
    if main_script.is_file() and _same_file(gateway.config, str(root / ".local" / "config.json")):
        # The updater is already detached; without this the script detaches again and
        # returns before the gateway is back.
        env["NANOBOT_RESTART_DETACHED"] = "1"
        env["NANOBOT_ALLOW_SELF_STOP"] = "1"
        return ["bash", str(main_script)], env
    env.update(PYTHONPATH=str(root), NANOBOT_DETACHED_RESTART="1", NANOBOT_ALLOW_SELF_STOP="1")
    load_env = 'if [ -f "$1" ]; then set -a; . "$1"; set +a; fi; shift; exec "$@"'
    command = [
        "bash", "-c", load_env, "bash", str(root / ".local" / "env"),
        sys.executable, "-m", "nanobot", "restart",
        "--config", gateway.config, "--workspace", gateway.workspace,
    ]  # fmt: skip
    return command, env


def restart_gateway(root: Path, gateway: Gateway) -> bool:
    """Restart one gateway; True once a new process answers its health check."""
    command, env = restart_command(root, gateway)
    try:
        with (state_dir(root) / "restart.log").open("a") as log:
            done = subprocess.run(
                command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, timeout=RESTART_TIMEOUT_S,
            )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return False
    if done.returncode:
        # A slow start can outlast the script's own wait. Keep waiting only if a new process
        # exists; otherwise the restart did not happen.
        running = running_processes(root, gateway)
        if not running or any(g.pid == gateway.pid for g in running):
            return False
    deadline = time.monotonic() + HEALTH_TIMEOUT_S
    missing_since = None
    while time.monotonic() < deadline:
        running = running_processes(root, gateway)
        if not running:
            missing_since = missing_since or time.monotonic()
            if time.monotonic() - missing_since > 10:
                return False  # it exited
        else:
            missing_since = None
            if all(g.pid != gateway.pid for g in running) and healthy(gateway.port):
                # A gateway that crashes right after starting must not count as healthy.
                time.sleep(SETTLE_S)
                if healthy(gateway.port):
                    return True
        time.sleep(1)
    return False


# ---------------------------------------------------------------------------
# The update
# ---------------------------------------------------------------------------


def _run(command: list[str], *, cwd: Path, code: str, what: str, env: dict | None = None) -> None:
    try:
        done = subprocess.run(
            command, cwd=cwd, env=env, capture_output=True, text=True, timeout=900,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateError(code, f"{what} 실패: {exc}") from exc
    if done.returncode:
        raise UpdateError(code, f"{what} 실패: {(done.stderr or done.stdout).strip()[-600:]}")


def _needs_web_build(root: Path, current: str, target: str) -> bool:
    if not (root / "nanobot" / "web" / "dist" / "index.html").is_file():
        return (root / "webui" / "package.json").is_file()
    return bool(git(root, "diff", "--name-only", current, target, "--", "webui"))


def preflight(
    root: Path, current: str, target: str, configs: list[str], step: Callable[[str], None]
) -> Path | None:
    """Try ``target`` away from the running copy. Returns the new web build, if one was made."""
    scratch = Path(tempfile.mkdtemp(prefix="nanobot-update-"))
    tree = scratch / "tree"
    modules = tree / "webui" / "node_modules"
    try:
        step("testing")
        git(root, "worktree", "add", "--quiet", "--detach", str(tree), target)
        env = {**os.environ, "PYTHONPATH": str(tree), "PYTHONDONTWRITEBYTECODE": "1"}
        _run(
            [sys.executable, "-c", _IMPORT_CHECK, str(tree), *configs],
            cwd=tree, env=env, code="test", what="새 코드 시험",
        )  # fmt: skip
        if not _needs_web_build(root, current, target):
            return None

        step("building")
        path = os.pathsep.join(
            [os.environ.get("PATH", ""), "/opt/homebrew/bin", "/usr/local/bin"]
        )
        env = {**os.environ, "PATH": path}
        runner = shutil.which("npm", path=path) or shutil.which("bun", path=path)
        if runner is None:
            raise UpdateError("build", "웹 화면을 빌드할 npm 또는 bun이 없습니다.")
        live_modules = root / "webui" / "node_modules"
        same_packages = not git(
            root, "diff", "--name-only", current, target, "--", "webui/package.json"
        )
        if same_packages and live_modules.is_dir():
            modules.symlink_to(live_modules.resolve())
        else:
            _run([runner, "install"], cwd=tree / "webui", env=env, code="build",
                 what="웹 패키지 설치")  # fmt: skip
        _run([runner, "run", "build"], cwd=tree / "webui", env=env, code="build",
             what="웹 화면 빌드")  # fmt: skip
        built = tree / "nanobot" / "web" / "dist"
        if not (built / "index.html").is_file():
            raise UpdateError("build", "웹 화면 빌드 결과가 없습니다.")
        staged = state_dir(root) / "dist.new"
        shutil.rmtree(staged, ignore_errors=True)
        shutil.copytree(built, staged)
        return staged
    finally:
        # Unlink first so that removing the worktree can never reach the real node_modules.
        if modules.is_symlink():
            modules.unlink()
        subprocess.run(
            ["git", "-C", str(root), "worktree", "remove", "--force", str(tree)],
            capture_output=True,
        )
        shutil.rmtree(scratch, ignore_errors=True)


def _swap_in_web_build(root: Path, staged: Path) -> Path | None:
    """Replace the served web build; returns where the previous one was kept."""
    live = root / "nanobot" / "web" / "dist"
    kept = state_dir(root) / "dist.old"
    shutil.rmtree(kept, ignore_errors=True)
    live.parent.mkdir(parents=True, exist_ok=True)
    had_build = live.exists()
    if had_build:
        live.rename(kept)
    staged.rename(live)
    # Newer than the freshly checked-out sources, so a restart does not rebuild it again.
    os.utime(live / "index.html")
    return kept if had_build else None


def _roll_back(root: Path, previous: str, kept_build: Path | None) -> None:
    git(root, "reset", "--quiet", "--keep", previous)
    if kept_build and kept_build.exists():
        live = root / "nanobot" / "web" / "dist"
        shutil.rmtree(live, ignore_errors=True)
        kept_build.rename(live)
        os.utime(live / "index.html")


def run_update(
    root: Path,
    *,
    restart: bool,
    initiator: str | None = None,
    initiator_pid: int | None = None,
    report: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Run one update. Always returns the final status, which is also saved to disk."""
    status: dict[str, Any] = {
        "state": "running", "step": "checking", "pid": os.getpid(), "started_at": time.time(),
        "restarted": [], "gateway": None, "error": None, "message": None,
    }  # fmt: skip
    labels = {
        "checking": "새 버전 확인 중", "testing": "새 코드를 따로 시험 중",
        "building": "웹 화면 빌드 중", "applying": "코드 적용 중",
        "restarting": "재시작 중", "rolling_back": "이전 버전으로 되돌리는 중",
    }  # fmt: skip

    def step(name: str, gateway: str | None = None) -> None:
        status.update(step=name, gateway=gateway)
        write_status(root, status)
        report(labels[name] + (f": {gateway}" if gateway else ""))

    def finish(
        state: str, message: str, error: str | None = None, *, detail: bool = True
    ) -> dict[str, Any]:
        # The web screen already has its own headline for a plain success.
        status.update(state=state, message=message if detail else None, error=error, gateway=None)
        write_status(root, status)
        report(message)
        return status

    applied = False
    previous = None
    kept_build = None
    restarted: list[Gateway] = []
    try:
        step("checking")
        info = inspect(root)
        previous = info["current"]
        status.update(before=previous[:9], after=info["latest"][:9])
        if info["blocker"]:
            raise UpdateError(info["blocker"], BLOCKERS[info["blocker"]])
        gateways = find_gateways(root, initiator, initiator_pid) if restart else []

        if info["available"]:
            staged = preflight(
                root, previous, info["latest"], [g.config for g in gateways], step
            )
            step("applying")
            git(root, "merge", "--quiet", "--ff-only", info["latest"])
            applied = True
            if staged:
                kept_build = _swap_in_web_build(root, staged)
        elif not restart:
            return finish("succeeded", "이미 최신 버전입니다.")

        for gateway in gateways:
            step("restarting", gateway.name)
            restarted.append(gateway)
            if not restart_gateway(root, gateway):
                raise UpdateError("restart", f"{gateway.name}이(가) 다시 켜지지 않았습니다.")
            status["restarted"].append(gateway.name)

        asker_missed = initiator and not any(_same_file(g.config, initiator) for g in gateways)
        if not restart or asker_missed:
            return finish("succeeded", "업데이트했습니다. 직접 재시작하면 적용됩니다.")
        return finish("succeeded", "업데이트를 마쳤습니다.", detail=False)
    except Exception as exc:  # whatever happens, the status must say how it ended
        code = exc.code if isinstance(exc, UpdateError) else "unexpected"
        reason = str(exc) or type(exc).__name__
        if not applied:
            return finish("failed", f"업데이트하지 않았습니다. {reason}", code)

        try:
            step("rolling_back")
            _roll_back(root, previous, kept_build)
        except Exception as rollback_error:
            return finish("broken", f"{reason} 되돌리기도 실패했습니다: {rollback_error}", code)
        down = []
        # The one that failed is down, so it comes first.
        for gateway in reversed(restarted):
            current = running_processes(root, gateway)
            if any(g.pid == gateway.pid for g in current) and healthy(gateway.port):
                continue  # never stopped, so it is still running the old code
            step("restarting", gateway.name)
            if not restart_gateway(root, current[0] if current else gateway):
                down.append(gateway.name)
        if down:
            return finish(
                "broken", f"{reason} 되돌렸지만 켜지지 않은 곳이 있습니다: {', '.join(down)}", code
            )
        return finish("rolled_back", f"{reason} 이전 버전으로 되돌렸습니다.", code)


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


def _inside_gateway() -> bool:
    pid = os.getpid()
    for _ in range(20):
        done = subprocess.run(
            ["ps", "-ww", "-o", "ppid=,command=", "-p", str(pid)], capture_output=True, text=True
        )
        parent, _, command = done.stdout.strip().partition(" ")
        if _is_gateway_command(command.split()):
            return True
        if not parent.isdigit() or int(parent) <= 1:
            return False
        pid = int(parent)
    return False


def _detach(root: Path) -> None:
    """Leave the caller's process tree, so restarting that gateway cannot stop the update."""
    if os.fork():
        os._exit(0)
    os.setsid()
    if os.fork():
        os._exit(0)
    log = os.open(state_dir(root) / "update.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.dup2(os.open(os.devnull, os.O_RDONLY), 0)
    os.dup2(log, 1)
    os.dup2(log, 2)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="nanobot을 GitHub main 최신 버전으로 업데이트합니다.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument("--check", action="store_true", help="바꾸지 않고 새 내용만 확인")
    parser.add_argument("--restart", action="store_true", help="게이트웨이를 하나씩 재시작")
    parser.add_argument("--detach", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--initiator-config", help=argparse.SUPPRESS)
    parser.add_argument("--initiator-pid", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = args.root.resolve()

    try:
        if args.check:
            info = inspect(root)
            if not info["available"]:
                print("이미 최신 버전입니다.")
                return 0
            print(f"새 변경 {info['commit_count']}건:")
            for subject in info["commits"]:
                print(f"  - {subject}")
            if info["blocker"]:
                print(BLOCKERS[info["blocker"]])
            return 0

        if args.detach or (args.restart and _inside_gateway()):
            print("백그라운드에서 업데이트를 시작합니다.", flush=True)
            _detach(root)
        lock = acquire_lock(root)
        if lock is None:
            print("이미 업데이트가 진행 중입니다.")
            return 1
        with lock:
            result = run_update(
                root,
                restart=args.restart,
                initiator=args.initiator_config,
                initiator_pid=args.initiator_pid,
                report=lambda line: print(line, flush=True),
            )
    except UpdateError as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 1
    return 0 if result["state"] == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main())
