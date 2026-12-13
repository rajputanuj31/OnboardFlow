"""Conversations about a snapshot, answered by the agent and streamed over SSE.

Ownership: the first thread a browser creates sets an `of_owner` cookie holding a random
256-bit token (HttpOnly, SameSite=Lax, Secure outside local dev). Only its sha256 is stored.
Every thread endpoint returns 404, not 403, for threads the caller does not own, so thread
ids cannot be probed.

History is loaded from the database; the client never sends it (it cannot be spoofed).

Whose OpenAI key: a visitor may send their own in the `X-OpenAI-Key` header; it is used for
that request only (plus the history compaction it triggers) and is never stored or logged.
Without one, the server's key answers questions about the demo repository only, within a
per-visitor rate limit and a daily budget (see routers/demo.py). Each answer records who
paid (`paid_by`).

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
import re
import secrets
import time
import uuid
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from typing import Any

import openai
from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, JsonValue
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from onboardflow.agent.graph import ANSWER_GRAPH, Deps, prompt_version
from onboardflow.agent.history import compact, history_items
from onboardflow.agent.llm import ChatModel
from onboardflow.agent.loop import AgentOutcome, Spend, args_preview
from onboardflow.db.models import Message, MessageStatus, Repo, Snapshot, SnapshotStatus, Thread
from onboardflow.ingest.cleanup import requeue, touch
from onboardflow.ingest.pipeline import checkout_dir
from onboardflow.ratelimit import RateLimiter, client_ip
from onboardflow.routers.demo import SERVER, USER, is_demo_repo, server_spend_today
from onboardflow.settings import Environment, Settings
from onboardflow.tools.code import CodeTools

log = logging.getLogger(__name__)
router = APIRouter(tags=["threads"])

OWNER_COOKIE = "of_owner"
HEARTBEAT_S = 15.0
_BACKGROUND: set[asyncio.Task[Any]] = set()  # strong refs for fire-and-forget work
LIST_LIMIT = 50  # threads shown in the sidebar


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


class ToolStepOut(BaseModel):
    """One tool call the agent made for an answer (from the saved trace)."""

    name: str
    args: dict[str, JsonValue]
    error: bool = False
    truncated: bool = False
    repeat: bool = False  # same call as an earlier one; answered from memory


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
    steps: list[ToolStepOut]
    created_at: datetime


def _steps(trace: list[dict[str, Any]] | None) -> list[ToolStepOut]:
    steps: list[ToolStepOut] = []
    for entry in trace or []:
        if entry.get("kind") != "tool" or entry.get("skipped"):
            continue
        steps.append(
            ToolStepOut(
                name=str(entry.get("name", "")),
                args=args_preview(str(entry.get("args") or "")),
                error=bool(entry.get("error")),
                truncated=bool(entry.get("truncated")),
                repeat=bool(entry.get("repeat")),
            )
        )
    return steps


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
        requeued = await requeue(session, snapshot.id, settings.worker.max_attempts)
        if snapshot.status == SnapshotStatus.READY:
            token = request.cookies.get(OWNER_COOKIE) or secrets.token_urlsafe(32)
            thread = Thread(snapshot_id=snapshot.id, owner_token_hash=_hash(token))
            session.add(thread)
            await touch(session, snapshot.id)
            await session.flush()
            await session.refresh(thread)
    if requeued:
        raise HTTPException(status.HTTP_409_CONFLICT, REDOWNLOADING)
    if snapshot.status != SnapshotStatus.READY:
        raise HTTPException(status.HTTP_409_CONFLICT, "Snapshot is not ready yet.")
    response.set_cookie(
        OWNER_COOKIE,
        token,
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        samesite="lax",
        secure=settings.environment not in (Environment.LOCAL, Environment.TEST),
    )
    return _thread_out(thread, snapshot, repo)


@router.get("/threads")
async def list_threads(request: Request) -> list[ThreadOut]:
    """The caller's own threads (by owner cookie), most recently active first."""
    owner = _owner_hash(request)
    if owner is None:
        return []
    last_active = (
        select(func.max(Message.created_at))
        .where(Message.thread_id == Thread.id)
        .correlate(Thread)
        .scalar_subquery()
    )
    async with request.app.state.sessions() as session:
        rows = (
            await session.execute(
                select(Thread, Snapshot, Repo)
                .join(Snapshot, Snapshot.id == Thread.snapshot_id)
                .join(Repo, Repo.id == Snapshot.repo_id)
                .where(Thread.owner_token_hash == owner)
                .order_by(func.coalesce(last_active, Thread.created_at).desc())
                .limit(LIST_LIMIT)
            )
        ).all()
    return [_thread_out(thread, snapshot, repo) for thread, snapshot, repo in rows]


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
                steps=_steps(m.tool_trace),
                created_at=m.created_at,
            )
            for m in messages
        ]
    return ThreadDetailOut(**_thread_out(thread, snapshot, repo).model_dump(), messages=out)


@router.post(
    "/threads/{thread_id}/messages",
    responses={400: {}, 403: {}, 404: {}, 409: {}, 413: {}, 429: {}, 503: {}},
)
async def ask(thread_id: uuid.UUID, body: AskIn, request: Request) -> StreamingResponse:
    settings: Settings = request.app.state.settings
    sessions: async_sessionmaker[AsyncSession] = request.app.state.sessions
    question = body.content.strip()
    if len(question) > settings.agent.max_question_chars:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Questions are limited to {settings.agent.max_question_chars} characters.",
        )
    thread, snapshot, repo = await _owned(sessions, thread_id, request)
    model, paid_by = await _choose_model(request, settings, repo)
    root = checkout_dir(settings.ingest.data_dir, repo.id, snapshot.commit_sha)
    if snapshot.status != SnapshotStatus.READY or not await asyncio.to_thread(root.is_dir):
        async with sessions.begin() as session:
            requeued = await requeue(
                session,
                snapshot.id,
                settings.worker.max_attempts,
                from_statuses=(SnapshotStatus.EXPIRED, SnapshotStatus.READY),
            )
        if requeued:
            detail = REDOWNLOADING
        elif snapshot.status == SnapshotStatus.FAILED:
            detail = "Downloading this repository failed; retry it and ask again."
        else:
            detail = "This repository is still being downloaded."
        raise HTTPException(status.HTTP_409_CONFLICT, detail)

    recent = await _recent(sessions, thread, settings.agent.history_turns)
    async with sessions.begin() as session:
        await touch(session, snapshot.id)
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
        _stream(
            request, sessions, settings, model, paid_by, tools, thread, question, recent, context
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── whose key pays ──

KEY_HEADER = "X-OpenAI-Key"
_KEY_RE = re.compile(r"sk-[A-Za-z0-9_\-]{20,300}")
REDOWNLOADING = (
    "This repository's files were cleaned up after a while unused and are being downloaded "
    "again. Try again in a few seconds."
)
DEMO_LIMIT = "Demo limit reached, add your own key to keep asking."


async def _choose_model(request: Request, settings: Settings, repo: Repo) -> tuple[ChatModel, str]:
    """The visitor's key if they sent one; else the server's key, for the demo repo only."""
    user_key = request.headers.get(KEY_HEADER, "").strip()
    if user_key:
        if not _KEY_RE.fullmatch(user_key):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "That does not look like an OpenAI API key (they start with sk-).",
            )
        factory: Callable[[str], ChatModel] = request.app.state.model_factory
        return factory(user_key), USER
    server: ChatModel | None = request.app.state.chat_model
    if server is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "This server has no OpenAI key; add your own key to ask questions.",
        )
    if not is_demo_repo(settings, repo):
        demo = settings.demo.repo.strip()
        hint = f" Without a key you can try the demo repository, {demo}." if demo else ""
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Questions about this repository need your own OpenAI key.{hint}",
        )
    if await server_spend_today(request.app.state.sessions) >= settings.demo.daily_budget_usd:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, DEMO_LIMIT)
    limiter: RateLimiter = request.app.state.demo_limiter
    retry_after = limiter.hit(client_ip(request))
    if retry_after is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            DEMO_LIMIT,
            headers={"Retry-After": str(round(retry_after))},
        )
    return server, SERVER


def _public_error(exc: BaseException, paid_by: str) -> str:
    """What the visitor sees. Provider messages are never passed through: they can echo
    part of the key."""
    if paid_by == USER:
        if isinstance(exc, openai.AuthenticationError):
            return "Your OpenAI key was rejected. Check it and try again."
        if isinstance(exc, openai.RateLimitError):
            if getattr(exc, "code", None) == "insufficient_quota":
                return "Your OpenAI account has run out of credit."
            return "OpenAI is rate limiting your key; try again in a moment."
        if isinstance(exc, openai.PermissionDeniedError | openai.NotFoundError):
            return "Your OpenAI key cannot use the model this app needs."
    return f"Something went wrong while answering. Please try again. ({type(exc).__name__})"


def _log_failure(what: str, thread_id: uuid.UUID, exc: BaseException) -> None:
    if isinstance(exc, openai.APIError):  # type and status only: messages can echo the key
        log.warning(
            "%s failed for thread %s: %s (status %s)",
            what,
            thread_id,
            type(exc).__name__,
            getattr(exc, "status_code", None),
        )
    else:
        log.error("%s failed for thread %s", what, thread_id, exc_info=exc)


# ── streaming ──


def _sse(event: dict[str, Any]) -> str:
    return f"event: {event['type']}\ndata: {json.dumps(event, default=str)}\n\n"


async def _stream(
    request: Request,
    sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
    model: ChatModel,
    paid_by: str,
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
    spend = Spend()  # survives cancellation, unlike the graph state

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
                spend=spend,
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
            sessions,
            settings,
            thread,
            outcome.answer,
            outcome_status,
            paid_by,
            spend,
            state,
            started,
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
                "cost_usd": round(spend.cost_usd, 6),
                "latency_ms": round((time.monotonic() - started) * 1000),
            }
        )
        _spawn(_maybe_compact(sessions, settings, model, thread.id))
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        _log_failure("answer", thread.id, exc)
        outcome_status = MessageStatus.ERROR
        yield _sse({"type": "error", "message": _public_error(exc, paid_by)})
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
                    paid_by,
                    spend,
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
    paid_by: str,
    spend: Spend,
    state: dict[str, Any] | None,
    started: float,
) -> uuid.UUID:
    # A stopped or failed answer has no outcome, but every finished model call is in `spend`,
    # so it still counts toward the demo's daily cap.
    outcome: AgentOutcome | None = (state or {}).get("outcome")
    usage = outcome.usage if outcome else spend.usage
    message = Message(
        thread_id=thread.id,
        role="assistant",
        content=content,
        status=message_status,
        route=(state or {}).get("route"),
        paid_by=paid_by,
        model=settings.agent.model,
        prompt_version=prompt_version(),
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cached_tokens=usage.cached_tokens,
        cost_usd=round(spend.cost_usd, 6),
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
    except Exception as exc:
        _log_failure("history compaction", thread_id, exc)
