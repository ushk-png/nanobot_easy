import asyncio
import json
import time

import pytest

from nanobot.cron.service import CronJobSkippedError, CronService
from nanobot.cron.types import CronJob, CronPayload, CronSchedule


async def _wait_until(predicate, *, timeout: float = 1.0, interval: float = 0.01) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    assert predicate()


def _bound_chat(chat_id: str = "chat-1") -> dict[str, str]:
    return {
        "session_key": f"websocket:{chat_id}",
        "origin_channel": "websocket",
        "origin_chat_id": chat_id,
    }


def test_add_job_rejects_unknown_timezone(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")

    with pytest.raises(ValueError, match="unknown timezone 'America/Vancovuer'"):
        service.add_job(
            name="tz typo",
            schedule=CronSchedule(kind="cron", expr="0 9 * * *", tz="America/Vancovuer"),
            message="hello",
        )

    assert service.list_jobs(include_disabled=True) == []


def test_add_job_accepts_valid_timezone(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")

    job = service.add_job(
        name="tz ok",
        schedule=CronSchedule(kind="cron", expr="0 9 * * *", tz="America/Vancouver"),
        message="hello",
        **_bound_chat(),
    )

    assert job.schedule.tz == "America/Vancouver"
    assert job.state.next_run_at_ms is not None


def test_write_run_record_uses_cron_runs_dir(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")

    service.write_run_record("job:1", {"status": "queued"})

    record_path = tmp_path / "cron" / "runs" / "job_1.json"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["run_id"] == "job:1"
    assert record["status"] == "queued"
    assert record["updated_at_ms"] > 0


@pytest.mark.asyncio
async def test_unbound_agent_jobs_are_disabled_on_add(tmp_path) -> None:
    called: list[str] = []

    async def on_job(job):
        called.append(job.id)

    service = CronService(
        tmp_path / "cron" / "jobs.json",
        on_job=on_job,
    )
    job = service.add_job(
        name="unbound",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
    )

    assert job.enabled is False
    assert job.state.next_run_at_ms is None
    assert job.state.last_status == "error"
    assert "missing bound session delivery context" in (job.state.last_error or "")
    assert await service.run_job(job.id, force=True) is False
    assert called == []


def test_unbound_agent_jobs_are_disabled_on_load(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    store_path.parent.mkdir(parents=True)
    store_path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "unbound-1",
                        "name": "Unbound reminder",
                        "enabled": True,
                        "schedule": {"kind": "every", "everyMs": 60_000},
                        "payload": {
                            "kind": "agent_turn",
                            "message": "check status",
                        },
                        "state": {"nextRunAtMs": 1},
                        "createdAtMs": 1,
                        "updatedAtMs": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    job = CronService(store_path).get_job("unbound-1")

    assert job is not None
    assert job.enabled is False
    assert job.state.next_run_at_ms is None
    assert job.state.last_status == "error"
    assert "missing bound session delivery context" in (job.state.last_error or "")


def test_add_job_migrates_legacy_delivery_context(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    meta = {"slack": {"thread_ts": "1234567890.123456", "channel_type": "channel"}}
    job = service.add_job(
        name="thread test",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        deliver=True,
        channel="slack",
        to="C123",
        channel_meta=meta,
        session_key="slack:C123:1234567890.123456",
    )
    assert job.payload.deliver is False
    assert job.payload.channel is None
    assert job.payload.to is None
    assert job.payload.channel_meta == {}
    assert job.payload.session_key == "slack:C123:1234567890.123456"
    assert job.payload.origin_channel == "slack"
    assert job.payload.origin_chat_id == "C123"
    assert job.payload.origin_metadata == meta

    reloaded = service.get_job(job.id)
    assert reloaded is not None
    assert reloaded.payload.channel_meta == {}
    assert reloaded.payload.session_key == "slack:C123:1234567890.123456"
    assert reloaded.payload.origin_channel == "slack"
    assert reloaded.payload.origin_chat_id == "C123"
    assert reloaded.payload.origin_metadata == meta


def test_load_store_migrates_legacy_delivery_context(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    store_path.parent.mkdir(parents=True)
    store_path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "legacy-1",
                        "name": "Legacy reminder",
                        "enabled": True,
                        "schedule": {"kind": "every", "everyMs": 60_000},
                        "payload": {
                            "kind": "agent_turn",
                            "message": "check status",
                            "deliver": True,
                            "channel": "telegram",
                            "to": "user-1",
                            "channelMeta": {"message_thread_id": 42},
                            "sessionKey": "telegram:user-1:topic:42",
                        },
                        "state": {},
                        "createdAtMs": 1,
                        "updatedAtMs": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    job = CronService(store_path).get_job("legacy-1")

    assert job is not None
    assert job.payload.session_key == "telegram:user-1:topic:42"
    assert job.payload.origin_channel == "telegram"
    assert job.payload.origin_chat_id == "user-1"
    assert job.payload.origin_metadata == {"message_thread_id": 42}
    assert job.payload.deliver is False
    assert job.payload.channel is None
    assert job.payload.to is None
    assert job.payload.channel_meta == {}


def test_load_store_disables_malformed_legacy_payload(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    store_path.parent.mkdir(parents=True)
    store_path.write_text(
        json.dumps(
            {
                "version": 1,
                "jobs": [
                    {
                        "id": "legacy-bad",
                        "name": "Broken legacy",
                        "enabled": True,
                        "schedule": {"kind": "every", "everyMs": 60_000},
                        "payload": {
                            "kind": "agent_turn",
                            "message": "check status",
                            "deliver": True,
                        },
                        "state": {"nextRunAtMs": 123},
                        "createdAtMs": 1,
                        "updatedAtMs": 1,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    job = CronService(store_path).get_job("legacy-bad")

    assert job is not None
    assert job.enabled is False
    assert job.state.next_run_at_ms is None
    assert job.state.last_status == "error"
    assert "missing channel/to" in (job.state.last_error or "")
    assert job.payload.deliver is False


def test_list_bound_agent_jobs_includes_migrated_legacy_delivery_payloads(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    schedule = CronSchedule(kind="every", every_ms=60_000)
    bound = service.add_job(
        name="Bound",
        schedule=schedule,
        message="new bound job",
        session_key="websocket:chat-1",
        origin_channel="websocket",
        origin_chat_id="chat-1",
    )
    migrated = service.add_job(
        name="Legacy same session",
        schedule=schedule,
        message="legacy job",
        deliver=True,
        channel="websocket",
        to="chat-1",
        session_key="websocket:chat-1",
    )

    assert service.list_bound_cron_jobs_for_session("websocket:chat-1") == [bound, migrated]


def test_add_job_preserves_origin_delivery_context(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    metadata = {"slack": {"thread_ts": "1234567890.123456", "channel_type": "channel"}}

    job = service.add_job(
        name="bound thread",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        session_key="slack:C123:1234567890.123456",
        origin_channel="slack",
        origin_chat_id="C123",
        origin_metadata=metadata,
    )

    assert job.payload.origin_channel == "slack"
    assert job.payload.origin_chat_id == "C123"
    assert job.payload.origin_metadata == metadata

    raw = json.loads((tmp_path / "cron" / "action.jsonl").read_text(encoding="utf-8"))
    payload = raw["params"]["payload"]
    assert payload["origin_channel"] == "slack"
    assert payload["origin_chat_id"] == "C123"
    assert payload["origin_metadata"] == metadata

    reloaded = service.get_job(job.id)
    assert reloaded is not None
    assert reloaded.payload.origin_channel == "slack"
    assert reloaded.payload.origin_chat_id == "C123"
    assert reloaded.payload.origin_metadata == metadata


@pytest.mark.asyncio
async def test_channel_meta_and_session_key_survive_store_reload(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path)
    await service.start()
    meta = {"slack": {"thread_ts": "1234567890.123456", "channel_type": "channel"}}
    try:
        job = service.add_job(
            name="thread test",
            schedule=CronSchedule(kind="every", every_ms=60_000),
            message="hello",
            deliver=True,
            channel="slack",
            to="C123",
            channel_meta=meta,
            session_key="slack:C123:1234567890.123456",
            origin_channel="slack",
            origin_chat_id="C123",
            origin_metadata=meta,
        )
    finally:
        service.stop()

    raw = json.loads(store_path.read_text(encoding="utf-8"))
    payload = raw["jobs"][0]["payload"]
    assert payload["deliver"] is False
    assert payload["channel"] is None
    assert payload["to"] is None
    assert payload["channelMeta"] == {}
    assert payload["sessionKey"] == "slack:C123:1234567890.123456"
    assert payload["originChannel"] == "slack"
    assert payload["originChatId"] == "C123"
    assert payload["originMetadata"] == meta

    reloaded = CronService(store_path).get_job(job.id)
    assert reloaded is not None
    assert reloaded.payload.channel_meta == {}
    assert reloaded.payload.session_key == "slack:C123:1234567890.123456"
    assert reloaded.payload.origin_channel == "slack"
    assert reloaded.payload.origin_chat_id == "C123"
    assert reloaded.payload.origin_metadata == meta


@pytest.mark.asyncio
async def test_execute_job_records_run_history(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="hist",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id)

    loaded = service.get_job(job.id)
    assert loaded is not None
    assert len(loaded.state.run_history) == 1
    rec = loaded.state.run_history[0]
    assert rec.status == "ok"
    assert rec.duration_ms >= 0
    assert rec.error is None


@pytest.mark.asyncio
async def test_run_history_records_errors(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"

    async def fail(_):
        raise RuntimeError("boom")

    service = CronService(store_path, on_job=fail)
    job = service.add_job(
        name="fail",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id)

    loaded = service.get_job(job.id)
    assert len(loaded.state.run_history) == 1
    assert loaded.state.run_history[0].status == "error"
    assert loaded.state.run_history[0].error == "boom"


@pytest.mark.asyncio
async def test_run_history_records_skipped_jobs(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"

    async def skip(_):
        raise CronJobSkippedError("missing session binding")

    service = CronService(store_path, on_job=skip)
    job = service.add_job(
        name="skip",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id)

    loaded = service.get_job(job.id)
    assert loaded is not None
    assert loaded.state.last_status == "skipped"
    assert loaded.state.last_error == "missing session binding"
    assert len(loaded.state.run_history) == 1
    assert loaded.state.run_history[0].status == "skipped"
    assert loaded.state.run_history[0].error == "missing session binding"


@pytest.mark.asyncio
async def test_run_history_records_job_cancellation(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"

    async def cancel(_):
        raise asyncio.CancelledError("turn cancelled")

    service = CronService(store_path, on_job=cancel)
    job = service.add_job(
        name="cancel",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )

    assert await service.run_job(job.id) is True

    loaded = service.get_job(job.id)
    assert loaded is not None
    assert loaded.state.last_status == "error"
    assert loaded.state.last_error == "turn cancelled"
    assert len(loaded.state.run_history) == 1
    assert loaded.state.run_history[0].status == "error"
    assert loaded.state.run_history[0].error == "turn cancelled"
    assert loaded.state.next_run_at_ms is not None


@pytest.mark.asyncio
async def test_run_history_trimmed_to_max(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="trim",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    for _ in range(25):
        await service.run_job(job.id)

    loaded = service.get_job(job.id)
    assert len(loaded.state.run_history) == CronService._MAX_RUN_HISTORY


@pytest.mark.asyncio
async def test_run_history_persisted_to_disk(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="persist",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id)

    raw = json.loads(store_path.read_text())
    history = raw["jobs"][0]["state"]["runHistory"]
    assert len(history) == 1
    assert history[0]["status"] == "ok"
    assert "runAtMs" in history[0]
    assert "durationMs" in history[0]

    fresh = CronService(store_path)
    loaded = fresh.get_job(job.id)
    assert len(loaded.state.run_history) == 1
    assert loaded.state.run_history[0].status == "ok"


@pytest.mark.asyncio
async def test_run_job_disabled_does_not_flip_running_state(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="disabled",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    service.enable_job(job.id, enabled=False)

    result = await service.run_job(job.id)

    assert result is False
    assert service._running is False


@pytest.mark.asyncio
async def test_run_job_preserves_running_service_state(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    service._running = True
    job = service.add_job(
        name="manual",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )

    result = await service.run_job(job.id, force=True)

    assert result is True
    assert service._running is True
    service.stop()


@pytest.mark.asyncio
async def test_running_service_honors_external_disable(tmp_path) -> None:
    store_path = tmp_path / "cron" / "jobs.json"
    called: list[str] = []

    async def on_job(job) -> None:
        called.append(job.id)

    service = CronService(store_path, on_job=on_job)
    job = service.add_job(
        name="external-disable",
        schedule=CronSchedule(kind="every", every_ms=200),
        message="hello",
        **_bound_chat(),
    )
    await service.start()
    try:
        # Disable before yielding back to the event loop. On slower Windows CI
        # a short sleep here can overrun the 200ms schedule and let the job fire
        # before the external update is written.
        external = CronService(store_path)
        updated = external.enable_job(job.id, enabled=False)
        assert updated is not None
        assert updated.enabled is False

        await asyncio.sleep(0.35)
        assert called == []
    finally:
        service.stop()


def test_remove_job_refuses_system_jobs(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    service.register_system_job(CronJob(
        id="dream",
        name="dream",
        schedule=CronSchedule(kind="cron", expr="0 */2 * * *", tz="UTC"),
        payload=CronPayload(kind="system_event"),
    ))

    result = service.remove_job("dream")

    assert result == "protected"
    assert service.get_job("dream") is not None


@pytest.mark.asyncio
async def test_start_server_not_jobs(tmp_path):
    store_path = tmp_path / "cron" / "jobs.json"
    called = []
    async def on_job(job):
        called.append(job.name)

    service = CronService(store_path, on_job=on_job, max_sleep_ms=100)
    await service.start()
    assert len(service.list_jobs()) == 0

    service2 = CronService(tmp_path / "cron" / "jobs.json")
    service2.add_job(
        name="hist",
        schedule=CronSchedule(kind="every", every_ms=100),
        message="hello",
        **_bound_chat(),
    )
    assert len(service.list_jobs()) == 1
    await _wait_until(lambda: bool(called), timeout=0.8)
    assert len(called) != 0
    service.stop()


@pytest.mark.asyncio
async def test_subsecond_job_not_delayed_to_one_second(tmp_path):
    store_path = tmp_path / "cron" / "jobs.json"
    called = []

    async def on_job(job):
        called.append(job.name)

    service = CronService(store_path, on_job=on_job, max_sleep_ms=5000)
    service.add_job(
        name="fast",
        schedule=CronSchedule(kind="every", every_ms=100),
        message="hello",
        **_bound_chat(),
    )
    await service.start()
    try:
        await asyncio.sleep(0.35)
        assert called
    finally:
        service.stop()


@pytest.mark.asyncio
async def test_running_service_picks_up_external_add(tmp_path):
    """A running service should detect and execute a job added by another instance."""
    store_path = tmp_path / "cron" / "jobs.json"
    called: list[str] = []

    async def on_job(job):
        called.append(job.name)

    service = CronService(store_path, on_job=on_job, max_sleep_ms=100)
    service.add_job(
        name="heartbeat",
        schedule=CronSchedule(kind="every", every_ms=100),
        message="tick",
        **_bound_chat("heartbeat"),
    )
    await service.start()
    try:
        await asyncio.sleep(0.05)

        external = CronService(store_path)
        external.add_job(
            name="external",
            schedule=CronSchedule(kind="every", every_ms=100),
            message="ping",
            **_bound_chat("external"),
        )

        await _wait_until(lambda: "external" in called, timeout=0.8)
        assert "external" in called
    finally:
        service.stop()


@pytest.mark.asyncio
async def test_add_job_during_jobs_exec(tmp_path):
    store_path = tmp_path / "cron" / "jobs.json"
    run_once = True

    async def on_job(job):
        nonlocal run_once
        if run_once:
            service2 = CronService(store_path, on_job=lambda x: asyncio.sleep(0))
            service2.add_job(
                name="test",
                schedule=CronSchedule(kind="every", every_ms=150),
                message="tick",
                **_bound_chat("test"),
            )
            run_once = False

    service = CronService(store_path, on_job=on_job, max_sleep_ms=100)
    service.add_job(
        name="heartbeat",
        schedule=CronSchedule(kind="every", every_ms=100),
        message="tick",
        **_bound_chat("heartbeat"),
    )
    assert len(service.list_jobs()) == 1
    await service.start()
    try:
        await _wait_until(lambda: len(service.list_jobs()) == 2, timeout=0.8)
        jobs = service.list_jobs()
        assert len(jobs) == 2
        assert "test" in [j.name for j in jobs]
    finally:
        service.stop()


@pytest.mark.asyncio
async def test_external_update_preserves_run_history_records(tmp_path):
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="history",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id, force=True)

    external = CronService(store_path)
    updated = external.enable_job(job.id, enabled=False)
    assert updated is not None

    fresh = CronService(store_path)
    loaded = fresh.get_job(job.id)
    assert loaded is not None
    assert loaded.state.run_history
    assert loaded.state.run_history[0].status == "ok"

    fresh._running = True
    fresh._save_store()


def test_stale_instance_remove_preserves_external_add(tmp_path) -> None:
    """A stopped instance must not save a stale snapshot over another instance's job."""
    store_path = tmp_path / "cron" / "jobs.json"
    schedule = CronSchedule(kind="every", every_ms=60_000)
    service_a = CronService(store_path)
    service_b = CronService(store_path)

    first = service_a.add_job(
        name="first",
        schedule=schedule,
        message="first",
        **_bound_chat("first"),
    )

    # Prime service_b with a view that does not include later external changes.
    assert [job.name for job in service_b.list_jobs(include_disabled=True)] == ["first"]

    service_a.add_job(
        name="second",
        schedule=schedule,
        message="second",
        **_bound_chat("second"),
    )

    assert service_b.remove_job(first.id) == "removed"

    reloaded = CronService(store_path)
    assert [job.name for job in reloaded.list_jobs(include_disabled=True)] == ["second"]


# ── timer race regression tests ──


@pytest.mark.asyncio
async def test_timer_execution_is_not_rolled_back_by_list_jobs_reload(tmp_path):
    """list_jobs() during _on_timer should not replace the active store and re-run the same due job."""
    store_path = tmp_path / "cron" / "jobs.json"
    calls: list[str] = []

    async def on_job(job):
        calls.append(job.id)
        # Simulate frontend polling list_jobs while the timer callback is mid-execution.
        service.list_jobs(include_disabled=True)
        await asyncio.sleep(0)

    service = CronService(store_path, on_job=on_job)
    service._running = True
    service._load_store()
    service._arm_timer = lambda: None

    job = service.add_job(
        name="race",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    job.state.next_run_at_ms = max(1, int(time.time() * 1000) - 1_000)
    service._save_store()

    await service._on_timer()
    await service._on_timer()

    assert calls == [job.id]
    loaded = service.get_job(job.id)
    assert loaded is not None
    assert loaded.state.last_run_at_ms is not None
    assert loaded.state.next_run_at_ms is not None
    assert loaded.state.next_run_at_ms > loaded.state.last_run_at_ms


# ── update_job tests ──


def test_update_job_changes_name(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="old name",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    result = service.update_job(job.id, name="new name")
    assert isinstance(result, CronJob)
    assert result.name == "new name"
    assert result.payload.message == "hello"


def test_update_job_changes_schedule(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="sched",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    old_next = job.state.next_run_at_ms

    new_sched = CronSchedule(kind="every", every_ms=120_000)
    result = service.update_job(job.id, schedule=new_sched)
    assert isinstance(result, CronJob)
    assert result.schedule.every_ms == 120_000
    assert result.state.next_run_at_ms != old_next


def test_update_job_changes_message(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="msg",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="old message",
        **_bound_chat(),
    )
    result = service.update_job(job.id, message="new message")
    assert isinstance(result, CronJob)
    assert result.payload.message == "new message"


def test_update_job_changes_cron_expression(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="cron-job",
        schedule=CronSchedule(kind="cron", expr="0 9 * * *", tz="UTC"),
        message="hello",
        **_bound_chat(),
    )
    result = service.update_job(
        job.id,
        schedule=CronSchedule(kind="cron", expr="0 18 * * *", tz="UTC"),
    )
    assert isinstance(result, CronJob)
    assert result.schedule.expr == "0 18 * * *"
    assert result.state.next_run_at_ms is not None


def test_update_job_not_found(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    result = service.update_job("nonexistent", name="x")
    assert result == "not_found"


def test_update_job_rejects_system_job(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    service.register_system_job(CronJob(
        id="dream",
        name="dream",
        schedule=CronSchedule(kind="cron", expr="0 */2 * * *", tz="UTC"),
        payload=CronPayload(kind="system_event"),
    ))
    result = service.update_job("dream", name="hacked")
    assert result == "protected"
    assert service.get_job("dream").name == "dream"


def test_update_job_validates_schedule(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="validate",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    with pytest.raises(ValueError, match="unknown timezone"):
        service.update_job(
            job.id,
            schedule=CronSchedule(kind="cron", expr="0 9 * * *", tz="Bad/Zone"),
        )


@pytest.mark.asyncio
async def test_update_job_preserves_run_history(tmp_path) -> None:
    import asyncio
    store_path = tmp_path / "cron" / "jobs.json"
    service = CronService(store_path, on_job=lambda _: asyncio.sleep(0))
    job = service.add_job(
        name="hist",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    await service.run_job(job.id)

    result = service.update_job(job.id, name="renamed")
    assert isinstance(result, CronJob)
    assert len(result.state.run_history) == 1
    assert result.state.run_history[0].status == "ok"


def test_update_job_offline_writes_action(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="offline",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
        **_bound_chat(),
    )
    service.update_job(job.id, name="updated-offline")

    action_path = tmp_path / "cron" / "action.jsonl"
    assert action_path.exists()
    lines = [line for line in action_path.read_text().strip().split("\n") if line]
    last = json.loads(lines[-1])
    assert last["action"] == "update"
    assert last["params"]["name"] == "updated-offline"


def test_update_job_migrates_legacy_delivery_target(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    job = service.add_job(
        name="sentinel",
        schedule=CronSchedule(kind="every", every_ms=60_000),
        message="hello",
    )

    result = service.update_job(job.id, channel="telegram", to="user123")
    assert isinstance(result, CronJob)
    assert result.payload.session_key == "telegram:user123"
    assert result.payload.origin_channel == "telegram"
    assert result.payload.origin_chat_id == "user123"
    assert result.payload.channel is None
    assert result.payload.to is None
    assert result.payload.channel_meta == {}


@pytest.mark.asyncio
async def test_list_jobs_during_on_job_does_not_cause_stale_reload(tmp_path) -> None:
    """Regression: if the bot calls list_jobs (which reloads from disk) during
    on_job execution, the in-memory next_run_at_ms update must not be lost.
    Previously this caused an infinite re-trigger loop."""
    store_path = tmp_path / "cron" / "jobs.json"
    execution_count = 0

    async def on_job_that_lists(job):
        nonlocal execution_count
        execution_count += 1
        # Simulate the bot calling cron(action=list) mid-execution
        service.list_jobs()

    service = CronService(store_path, on_job=on_job_that_lists, max_sleep_ms=100)
    await service.start()

    # Add two jobs scheduled in the past so they're immediately due
    now_ms = int(time.time() * 1000)
    for name in ("job-a", "job-b"):
        service.add_job(
            name=name,
            schedule=CronSchedule(kind="every", every_ms=3_600_000),
            message="test",
            **_bound_chat(name),
        )
    # Force next_run to the past so _on_timer picks them up
    for job in service._store.jobs:
        job.state.next_run_at_ms = now_ms - 1000
    service._save_store()
    service._arm_timer()

    # Let the timer fire once
    await asyncio.sleep(0.3)
    service.stop()

    # Each job should have run exactly once, not looped
    assert execution_count == 2

    # Verify next_run_at_ms was persisted correctly (in the future)
    raw = json.loads(store_path.read_text())
    for j in raw["jobs"]:
        next_run = j["state"]["nextRunAtMs"]
        assert next_run is not None
        assert next_run > now_ms, f"Job '{j['name']}' next_run should be in the future"


@pytest.mark.asyncio
async def test_modifying_jobs_while_one_runs_does_not_cancel_or_rerun_it(tmp_path) -> None:
    """add/remove/update re-arm the timer, which cancels the tick task -- and a job's
    callback runs inside that very task, so it used to be cancelled mid-run and then
    fired a second time by the replacement tick."""
    started: list[str] = []
    release = asyncio.Event()

    async def on_job(job: CronJob) -> None:
        started.append(job.name)
        await release.wait()

    service = CronService(tmp_path / "cron" / "jobs.json", on_job=on_job)
    first = service.add_job(
        name="first",
        schedule=CronSchedule(kind="at", at_ms=int(time.time() * 1000) + 30),
        message="hello",
        **_bound_chat(),
    )
    await service.start()
    try:
        await _wait_until(lambda: started == ["first"], timeout=2.0)

        service.add_job(
            name="other",
            schedule=CronSchedule(kind="every", every_ms=3_600_000),
            message="hello",
            **_bound_chat("chat-2"),
        )
        release.set()
        await _wait_until(
            lambda: (service.get_job(first.id) is None or not service.get_job(first.id).enabled),
            timeout=2.0,
        )
        await asyncio.sleep(0.1)  # a replacement tick would have re-run it by now
    finally:
        service.stop()

    assert started == ["first"]
    run_job = service.get_job(first.id)
    assert run_job is None or run_job.state.last_status == "ok"


@pytest.mark.asyncio
async def test_transient_read_error_keeps_the_store_and_the_jobs(tmp_path, monkeypatch) -> None:
    """Review B01: one failed read used to move jobs.json aside and drop the live jobs."""
    import errno
    from pathlib import Path

    store = tmp_path / "cron" / "jobs.json"
    service = CronService(store)
    await service.start()
    service.add_job(
        "j1", CronSchedule(kind="every", every_ms=3_600_000), "hello", **_bound_chat("x")
    )
    real_read, failures = Path.read_text, {"left": 1}

    def flaky(self, *args, **kwargs):
        if self == store and failures["left"]:
            failures["left"] -= 1
            raise OSError(errno.EMFILE, "Too many open files")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky)
    assert len(service.list_jobs()) == 1  # snapshot kept during the error
    monkeypatch.setattr(Path, "read_text", real_read)
    assert len(service.list_jobs()) == 1  # and still there afterwards
    service.add_job(
        "j2", CronSchedule(kind="every", every_ms=3_600_000), "x", **_bound_chat("x")
    )
    names = sorted(job["name"] for job in json.loads(store.read_text())["jobs"])
    assert names == ["j1", "j2"]
    assert not list(store.parent.glob("jobs.json.corrupt-*"))
    service.stop()


@pytest.mark.asyncio
async def test_timer_keeps_running_after_a_failed_store_save(tmp_path, monkeypatch) -> None:
    """Review B02: a save error in one tick used to end the timer task for good."""
    ran: list[str] = []

    async def on_job(job) -> None:
        ran.append(job.name)

    service = CronService(tmp_path / "cron" / "jobs.json", on_job=on_job, max_sleep_ms=100)
    await service.start()
    service.add_job("tick", CronSchedule(kind="every", every_ms=100), "m", **_bound_chat("x"))
    await _wait_until(lambda: len(ran) >= 1, timeout=3)

    real_write, failures = CronService._atomic_write, {"left": 1}

    def flaky(path, content):
        if failures["left"]:
            failures["left"] -= 1
            raise OSError(28, "No space left on device")
        return real_write(path, content)

    monkeypatch.setattr(CronService, "_atomic_write", staticmethod(flaky))
    await _wait_until(lambda: failures["left"] == 0, timeout=3)
    seen = len(ran)
    await _wait_until(lambda: len(ran) >= seen + 2, timeout=3)
    service.stop()


@pytest.mark.asyncio
async def test_restart_keeps_the_next_run_of_interval_jobs(tmp_path) -> None:
    """Review B03: every restart moved an `every` job to now + interval, so a job with an
    interval longer than the restart gap never ran."""
    store = tmp_path / "cron" / "jobs.json"
    first = CronService(store)
    await first.start()
    first.add_job("weekly", CronSchedule(kind="every", every_ms=7 * 24 * 3600 * 1000), "m", **_bound_chat())
    soon = int(time.time() * 1000) + 600_000  # due in ten minutes
    stored = json.loads(store.read_text())
    stored["jobs"][0]["state"]["nextRunAtMs"] = soon
    store.write_text(json.dumps(stored))
    first.stop()

    second = CronService(store)
    await second.start()
    assert second.list_jobs(include_disabled=True)[0].state.next_run_at_ms == soon
    second.stop()


@pytest.mark.asyncio
async def test_job_missed_while_down_is_due_after_restart(tmp_path) -> None:
    store = tmp_path / "cron" / "jobs.json"
    first = CronService(store)
    await first.start()
    first.add_job("daily", CronSchedule(kind="every", every_ms=86_400_000), "m", **_bound_chat())
    stored = json.loads(store.read_text())
    stored["jobs"][0]["state"]["nextRunAtMs"] = int(time.time() * 1000) - 3_600_000
    store.write_text(json.dumps(stored))
    first.stop()

    second = CronService(store)
    await second.start()
    due = second.list_jobs(include_disabled=True)[0].state.next_run_at_ms
    assert due <= int(time.time() * 1000) + 1000
    second.stop()


@pytest.mark.asyncio
async def test_system_job_registration_keeps_history_when_the_schedule_is_unchanged(tmp_path) -> None:
    service = CronService(tmp_path / "cron" / "jobs.json")
    await service.start()

    def definition() -> CronJob:
        return CronJob(
            id="dream", name="dream", schedule=CronSchedule(kind="every", every_ms=7_200_000),
            payload=CronPayload(kind="system_event"),
        )

    service.register_system_job(definition())
    registered = service._store.jobs[0]
    registered.state.last_run_at_ms = 123
    registered.state.next_run_at_ms = int(time.time() * 1000) + 3_000_000
    kept_next = registered.state.next_run_at_ms
    service._save_store()
    service.register_system_job(definition())
    again = service._store.jobs[0]
    assert (again.state.last_run_at_ms, again.state.next_run_at_ms) == (123, kept_next)

    changed = definition()
    changed.schedule = CronSchedule(kind="every", every_ms=3_600_000)
    service.register_system_job(changed)
    assert service._store.jobs[0].state.last_run_at_ms is None
    service.stop()


@pytest.mark.asyncio
async def test_action_log_is_kept_when_saving_the_merged_store_fails(tmp_path, monkeypatch) -> None:
    """Review N22: the log was cleared before the save, so a failed save lost the changes."""
    store = tmp_path / "cron" / "jobs.json"
    offline = CronService(store)  # not running: add_job appends to action.jsonl
    offline.add_job("queued", CronSchedule(kind="every", every_ms=3_600_000), "m", **_bound_chat())
    action_log = store.parent / "action.jsonl"
    assert action_log.read_text().strip()

    service = CronService(store)
    real_save = CronService._save_store

    def failing(self):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(CronService, "_save_store", failing)
    with pytest.raises(OSError):
        await service.start()
    assert action_log.read_text().strip(), "the queued change must still be on disk"

    monkeypatch.setattr(CronService, "_save_store", real_save)
    retry = CronService(store)
    await retry.start()
    assert [job.name for job in retry.list_jobs(include_disabled=True)] == ["queued"]
    assert action_log.read_text() == ""
    retry.stop()


@pytest.mark.asyncio
async def test_manual_job_finishing_after_stop_keeps_scheduler_stopped(tmp_path):
    entered = asyncio.Event()
    release = asyncio.Event()

    async def callback(job):
        entered.set()
        await release.wait()

    service = CronService(tmp_path / "jobs.json", on_job=callback)
    job = service.add_job("manual", CronSchedule(kind="every", every_ms=60_000), "run", **_bound_chat())
    await service.start()
    task = asyncio.create_task(service.run_job(job.id))
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        assert not await service.run_job(job.id)
        service.stop()
        release.set()
        assert await asyncio.wait_for(task, timeout=2)
        assert service._timer_task is None
        assert not service._running
        assert service.get_job(job.id).state.last_status == "ok"
    finally:
        release.set()
        service.stop()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.asyncio
async def test_slow_job_does_not_block_later_job_and_disabled_job_is_skipped(tmp_path):
    entered = asyncio.Event()
    release = asyncio.Event()
    later_ran = asyncio.Event()
    calls = []

    async def callback(job):
        calls.append(job.name)
        if job.name == "slow":
            service.enable_job(disabled.id, enabled=False)
            entered.set()
            await release.wait()
        elif job.name == "later":
            later_ran.set()

    service = CronService(tmp_path / "jobs.json", on_job=callback)
    for name in ("slow", "disabled", "later"):
        service.add_job(name, CronSchedule(kind="every", every_ms=60_000), "run", **_bound_chat(name))
    await service.start()
    try:
        jobs = {job.name: job for job in service.list_jobs()}
        disabled = jobs["disabled"]
        now = int(time.time() * 1000)
        jobs["slow"].state.next_run_at_ms = now - 1000
        disabled.state.next_run_at_ms = now - 1000
        jobs["later"].state.next_run_at_ms = now + 100
        service._save_store()
        service._arm_timer()
        await asyncio.wait_for(entered.wait(), timeout=2)
        await asyncio.wait_for(later_ran.wait(), timeout=2)
        assert calls == ["slow", "later"]
    finally:
        release.set()
        service.stop()
        await asyncio.gather(*service._scheduled_jobs.values(), return_exceptions=True)


@pytest.mark.asyncio
async def test_external_job_runs_while_manual_callback_waits(tmp_path):
    entered, release, later = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def callback(job):
        if job.name == "slow":
            entered.set()
            await release.wait()
        else:
            later.set()

    path = tmp_path / "jobs.json"
    service = CronService(path, on_job=callback, max_sleep_ms=20)
    writer = CronService(path)
    slow = writer.add_job("slow", CronSchedule(kind="every", every_ms=60_000), "run", **_bound_chat())
    await service.start()
    task = asyncio.create_task(service.run_job(slow.id))
    try:
        await asyncio.wait_for(entered.wait(), 2)
        writer.enable_job(slow.id, False)
        writer.add_job("later", CronSchedule(kind="at", at_ms=int(time.time()*1000)+100), "run", **_bound_chat())
        await asyncio.wait_for(later.wait(), 2)
        release.set()
        assert await task
        saved = writer.get_job(slow.id)
        assert not saved.enabled and saved.state.next_run_at_ms is None
        assert saved.state.last_status == "ok" and len(saved.state.run_history) == 1
    finally:
        release.set()
        await task
        service.stop()
