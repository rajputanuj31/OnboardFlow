"""Route a message: answer it (qa), ask a clarifying question, or politely decline.

Runs on a small, cheap model. Any failure falls back to `qa`: the router may save money
and time, but it must never stop a real question from being answered.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel

from onboardflow.agent.llm import ChatModel, Usage
from onboardflow.pricing import cost_usd
from onboardflow.prompts import load_prompt

Route = Literal["qa", "clarify", "refuse"]


class RouteDecision(BaseModel):
    route: Route
    reply: str


def _render(question: str, recent: list[dict[str, Any]]) -> str:
    lines = [f"{m['role']}: {str(m['content'])[:300]}" for m in recent[-4:]]
    context = "\n".join(lines) if lines else "(no earlier messages)"
    return f"## Conversation so far\n{context}\n\n## New message\n{question}"


async def route(
    model: ChatModel, router_model: str, question: str, recent: list[dict[str, Any]]
) -> tuple[RouteDecision, Usage, float]:
    try:
        decision, usage = await model.parse(
            model=router_model,
            instructions=load_prompt("router").text,
            user=_render(question, recent),
            schema=RouteDecision,
            max_output_tokens=400,
        )
    except Exception:
        return RouteDecision(route="qa", reply=""), Usage(), 0.0
    if decision.route != "qa" and not decision.reply.strip():
        decision = RouteDecision(route="qa", reply="")
    return decision, usage, cost_usd(router_model, usage.input_tokens, usage.output_tokens)
