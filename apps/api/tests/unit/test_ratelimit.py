from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from starlette.requests import Request

from onboardflow.ratelimit import CLIENT_IP_HEADER, PROXY_SECRET_HEADER, RateLimiter, client_ip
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


TEST_SECRET = "proxy-secret"  # noqa: S105 - test value


def _request(headers: dict[str, str], secret: str | None = TEST_SECRET) -> Request:
    app = SimpleNamespace(
        state=SimpleNamespace(settings=SimpleNamespace(proxy_secret=secret and SecretStr(secret)))
    )
    return Request(
        {
            "type": "http",
            "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
            "client": ("10.0.0.9", 4321),  # the web server, as the API sees it
            "app": app,
        }
    )


def test_visitor_address_from_the_web_proxy_is_used_with_the_secret() -> None:
    headers = {PROXY_SECRET_HEADER: "proxy-secret", CLIENT_IP_HEADER: "203.0.113.7"}
    assert client_ip(_request(headers)) == "203.0.113.7"


@pytest.mark.parametrize(
    ("headers", "secret"),
    [
        ({CLIENT_IP_HEADER: "203.0.113.7"}, "proxy-secret"),  # no secret sent
        ({PROXY_SECRET_HEADER: "guess", CLIENT_IP_HEADER: "203.0.113.7"}, "proxy-secret"),
        ({PROXY_SECRET_HEADER: "proxy-secret", CLIENT_IP_HEADER: "203.0.113.7"}, None),
        ({PROXY_SECRET_HEADER: "proxy-secret", CLIENT_IP_HEADER: "not-an-ip"}, "proxy-secret"),
        ({"X-Forwarded-For": "203.0.113.7"}, "proxy-secret"),  # anyone can send this
    ],
    ids=["no-secret", "wrong-secret", "not-configured", "bad-address", "forwarded-for"],
)
def test_claimed_address_is_ignored_without_the_secret(
    headers: dict[str, str], secret: str | None
) -> None:
    assert client_ip(_request(headers, secret)) == "10.0.0.9"
