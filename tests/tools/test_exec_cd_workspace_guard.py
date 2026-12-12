"""P1-T02: restrict_to_workspace must also stop a cd that leaves the workspace."""

from __future__ import annotations

import pytest

from nanobot.agent.tools.shell import ExecTool


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "workspace"
    (root / "subdir" / "inner").mkdir(parents=True)
    return root


def _guard(workspace, command: str) -> str | None:
    tool = ExecTool(working_dir=str(workspace), restrict_to_workspace=True)
    result = tool._guard_command(command, str(workspace))
    return None if result is None else str(result)


ESCAPES = [
    "cd .. && pwd",
    "cd ..",
    "cd ~ && ls",
    "cd ~/Documents && ls",
    "cd $HOME && ls",
    'cd "$HOME" && ls',
    "cd $" "{HOME} && ls",
    "cd - && ls",
    "cd / && ls",
    "cd && ls",
    "ls; cd .. ; pwd",
    "true || cd ..",
    "(cd .. && pwd)",
    "if true; then cd ..; fi",
    "cd -P .. && pwd",
    "cd $(dirname $PWD)",
    "cd subdir/.. && cd ..",
]


@pytest.mark.parametrize("command", ESCAPES)
def test_cd_out_of_the_workspace_is_blocked(workspace, command) -> None:
    error = _guard(workspace, command)

    assert error is not None, command
    assert "blocked by safety guard" in error
    assert "restrict_to_workspace policy" in error  # same note as the other boundary errors


ALLOWED = [
    "cd subdir && ls",
    "cd ./subdir && ls",
    "cd subdir/inner && pwd",
    "cd subdir/.. && ls",
    "cd subdir; cd inner; pwd",
    "cd . && ls",
    'cd "subdir" && ls',
    "echo cd .. is documented",
    'git commit -m "cd .. fixed"',
    "ls",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_ordinary_commands_and_cd_inside_the_workspace_are_allowed(workspace, command) -> None:
    assert _guard(workspace, command) is None, command


def test_relative_cd_is_resolved_from_the_working_dir(workspace) -> None:
    nested = workspace / "subdir"
    tool = ExecTool(working_dir=str(workspace), restrict_to_workspace=True)

    assert tool._guard_command("cd inner && ls", str(nested), workspace_root=str(workspace)) is None
    # ".." is refused outright, like "../" is, even when it would stay inside the workspace.
    assert tool._guard_command("cd .. && ls", str(nested), workspace_root=str(workspace)) is not None
    assert tool._guard_command("cd ../.. && ls", str(nested), workspace_root=str(workspace)) is not None


def test_cd_through_a_symlink_that_leaves_the_workspace_is_blocked(workspace, tmp_path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (workspace / "link").symlink_to(outside, target_is_directory=True)

    assert _guard(workspace, "cd link && ls") is not None
    assert _guard(workspace, "cd subdir && ls") is None


def test_cd_in_a_command_with_broken_quoting_is_still_checked(workspace) -> None:
    assert _guard(workspace, "echo 'unterminated; cd ..") is not None


def test_cd_escape_is_not_checked_without_the_restriction(workspace) -> None:
    tool = ExecTool(working_dir=str(workspace), restrict_to_workspace=False)

    assert tool._guard_command("cd .. && pwd", str(workspace)) is None


@pytest.mark.asyncio
async def test_exec_does_not_run_a_cd_that_leaves_the_workspace(workspace, tmp_path) -> None:
    tool = ExecTool(working_dir=str(workspace), restrict_to_workspace=True, timeout=5)

    result = await tool.execute(command="cd .. && pwd")

    assert "blocked by safety guard" in result
    assert str(tmp_path.resolve()) not in result.replace(str(workspace.resolve()), "")

