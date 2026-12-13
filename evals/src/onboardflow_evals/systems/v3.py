"""v3, measured end to end over its real HTTP API (API server + worker as subprocesses).

Unlike v2, v3 can ingest the exact commit each item refers to (`POST /repos` with
`commit`), so popular-repo benchmarks are evaluated against the code they were written for.
Every item gets a fresh thread, so questions are independent.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
from pathlib import Path
from typing import Any, Self

import httpx

from onboardflow_evals.datasets import Item, render_question
from onboardflow_evals.paths import extract_paths
from onboardflow_evals.systems.base import SystemOutput

_EST_COST_PER_QUESTION = 0.03  # observed ~$0.013 on a requests question; padded


class V3System:
    name = "v3"

    def __init__(
        self,
        api_dir: Path,
        port: int,
        concurrency: int,
        log_dir: Path,
        github_token: str | None = None,
    ) -> None:
        self.github_token = github_token
        self.api_dir = api_dir
        self.base_url = f"http://127.0.0.1:{port}"
        self.port = port
        self.concurrency = concurrency
        self.log_dir = log_dir
        self._procs: list[asyncio.subprocess.Process] = []
        self._snapshots: dict[tuple[str, str], str] = {}
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._http = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(300.0))

    async def __aenter__(self) -> Self:
        self.log_dir.mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
        env["LOG_LEVEL"] = "WARNING"
        # Server-owned GitHub metadata lookups (pinning many commits) need the authenticated
        # rate limit; the API still rejects non-public repos regardless of the token.
        if self.github_token:
            env["GITHUB__TOKEN"] = self.github_token
        for name, args in (
            (
                "api",
                [
                    "uvicorn",
                    "onboardflow.main:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(self.port),
                    "--log-level",
                    "warning",
                ],
            ),
            ("worker", ["python", "-m", "onboardflow.worker"]),
        ):
            log = (self.log_dir / f"v3-{name}.log").open("ab")
            self._procs.append(
                await asyncio.create_subprocess_exec(
                    "uv",
                    "--directory",
                    str(self.api_dir),
                    "run",
                    *args,
                    env=env,
                    stdout=log,
                    stderr=asyncio.subprocess.STDOUT,
                )
            )
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            with contextlib.suppress(httpx.TransportError):
                if (await self._http.get("/health")).status_code == 200:
                    return self
            await asyncio.sleep(0.5)
        raise TimeoutError(f"v3 API did not start; see {self.log_dir / 'v3-api.log'}")

    async def __aexit__(self, *exc: object) -> None:
        for proc in self._procs:
            if proc.returncode is None:
                proc.terminate()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(proc.wait(), timeout=10)
        await self._http.aclose()

    async def snapshot(self, repo: str, commit: str) -> str:
        key = (repo, commit)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            if key in self._snapshots:
                return self._snapshots[key]
            response = await self._http.post(
                "/repos", json={"url": f"https://github.com/{repo}", "commit": commit}
            )
            response.raise_for_status()
            snap = response.json()
            deadline = time.monotonic() + 600
            while snap["status"] not in ("ready", "failed"):
                if time.monotonic() > deadline:
                    raise TimeoutError(f"ingest of {repo}@{commit} timed out")
                await asyncio.sleep(1)
                snap = (await self._http.get(f"/snapshots/{snap['id']}")).json()
            if snap["status"] == "failed":
                raise RuntimeError(f"ingest of {repo}@{commit} failed: {snap['error']}")
            self._snapshots[key] = snap["id"]
            return str(snap["id"])

    async def answer(self, item: Item) -> SystemOutput:
        started = time.perf_counter()
        snapshot_id = await self.snapshot(item.repo, item.commit)
        async with httpx.AsyncClient(
            base_url=self.base_url, timeout=httpx.Timeout(300.0)
        ) as client:
            thread = (await client.post("/threads", json={"snapshot_id": snapshot_id})).json()
            parts: list[str] = []
            trace: list[str] = []
            done: dict[str, Any] = {}
            error: str | None = None
            async with client.stream(
                "POST", f"/threads/{thread['id']}/messages", json={"content": render_question(item)}
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode(errors="replace")[:300]
                    return SystemOutput(
                        item_id=item.id,
                        system=self.name,
                        error=f"HTTP {response.status_code}: {body}",
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    kind = event["type"]
                    if kind == "token":
                        parts.append(event["text"])
                    elif kind == "answer_reset":
                        parts.clear()
                    elif kind == "tool_call":
                        trace.append(f"{event['name']}({json.dumps(event.get('args', {}))})")
                    elif kind == "error":
                        error = event["message"]
                    elif kind == "done":
                        done = event
        answer = "".join(parts).strip()
        usage = done.get("usage", {})
        return SystemOutput(
            item_id=item.id,
            system=self.name,
            answer=answer,
            files=extract_paths(answer),
            tool_trace=trace,
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            cost_usd=float(done.get("cost_usd", 0.0)),
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            stop_reason=done.get("status"),
            error=error,
        )

    def estimate_cost_usd(self, items: list[Item]) -> float:
        return len(items) * _EST_COST_PER_QUESTION
