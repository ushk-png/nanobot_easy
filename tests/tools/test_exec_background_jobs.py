"""exec(background=true) jobs, exec_job status/kill, and the foreground timeout note."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys

import pytest

from nanobot.agent.tools.context import (
    RequestContext,
    bind_request_context,
    current_pending_input_count,
    reset_request_context,
)
from nanobot.agent.tools.exec_job import ExecJobManager, ExecJobTool
from nanobot.agent.tools.registry import ToolRegistry, is_tool_error_result
from nanobot.agent.tools.shell import ExecTool

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell commands")


def _job_id(text: str) -> str:
    match = re.search(r"job_id: ([0-9a-f]+)", text)
    assert match, text
    return match.group(1)


async def _wait_state(tool: ExecJobTool, job_id: str, state: str, timeout: float = 5.0) -> str:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        status = await tool.execute(action="status", job_id=job_id)
        if f"state: {state}" in status or asyncio.get_running_loop().time() > deadline:
            return status
        await asyncio.sleep(0.05)


async def test_background_job_reports_running_then_exit_code_and_log_tail(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))

    started = await exec_tool.execute(command="echo start; sleep 0.5; echo finish; exit 3", background=True)
    job_id = _job_id(started)

    assert "Background job started" in started
    assert "state: running" in await jobs.execute(action="status", job_id=job_id)
    status = await _wait_state(jobs, job_id, "exited")
    assert "exit_code: 3" in status
    assert "start" in status and "finish" in status
    log = tmp_path / ".nanobot" / "exec-jobs" / f"{job_id}.log"
    assert log.read_text().splitlines() == ["start", "finish"]
    assert job_id in await jobs.execute(action="list")


async def test_kill_terminates_the_job_process_group(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))

    job_id = _job_id(await exec_tool.execute(command="sleep 30 & sleep 30; wait", background=True))
    pid = manager.get(job_id).pid
    status = await jobs.execute(action="kill", job_id=job_id)

    assert "state: killed" in status
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)


async def test_background_job_has_its_own_hard_timeout(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager, background_timeout=1)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))

    job_id = _job_id(await exec_tool.execute(command="sleep 30", background=True))
    status = await _wait_state(jobs, job_id, "timed_out", timeout=8)

    assert "state: timed_out" in status
    assert "may have partially completed" in status


async def test_background_start_keeps_foreground_guards(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager, restrict_to_workspace=True)

    denied = await exec_tool.execute(command="rm -rf build", background=True)
    outside = await exec_tool.execute(command="ls", working_dir="/", background=True)

    assert is_tool_error_result("exec", denied) and "deny pattern" in denied
    assert is_tool_error_result("exec", outside) and "outside the configured workspace" in outside
    assert manager.list() == []


async def test_jobs_are_scoped_to_the_starting_session(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))
    token = bind_request_context(RequestContext(channel="telegram", chat_id="1", session_key="a"))
    try:
        job_id = _job_id(await exec_tool.execute(command="true", background=True))
    finally:
        reset_request_context(token)
    token = bind_request_context(RequestContext(channel="telegram", chat_id="2", session_key="b"))
    try:
        assert manager.get(job_id, "b") is None
        assert await jobs.execute(action="list") == "No background jobs."
        assert is_tool_error_result("exec_job", await jobs.execute(action="status", job_id=job_id))
        restarted = ExecJobTool(manager=ExecJobManager(), workspace=str(tmp_path))
        assert is_tool_error_result("exec_job", await restarted.execute(action="status", job_id=job_id))
    finally:
        reset_request_context(token)
    assert manager.get(job_id) is None  # Missing context cannot inspect another session either.


@pytest.mark.parametrize("symlink", [False, True])
async def test_untracked_metadata_cannot_read_a_log_outside_its_directory(tmp_path, symlink):
    directory = tmp_path / ".nanobot/exec-jobs"
    directory.mkdir(parents=True)
    outside = tmp_path / "unrelated.txt"
    outside.write_text("PRIVATE UNRELATED CONTENT")
    path = outside
    if symlink:
        path = directory / "linked.log"
        path.symlink_to(outside)
    (directory / "123abc.json").write_text(json.dumps({
        "owner_session_key": None, "log": str(path), "exit_code": 0,
    }))
    jobs = ExecJobTool(manager=ExecJobManager(), workspace=str(tmp_path))
    result = await jobs.execute(action="status", job_id="123abc")
    assert is_tool_error_result("exec_job", result)
    assert "PRIVATE UNRELATED CONTENT" not in result


async def test_background_log_directory_cannot_escape_workspace_through_symlink(tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / ".nanobot").symlink_to(tmp_path / "outside")
    result = await ExecTool(working_dir=str(workspace)).execute(command="echo hello", background=True)
    assert is_tool_error_result("exec", result)
    assert not (tmp_path / "outside").exists()


async def test_status_of_job_from_earlier_runtime_uses_metadata_file(tmp_path):
    first = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=first)
    jobs = ExecJobTool(manager=first, workspace=str(tmp_path))
    job_id = _job_id(await exec_tool.execute(command="echo done", background=True))
    await _wait_state(jobs, job_id, "exited")

    restarted = ExecJobTool(manager=ExecJobManager(), workspace=str(tmp_path))
    status = await restarted.execute(action="status", job_id=job_id)

    assert "state: exited" in status and "exit_code: 0" in status and "done" in status
    missing = await restarted.execute(action="status", job_id="../../etc")
    assert is_tool_error_result("exec_job", missing)


async def test_foreground_timeout_tells_model_to_verify_before_retry(tmp_path):
    result = await ExecTool(working_dir=str(tmp_path)).execute(command="sleep 5", timeout=1)

    assert is_tool_error_result("exec", result)
    assert "timed out after 1 seconds" in result
    assert "may have partially or fully completed" in result
    assert "Do not rerun it automatically" in result
    assert "background=true" in result


async def test_short_foreground_command_behavior_is_unchanged(tmp_path):
    result = await ExecTool(working_dir=str(tmp_path)).execute(command="echo hello")

    assert "hello" in result and "Exit code: 0" in result
    assert "job_id" not in result
    assert ExecTool()._resolve_timeout(None) == 60
    assert ExecTool()._resolve_timeout(900) == 600


def test_exec_job_kill_requires_intent_metadata_but_status_does_not():
    assert ToolRegistry._requires_intent_metadata("exec_job", {"action": "kill"}) is True
    assert ToolRegistry._requires_intent_metadata("exec_job", {"action": "status"}) is False
    assert ToolRegistry._requires_intent_metadata("exec", {"command": "x", "background": True}) is True


async def test_wait_returns_when_the_job_ends_and_is_not_announced_again(tmp_path):
    manager = ExecJobManager()
    announced = []

    async def announce(job):
        announced.append(job.job_id)

    manager.set_announcer(announce)
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))
    token = bind_request_context(RequestContext(channel="cli", chat_id="direct",
                                                session_key="cli:direct"))
    try:
        job_id = _job_id(await exec_tool.execute(command="sleep 0.5; echo done", background=True))
        result = await jobs.execute(action="wait", job_id=job_id)
    finally:
        reset_request_context(token)

    assert "state: exited" in result and "done" in result
    assert result.job_evidence["exit_code"] == 0
    assert announced == []


async def test_wait_times_out_or_is_cancelled_without_touching_the_job(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))
    job_id = _job_id(await exec_tool.execute(command="sleep 30", background=True))
    job = manager.get(job_id)
    try:
        result = await jobs.execute(action="wait", job_id=job_id, max_wait_s=1)
        assert "state: running" in result and "Still running" in result

        waiting = asyncio.create_task(jobs.execute(action="wait", job_id=job_id))
        await asyncio.sleep(0.1)
        waiting.cancel()  # what /stop does to the turn
        with pytest.raises(asyncio.CancelledError):
            await waiting
        assert job.returncode is None and job.waiters == 0 and not job.watcher.done()
    finally:
        await manager.kill(job_id)


async def test_wait_gives_way_to_a_new_message(tmp_path):
    manager = ExecJobManager()
    exec_tool = ExecTool(working_dir=str(tmp_path), job_manager=manager)
    jobs = ExecJobTool(manager=manager, workspace=str(tmp_path))
    job_id = _job_id(await exec_tool.execute(command="sleep 30", background=True))
    queued: list[str] = []
    token = current_pending_input_count.set(lambda: len(queued))
    try:
        waiting = asyncio.create_task(jobs.execute(action="wait", job_id=job_id))
        await asyncio.sleep(0.1)
        queued.append("stop, do this instead")
        result = await asyncio.wait_for(waiting, 5)
        assert "new message is queued" in result and "state: running" in result
    finally:
        current_pending_input_count.reset(token)
        await manager.kill(job_id)


async def test_runner_binds_the_queued_message_count_around_tool_calls(tmp_path):
    from unittest.mock import AsyncMock, MagicMock

    from nanobot.agent.runner import AgentRunner, AgentRunSpec
    from nanobot.providers.base import LLMResponse, ToolCallRequest

    seen = []

    class Probe(ExecJobTool):
        async def execute(self, **_kwargs):
            count = current_pending_input_count.get()
            seen.append(count() if count else None)
            return "ok"

    provider = MagicMock()
    provider.chat_with_retry = AsyncMock(side_effect=[
        LLMResponse(content="", tool_calls=[
            ToolCallRequest(id="1", name="exec_job", arguments={"action": "list"})]),
        LLMResponse(content="done"),
    ])
    tools = ToolRegistry()
    tools.register(Probe(manager=ExecJobManager(), workspace=str(tmp_path)))

    await AgentRunner(provider).run(AgentRunSpec(
        initial_messages=[{"role": "user", "content": "go"}], tools=tools, model="m",
        max_iterations=3, max_tool_result_chars=1000, pending_input_count=lambda: 2,
    ))

    assert seen == [2]
    assert current_pending_input_count.get() is None
