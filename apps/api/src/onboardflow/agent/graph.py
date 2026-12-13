"""The answer graph (LangGraph): route -> qa | reply -> END.

One graph, compiled once. Per-request dependencies (model client, snapshot-bound tools,
event emitter, settings) travel in the run config, never in graph state, so nothing
request-scoped or secret is serialised with the state.

Step 7 adds a multi-agent variant behind a flag and compares the two by ablation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph

from onboardflow.agent.llm import ChatModel, Usage
from onboardflow.agent.loop import AgentOutcome, Emit, Spend, run_agent
from onboardflow.agent.router import route
from onboardflow.prompts import load_prompt
from onboardflow.settings import AgentSettings
from onboardflow.tools.code import CodeTools


@dataclass
class Deps:
    model: ChatModel
    settings: AgentSettings
    tools: CodeTools
    emit: Emit
    repo_context: str
    spend: Spend = field(default_factory=Spend)


class AnswerState(TypedDict, total=False):
    question: str
    history: list[dict[str, Any]]
    recent: list[dict[str, Any]]
    route: str
    reply: str
    router_usage: Usage
    router_cost: float
    outcome: AgentOutcome


def _deps(config: RunnableConfig) -> Deps:
    deps: Deps = config["configurable"]["deps"]
    return deps


async def route_node(state: AnswerState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    await deps.emit({"type": "status", "stage": "routing"})
    decision, usage, cost = await route(
        deps.model, deps.settings.router_model, state["question"], state.get("recent", [])
    )
    deps.spend.add(usage, cost)
    return {
        "route": decision.route,
        "reply": decision.reply,
        "router_usage": usage,
        "router_cost": cost,
    }


async def qa_node(state: AnswerState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    instructions = f"{load_prompt('qa_agent').text}\n\n# Repository\n{deps.repo_context}"
    outcome = await run_agent(
        model=deps.model,
        settings=deps.settings,
        tools=deps.tools,
        instructions=instructions,
        history=state.get("history", []),
        question=state["question"],
        emit=deps.emit,
        spend=deps.spend,
    )
    return {"outcome": outcome}


async def reply_node(state: AnswerState, config: RunnableConfig) -> dict[str, Any]:
    deps = _deps(config)
    text = state.get("reply", "")
    await deps.emit({"type": "token", "text": text})
    return {
        "outcome": AgentOutcome(
            answer=text,
            status="complete",
            usage=Usage(),
            cost_usd=0.0,
            tool_calls=0,
            turns=0,
            stop_reason=state.get("route", "reply"),
        )
    }


def _after_route(state: AnswerState) -> str:
    return "qa" if state.get("route", "qa") == "qa" else "reply"


def build_graph() -> Any:
    graph = StateGraph(AnswerState)
    graph.add_node("route", route_node)
    graph.add_node("qa", qa_node)
    graph.add_node("reply", reply_node)
    graph.add_edge(START, "route")
    graph.add_conditional_edges("route", _after_route, {"qa": "qa", "reply": "reply"})
    graph.add_edge("qa", END)
    graph.add_edge("reply", END)
    return graph.compile()


ANSWER_GRAPH = build_graph()


def prompt_version() -> str:
    return "+".join(load_prompt(n).version for n in ("router", "qa_agent", "partial_answer"))
