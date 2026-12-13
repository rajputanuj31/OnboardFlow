"""The free demo: the server's OpenAI key answers questions about one repository only.

Every other repository needs the visitor's own key, sent per request in the `X-OpenAI-Key`
header and never stored or logged. Server-key spend is capped per UTC day
(`demo.daily_budget_usd`) from the costs recorded on each answer.
"""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from onboardflow.db.models import Message, Repo
from onboardflow.settings import Settings

router = APIRouter(tags=["demo"])

SERVER = "server"
USER = "user"


class DemoOut(BaseModel):
    repo: str | None  # owner/name answered without a key, or None if there is no demo
    available: bool  # False once today's budget is used up (or the server has no key)


def is_demo_repo(settings: Settings, repo: Repo) -> bool:
    demo = settings.demo.repo.strip().lower()
    return bool(demo) and f"{repo.owner}/{repo.name}".lower() == demo


async def server_spend_today(sessions: async_sessionmaker[AsyncSession]) -> float:
    start = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    async with sessions() as session:
        spent = await session.scalar(
            select(func.coalesce(func.sum(Message.cost_usd), 0)).where(
                Message.paid_by == SERVER, Message.created_at >= start
            )
        )
    return float(spent or 0)


async def demo_available(request: Request) -> bool:
    settings: Settings = request.app.state.settings
    if request.app.state.chat_model is None or not settings.demo.repo.strip():
        return False
    spent = await server_spend_today(request.app.state.sessions)
    return spent < settings.demo.daily_budget_usd


@router.get("/demo")
async def get_demo(request: Request) -> DemoOut:
    settings: Settings = request.app.state.settings
    repo = settings.demo.repo.strip() or None
    return DemoOut(repo=repo, available=await demo_available(request))
