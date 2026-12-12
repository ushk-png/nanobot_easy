"""P2-19: an exception outside job execution must not leave the cron timer unarmed."""

import asyncio
import time

import pytest

from nanobot.cron.service import CronService


async def _wait_until(predicate, *, timeout: float = 2.0, interval: float = 0.01) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(interval)
    assert predicate()


@pytest.fixture(autouse=True)
def _short_retry_pause(monkeypatch) -> None:
    monkeypatch.setattr("nanobot.cron.service._TIMER_FAILURE_RETRY_S", 0.02)


async def _started_service(tmp_path) -> CronService:
    service = CronService(tmp_path / "cron" / "jobs.json", max_sleep_ms=20)
    await service.start()
    return service


@pytest.mark.asyncio
async def test_timer_is_rearmed_after_store_load_fails_once(tmp_path) -> None:
    service = await _started_service(tmp_path)
    real_load = service._load_store
    calls: list[int] = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("store load failed")
        return real_load(*args, **kwargs)

    service._load_store = flaky
    service._arm_timer()
    try:
        # The first tick fails; the timer must still tick again afterwards.
        await _wait_until(lambda: len(calls) >= 3)
    finally:
        service.stop()


@pytest.mark.asyncio
async def test_timer_is_rearmed_after_next_wake_calculation_fails_once(tmp_path) -> None:
    service = await _started_service(tmp_path)
    real_wake = service._get_next_wake_ms
    calls: list[int] = []

    def flaky():
        calls.append(1)
        if len(calls) == 2:  # the arm inside the first tick
            raise RuntimeError("next wake failed")
        return real_wake()

    service._get_next_wake_ms = flaky
    service._arm_timer()
    try:
        await _wait_until(lambda: len(calls) >= 4)
    finally:
        service.stop()


@pytest.mark.asyncio
async def test_failure_is_logged_with_traceback(tmp_path, monkeypatch) -> None:
    # Record the logger call directly: other tests switch the "nanobot" loguru namespace off
    # globally, so a sink added here would see nothing depending on test order.
    import sys

    from nanobot.cron import service as cron_service

    logged: list[tuple[str, BaseException | None]] = []

    class _RecordingLogger:
        def __getattr__(self, name):
            return lambda *args, **kwargs: None

        def exception(self, message, *args, **kwargs):
            logged.append((message, sys.exc_info()[1]))

    monkeypatch.setattr(cron_service, "logger", _RecordingLogger())
    service = await _started_service(tmp_path)
    real_load = service._load_store
    seen: list[int] = []

    def flaky(*args, **kwargs):
        seen.append(1)
        if len(seen) == 1:
            raise RuntimeError("store load failed")
        return real_load(*args, **kwargs)

    service._load_store = flaky
    service._arm_timer()
    try:
        await _wait_until(lambda: len(seen) >= 2)
    finally:
        service.stop()

    assert any(
        isinstance(error, RuntimeError) and "store load failed" in str(error) for _, error in logged
    )


@pytest.mark.asyncio
async def test_stopped_service_is_not_rearmed_after_a_failure(tmp_path) -> None:
    service = await _started_service(tmp_path)
    calls: list[int] = []

    def failing(*args, **kwargs):
        calls.append(1)
        service._running = False  # stopped while the tick was failing
        raise RuntimeError("store load failed")

    service._load_store = failing
    service._arm_timer()
    await _wait_until(lambda: len(calls) >= 1)
    await asyncio.sleep(0.15)

    assert len(calls) == 1
    service.stop()


@pytest.mark.asyncio
async def test_cancelling_the_timer_still_cancels(tmp_path) -> None:
    service = await _started_service(tmp_path)
    task = service._timer_task
    assert task is not None

    service.stop()
    with pytest.raises(asyncio.CancelledError):
        await task



@pytest.mark.asyncio
async def test_persistent_failure_retries_slowly_instead_of_spinning(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("nanobot.cron.service._TIMER_FAILURE_RETRY_S", 0.2)
    service = await _started_service(tmp_path)
    calls: list[int] = []

    def failing(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("store load failed")

    service._load_store = failing
    service._arm_timer()
    try:
        await asyncio.sleep(0.7)
    finally:
        service.stop()

    # Without a pause this loop runs thousands of times in 0.7 s.
    assert 1 <= len(calls) <= 6


@pytest.mark.asyncio
async def test_persistent_next_wake_failure_does_not_kill_the_timer(tmp_path) -> None:
    service = await _started_service(tmp_path)
    calls: list[int] = []

    def failing():
        calls.append(1)
        raise RuntimeError("next wake failed")

    service._get_next_wake_ms = failing
    service._arm_timer()
    try:
        await _wait_until(lambda: len(calls) >= 3)
    finally:
        service.stop()
