"""Health endpoints.

- ``GET /health``: liveness. 200 whenever the process can serve requests.
- ``GET /health/ready``: readiness. Checks Postgres; 200 if reachable, 503 otherwise, with
  per-dependency detail.

Errors are reported by exception type only: driver messages can contain hostnames
or connection strings, and this endpoint is public.
"""

from __future__ import annotations

import time
from typing import Literal

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

router = APIRouter(tags=["health"])


class CheckResult(BaseModel):
    ok: bool
    latency_ms: float
    error: str | None = None


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ok", "degraded"]
    checks: dict[str, CheckResult]


async def check_postgres(engine: AsyncEngine) -> CheckResult:
    started = time.perf_counter()
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception as exc:
        return CheckResult(ok=False, latency_ms=_elapsed_ms(started), error=type(exc).__name__)
    return CheckResult(ok=True, latency_ms=_elapsed_ms(started))


@router.get("/health")
async def liveness() -> LivenessResponse:
    return LivenessResponse()


@router.get(
    "/health/ready",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def readiness(request: Request, response: Response) -> ReadinessResponse:
    checks = {"postgres": await check_postgres(request.app.state.db_engine)}
    healthy = all(check.ok for check in checks.values())
    if not healthy:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status="ok" if healthy else "degraded", checks=checks)


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)
