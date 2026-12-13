"""FastAPI application factory.

Run locally with:  uv run uvicorn onboardflow.main:create_app --factory --reload
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from onboardflow import __version__
from onboardflow.agent.llm import OpenAIChatModel
from onboardflow.db.session import make_engine, make_sessionmaker
from onboardflow.github import GitHubClient
from onboardflow.ratelimit import RateLimiter
from onboardflow.routers import demo, health, repos, snapshots, threads
from onboardflow.settings import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    logging.basicConfig(level=settings.log_level.upper())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Shared, long-lived clients. Nothing connects until first use, so the app
        # starts even if Postgres is down; /health/ready reports that.
        engine = make_engine(settings)
        http = httpx.AsyncClient(timeout=settings.github.timeout_s)
        app.state.settings = settings
        app.state.db_engine = engine
        app.state.sessions = make_sessionmaker(engine)
        app.state.http = http
        app.state.github = GitHubClient(http, settings.github)
        key = settings.openai_api_key
        # The server's key (demo repo only, see routers/threads.py) and, for visitors' own
        # keys, a factory that builds a client per request; their keys are never stored.
        app.state.chat_model = (
            OpenAIChatModel(key.get_secret_value(), settings.openai.timeout_s) if key else None
        )
        app.state.model_factory = lambda user_key: OpenAIChatModel(
            user_key, settings.openai.timeout_s
        )
        app.state.demo_limiter = RateLimiter(settings.demo.questions_per_hour, 3600)
        app.state.repo_limiter = RateLimiter(settings.ingest.repo_adds_per_hour, 3600)
        try:
            yield
        finally:
            await http.aclose()
            await engine.dispose()

    app = FastAPI(title="OnboardFlow", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(health.router)
    app.include_router(repos.router)
    app.include_router(snapshots.router)
    app.include_router(threads.router)
    app.include_router(demo.router)
    return app
