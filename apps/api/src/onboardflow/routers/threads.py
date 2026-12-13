"""Conversations about a snapshot, answered by the agent and streamed over SSE.

Ownership: the first thread a browser creates sets an `of_owner` cookie holding a random
256-bit token (HttpOnly, SameSite=Lax, Secure outside local dev). Only its sha256 is stored.
Every thread endpoint returns 404, not 403, for threads the caller does not own, so thread
ids cannot be probed.

History is loaded from the database; the client never sends it (it cannot be spoofed).

Streaming: the agent runs in its own task and pushes events to a queue that the SSE
response drains. If the client disconnects, the task is cancelled at once (no further model
calls are made or paid for) and the partial answer is saved with status `cancelled`.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from onboardflow.agent.graph import ANSWER_GRAPH, Deps, prompt_version
from onboardflow.agent.history import compact, history_items
from onboardflow.agent.llm import ChatModel
from onboardflow.agent.loop import AgentOutcome
from onboardflow.db.models import Message, MessageStatus, Repo, Snapshot, SnapshotStatus, Thread
from onboardflow.ingest.pipeline import checkout_dir
from onboardflow.settings import Environment, Settings
from onboardflow.tools.code import CodeTools

log = logging.getLogger(__name__)
router = APIRouter(tags=["threads"])

OWNER_COOKIE = "of_owner"
HEARTBEAT_S = 15.0
_BACKGROUND: set[asyncio.Task[Any]] = set()  # strong refs for fire-and-forget work


# ── schemas ──


class CreateThreadIn(BaseModel):
    snapshot_id: uuid.UUID


class ThreadOut(BaseModel):
    id: uuid.UUID
    snapshot_id: uuid.UUID
    repo: str
    commit_sha: str
    title: str | None
    created_at: datetime


class MessageOut(BaseModel):
    id: uuid.UUID
    role: str
    content: str
    status: MessageStatus
    route: str | None
    cost_usd: float | None
    latency_ms: int | None
    tool_calls: int | None
    files_read: list[str] | None
    created_at: datetime


class ThreadDetailOut(ThreadOut):
    messages: list[MessageOut]


class AskIn(BaseModel):
    content: str = Field(min_length=1)


# ── ownership ──


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _owner_hash(request: Request) -> str | None:
    token = request.cookies.get(OWNER_COOKIE)
    return _hash(token) if token else None


async def _owned(
    sessions: async_sessionmaker[AsyncSession], thread_id: uuid.UUID, request: Request
) -> tuple[Thread, Snapshot, Repo]:
    owner = _owner_hash(request)
    async with sessions() as session:
        row = (
            await session.execute(
                select(Thread, Snapshot, Repo)
                .join(Snapshot, Snapshot.id == Thread.snapshot_id)
                .join(Repo, Repo.id == Snapshot.repo_id)
                .where(Thread.id == thread_id)
            )
        ).first()
    if row is None or owner is None or not secrets.compare_digest(row[0].owner_token_hash, owner):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Thread not found.")
    return row[0], row[1], row[2]


def _thread_out(thread: Thread, snapshot: Snapshot, repo: Repo) -> ThreadOut:
    return ThreadOut(
        id=thread.id,
        snapshot_id=snapshot.id,
        repo=f"{repo.owner}/{repo.name}",
        commit_sha=snapshot.commit_sha,
        title=thread.title,
        created_at=thread.created_at,
    )


# ── endpoints ──


@router.post("/threads", status_code=status.HTTP_201_CREATED, responses={404: {}, 409: {}})
async def create_thread(body: CreateThreadIn, request: Request, response: Response) -> ThreadOut:
    settings: Settings = request.app.state.settings
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    async with sessions.begin() as session:
        row = (
            await session.execute(
                select(Snapshot, Repo)
                .join(Repo, Repo.id == Snapshot.repo_id)
                .where(Snapshot.id == body.snapshot_id)
            )
        ).first()
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot not found.")
        snapshot, repo = row[0], row[1]
        if snapshot.status != SnapshotStatus.READY:
            raise HTTPException(status.HTTP_409_CONFLICT, "Snapshot is not ready yet.")
        token = request.cookies.get(OWNER_COOKIE) or secrets.token_urlsafe(32)
        thread = Thread(snapshot_id=snapshot.id, owner_token_hash=_hash(token))
        session.add(thread)
        await session.flush()
        await session.refresh(thread)
    response.set_cookie(
        OWNER_COOKIE,
        token,
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        samesite="lax",
        secure=settings.environment not in (Environment.LOCAL, Environment.TEST),
    )
    return _thread_out(thread, snapshot, repo)


@router.get("/threads/{thread_id}", responses={404: {}})
async def get_thread(thread_id: uuid.UUID, request: Request) -> ThreadDetailOut:
    thread, snapshot, repo = await _owned(request.app.state.sessions, thread_id, request)
    async with request.app.state.sessions() as session:
        messages = (
            await session.execute(
                select(Message).where(Message.thread_id == thread.id).order_by(Message.created_at)
            )
        ).scalars()
        out = [
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                status=m.status,
                route=m.route,
                cost_usd=float(m.cost_usd) if m.cost_usd is not None else None,
                latency_ms=m.latency_ms,
                tool_calls=m.tool_calls,
                files_read=m.files_read,
                created_at=m.created_at,
            )
            for m in messages
        ]
    return ThreadDetailOut(**_thread_out(thread, snapshot, repo).model_dump(), messages=out)


@router.post("/threads/{thread_id}/messages", responses={404: {}, 409: {}, 413: {}, 503: {}})
async def ask(thread_id: uuid.UUID, body: AskIn, request: Request) -> StreamingResponse:
    settings: Settings = request.app.state.settings
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    model: ChatModel | None = request.app.state.chat_model
    if model is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "No model API key is configured.")
    question = body.content.strip()
    if len(question) > settings.agent.max_question_chars:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Questions are limited to {settings.agent.max_question_chars} characters.",
        )
    thread, snapshot, repo = await _owned(sessions, thread_id, request)
    root = checkout_dir(settings.ingest.data_dir, repo.id, snapshot.commit_sha)
    if not await asyncio.to_thread(root.is_dir):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Snapshot files are missing; add the repo again."
        )

    recent = await _recent(sessions, thread, settings.agent.history_turns)
    async with sessions.begin() as session:
        session.add(
            Message(
                thread_id=thread.id, role="user", content=question, status=MessageStatus.COMPLETE
            )
        )
        if thread.title is None:
            await session.execute(
                update(Thread).where(Thread.id == thread.id).values(title=question[:120])
            )

    tools = CodeTools(root, max_chars=settings.agent.tool_output_max_chars)
    context = (
        f"{repo.owner}/{repo.name} at commit {snapshot.commit_sha[:12]} "
        f"({snapshot.file_count} files)."
    )
    return StreamingResponse(
        _stream(request, sessions, settings, model, tools, thread, question, recent, context),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── streaming ──


def _sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"


async def _stream(
    request: Request,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: ChatModel,
    tools: CodeTools,
    thread: Thread,
    question: str,
    recent: list[dict[str, Any]],
    repo_context: str,
) -> AsyncIterator[str]:
    started = time.monotonic()
    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    answer_parts: list[str] = []
    result: dict[str, Any] = {}

    async def emit(event: dict[str, Any]) -> None:
        if event["type"] == "token":
            answer_parts.append(event["text"])
        elif event["type"] == "answer_reset":
            answer_parts.clear()
        await queue.put(event)

    async def run() -> None:
        try:
            deps = Deps(
                model=model,
                settings=settings.agent,
                tools=tools,
                emit=emit,
                repo_context=repo_context,
            )
            state = await ANSWER_GRAPH.ainvoke(
                {
                    "question": question,
                    "recent": recent,
                    "history": history_items(thread.summary, recent),
                },
                config={"configurable": {"deps": deps}},
            )
            result["state"] = state
        finally:
            await queue.put(None)

    task = asyncio.create_task(run())
    outcome_status = MessageStatus.CANCELLED
    try:
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=HEARTBEAT_S)
            except TimeoutError:
                yield ": heartbeat\n\n"
                continue
            if event is None:
                break
            yield _sse(event)
        await task  # re-raises an agent failure
        state = result["state"]
        outcome: AgentOutcome = state["outcome"]
        outcome_status = MessageStatus(outcome.status)
        message_id = await _save_answer(
            sessions, settings, thread, outcome.answer, outcome_status, state, started
        )
        yield _sse(
            {
                "type": "done",
                "message_id": str(message_id),
                "status": outcome.status,
                "route": state.get("route"),
                "tool_calls": outcome.tool_calls,
                "files_read": outcome.files_read,
                "usage": {
                    "input_tokens": outcome.usage.input_tokens,
                    "output_tokens": outcome.usage.output_tokens,
                    "cached_tokens": outcome.usage.cached_tokens,
                },
                "cost_usd": round(outcome.cost_usd + state.get("router_cost", 0.0), 6),
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )
        _spawn(_maybe_compact(sessions, settings, model, thread.id))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        log.exception("answer failed for thread %s", thread.id)
        outcome_status = MessageStatus.ERROR
        yield _sse(
            {
                "type": "error",
                "message": "Something went wrong while answering. "
                f"Please try again. ({type(exc).__name__})",
            }
        )
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if outcome_status in (MessageStatus.CANCELLED, MessageStatus.ERROR):
            # Runs even while this generator is being cancelled; shielded so it completes.
            save = _spawn(
                _save_answer(
                    sessions,
                    settings,
                    thread,
                    "".join(answer_parts),
                    outcome_status,
                    result.get("state"),
                    started,
                )
            )
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.shield(save)


def _spawn(coro: Any) -> asyncio.Task[Any]:
    task = asyncio.create_task(coro)
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)
    return task


async def _save_answer(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    thread: Thread,
    content: str,
    message_status: MessageStatus,
    state: dict[str, Any] | None,
    started: float,
) -> uuid.UUID:
    outcome: AgentOutcome | None = (state or {}).get("outcome")
    router_cost = (state or {}).get("router_cost", 0.0)
    message = Message(
        thread_id=thread.id,
        role="assistant",
        content=content,
        status=message_status,
        route=(state or {}).get("route"),
        model=settings.agent.model,
        prompt_version=prompt_version(),
        input_tokens=outcome.usage.input_tokens if outcome else None,
        output_tokens=outcome.usage.output_tokens if outcome else None,
        cached_tokens=outcome.usage.cached_tokens if outcome else None,
        cost_usd=round((outcome.cost_usd if outcome else 0.0) + router_cost, 6),
        latency_ms=round((time.monotonic() - started) * 1000),
        tool_calls=outcome.tool_calls if outcome else None,
        tool_trace=outcome.trace if outcome else None,
        files_read=outcome.files_read if outcome else None,
    )
    async with sessions.begin() as session:
        session.add(message)
    return message.id


async def _recent(
    sessions: async_sessionmaker[AsyncSession], thread: Thread, limit: int
) -> list[dict[str, Any]]:
    if limit == 0:
        return []
    async with sessions() as session:
        rows = (
            await session.execute(
                select(Message.role, Message.content)
                .where(Message.thread_id == thread.id, Message.content != "")
                .order_by(Message.created_at.desc())
                .limit(limit)
            )
        ).all()
    return [{"role": role, "content": content} for role, content in reversed(rows)]


async def _maybe_compact(
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: ChatModel,
    thread_id: uuid.UUID,
) -> None:
    """Fold messages older than the verbatim window into the thread summary."""
    try:
        async with sessions() as session:
            thread = await session.get(Thread, thread_id)
            total = (
                await session.execute(
                    select(func.count()).select_from(Message).where(Message.thread_id == thread_id)
                )
            ).scalar_one()
            if thread is None:
                return
            fold_until = total - settings.agent.history_turns
            if fold_until - thread.summarized_count < 4:  # compact in batches, not every turn
                return
            rows = (
                await session.execute(
                    select(Message.role, Message.content)
                    .where(Message.thread_id == thread_id)
                    .order_by(Message.created_at)
                    .offset(thread.summarized_count)
                    .limit(fold_until - thread.summarized_count)
                )
            ).all()
        summary, _, _ = await compact(
            model,
            settings.agent.summary_model,
            thread.summary,
            [{"role": r, "content": c} for r, c in rows],
        )
        async with sessions.begin() as session:
            await session.execute(
                update(Thread)
                .where(Thread.id == thread_id)
                .values(summary=summary, summarized_count=fold_until)
            )
    except Exception:
        log.warning("history compaction failed for thread %s", thread_id, exc_info=True)
