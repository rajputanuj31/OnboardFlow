from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from onboardflow.main import create_app
from onboardflow.routers import health
from onboardflow.routers.health import CheckResult
from onboardflow.settings import Settings
from tests.unit.constants import TEST_DB_URL


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def _fixed_check(result: CheckResult) -> Callable[..., Awaitable[CheckResult]]:
    async def check(*_args: object) -> CheckResult:
        return result

    return check


def test_liveness(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_ready_when_all_dependencies_up(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health, "check_postgres", _fixed_check(CheckResult(ok=True, latency_ms=1)))

    response = client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert set(body["checks"]) == {"postgres"}


def test_not_ready_when_a_dependency_is_down(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        health,
        "check_postgres",
        _fixed_check(CheckResult(ok=False, latency_ms=1, error="ConnectError")),
    )

    response = client.get("/health/ready")

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "degraded"
    assert body["checks"]["postgres"] == {"ok": False, "latency_ms": 1.0, "error": "ConnectError"}


async def test_postgres_check_reports_error_type_without_secrets() -> None:
    # Port 1 on loopback refuses connections immediately: no real database needed.
    engine = create_async_engine(TEST_DB_URL, connect_args={"timeout": 1})
    try:
        result = await health.check_postgres(engine)
    finally:
        await engine.dispose()

    assert result.ok is False
    assert result.error is not None
    assert "s3cret-pw" not in result.error
    assert "127.0.0.1" not in result.error
