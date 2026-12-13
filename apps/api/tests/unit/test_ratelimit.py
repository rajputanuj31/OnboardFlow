from __future__ import annotations

import asyncio

from onboardflow.ratelimit import RateLimiter
from onboardflow.worker import Worker


def test_limit_per_key_within_a_sliding_window() -> None:
    now = [0.0]
    limiter = RateLimiter(limit=2, window_s=60, clock=lambda: now[0])
    assert limiter.hit("a") is None
    assert limiter.hit("a") is None
    assert limiter.hit("a") == 60.0  # full: the oldest hit frees up in 60 s
    assert limiter.hit("b") is None  # other visitors are independent
    now[0] = 30.0
    assert limiter.hit("a") == 30.0
    now[0] = 60.0
    assert limiter.hit("a") is None  # the first two hits have left the window


def test_worker_maintenance_runs_on_its_interval() -> None:
    calls: list[int] = []

    async def maintenance() -> None:
        calls.append(1)

    async def scenario() -> None:
        worker = Worker(None, None, {}, maintenance, maintenance_interval_s=3600)  # type: ignore[arg-type]
        await worker.maintain_if_due()
        await worker.maintain_if_due()  # not due again yet
        worker._next_maintenance = 0
        await worker.maintain_if_due()

    asyncio.run(scenario())
    assert len(calls) == 2


def test_failing_maintenance_does_not_stop_the_worker() -> None:
    async def broken() -> None:
        raise RuntimeError("disk on fire")

    worker = Worker(None, None, {}, broken)  # type: ignore[arg-type]
    asyncio.run(worker.maintain_if_due())  # logged, not raised
