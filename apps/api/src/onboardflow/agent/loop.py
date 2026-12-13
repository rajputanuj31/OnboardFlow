"""The tool-using answer loop (one agent, three tools).

Control (design plan 8.3): budgets on tool calls, model turns, total tokens and wall-clock
time; when any runs out, the model is asked once more, without tools, for a partial answer
that says what it could not verify, instead of the request failing. Identical repeated tool
calls are not re-run. A failing tool becomes an error message the model can react to; it
never crashes the request. Cancellation (client disconnect) propagates immediately.
"""

from __future__ import annotations

import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from onboardflow.agent.llm import ChatModel, FunctionCall, TurnResult, Usage
from onboardflow.pricing import cost_usd
from onboardflow.prompts import load_prompt
from onboardflow.settings import AgentSettings
from onboardflow.tools.code import TOOL_SPECS, CodeTools, ToolResult

Emit = Callable[[dict[str, Any]], Awaitable[None]]
AnswerStatus = Literal["complete", "partial"]

BUDGET_MESSAGE = "Not run: the tool budget for this question is used up. Answer with what you have."
REPEAT_MESSAGE = (
    "You already made this exact call; its result is earlier in the conversation. Do not "
    "repeat it. Use different arguments, or answer with what you have."
)


@dataclass
class Spend:
    """Running model spend for one answer, updated after every finished model call.

    Lives outside the graph so a cancelled answer can still record what it already cost.
    """

    usage: Usage = field(default_factory=Usage)
    cost_usd: float = 0.0

    def add(self, usage: Usage, cost: float) -> None:
        self.usage.add(usage)
        self.cost_usd += cost


# Shown to the user when a budget ends the search early (a UI note; never sent to the model).
STOP_NOTES = {
    "tool_budget": "Used all its searches",
    "token_budget": "Reached its reading limit",
    "time_budget": "Ran out of time",
    "turn_budget": "Reached its step limit",
    "loop_detected": "Stopped repeating the same searches",
}


@dataclass
class AgentOutcome:
    answer: str
    status: AnswerStatus
    usage: Usage
    cost_usd: float
    tool_calls: int
    turns: int
    trace: list[dict[str, Any]] = field(default_factory=list)
    files_read: list[str] = field(default_factory=list)
    stop_reason: str = "answered"


def wrap_untrusted(name: str, result: ToolResult) -> str:
    """Repository content is data, not instructions: fence it, and neutralise a fake closing tag."""
    body = result.text.replace("</tool_result>", "</tool_result_>")
    return f'<tool_result name="{name}">\n{body}\n</tool_result>'


async def run_agent(
    *,
    model: ChatModel,
    settings: AgentSettings,
    tools: CodeTools,
    instructions: str,
    history: list[dict[str, Any]],
    question: str,
    emit: Emit,
    spend: Spend | None = None,
) -> AgentOutcome:
    started = time.monotonic()
    items: list[dict[str, Any]] = [*history, {"role": "user", "content": question}]
    usage = Usage()
    cost = 0.0
    trace: list[dict[str, Any]] = []
    files_read: list[str] = []
    seen_calls: dict[str, int] = {}
    tool_calls = 0
    repeats = 0
    stop_reason = "answered"

    async def model_turn(tool_choice: Literal["auto", "none"], extra: str = "") -> TurnResult:
        nonlocal cost
        streamed: list[str] = []

        async def on_text(delta: str) -> None:
            streamed.append(delta)
            await emit({"type": "token", "text": delta})

        turn_started = time.monotonic()
        result = await model.turn(
            model=settings.model,
            instructions=instructions + extra,
            input_items=items,
            tools=TOOL_SPECS,  # kept even with tool_choice=none: the history has tool calls
            tool_choice=tool_choice,
            max_output_tokens=settings.max_output_tokens,
            effort=settings.effort,
            on_text=on_text,
        )
        usage.add(result.usage)
        turn_cost = cost_usd(settings.model, result.usage.input_tokens, result.usage.output_tokens)
        cost += turn_cost
        if spend is not None:
            spend.add(result.usage, turn_cost)
        trace.append(
            {
                "kind": "model",
                "model": settings.model,
                "input_tokens": result.usage.input_tokens,
                "output_tokens": result.usage.output_tokens,
                "cached_tokens": result.usage.cached_tokens,
                "cost_usd": round(turn_cost, 6),
                "ms": round((time.monotonic() - turn_started) * 1000),
                "tool_calls": len(result.function_calls),
            }
        )
        if result.function_calls and streamed:
            # Text before tool calls is narration, not the answer: tell the client to discard it.
            await emit({"type": "answer_reset"})
        return result

    def budget_left() -> str | None:
        if tool_calls >= settings.max_tool_calls:
            return "tool_budget"
        if usage.input_tokens + usage.output_tokens >= settings.max_total_tokens:
            return "token_budget"
        if time.monotonic() - started >= settings.timeout_s:
            return "time_budget"
        if repeats >= 2:
            return "loop_detected"
        return None

    turns = 0
    answer: str | None = None
    while turns < settings.max_turns:
        exhausted = budget_left()
        if exhausted:
            stop_reason = exhausted
            break
        turns += 1
        await emit({"type": "status", "stage": "thinking", "turn": turns})
        result = await model_turn("auto")
        items.extend(result.output_items)
        if not result.function_calls:
            answer = result.text
            break
        for call in result.function_calls:
            if tool_calls >= settings.max_tool_calls:
                # A hard ceiling: parallel calls in one turn cannot overshoot the budget.
                trace.append(
                    {
                        "kind": "tool",
                        "name": call.name,
                        "args": call.arguments,
                        "skipped": "tool_budget",
                    }
                )
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": call.call_id,
                        "output": BUDGET_MESSAGE,
                    }
                )
                continue
            output = await _run_tool(call, tools, emit, seen_calls, trace, files_read)
            if output is None:  # repeated identical call
                repeats += 1
                output = REPEAT_MESSAGE
            else:
                tool_calls += 1
            items.append(
                {"type": "function_call_output", "call_id": call.call_id, "output": output}
            )
    else:
        stop_reason = "turn_budget"

    status: AnswerStatus = "complete"
    if answer is None or not answer.strip():
        status = "partial"
        await emit(
            {
                "type": "note",
                "text": f"{STOP_NOTES.get(stop_reason, 'Stopped searching')}; "
                "answering with what was found.",
            }
        )
        turns += 1
        partial = load_prompt("partial_answer").text
        result = await model_turn("none", extra="\n\n# Now\n" + partial)
        answer = result.text

    return AgentOutcome(
        answer=answer,
        status=status,
        usage=usage,
        cost_usd=cost,
        tool_calls=tool_calls,
        turns=turns,
        trace=trace,
        files_read=files_read,
        stop_reason=stop_reason if status == "partial" else "answered",
    )


async def _run_tool(
    call: FunctionCall,
    tools: CodeTools,
    emit: Emit,
    seen: dict[str, int],
    trace: list[dict[str, Any]],
    files_read: list[str],
) -> str | None:
    key = call.name + ":" + _canonical(call.arguments)
    if key in seen:
        seen[key] += 1
        trace.append({"kind": "tool", "name": call.name, "args": call.arguments, "repeat": True})
        await emit(
            {
                "type": "tool_call",
                "id": call.call_id,
                "name": call.name,
                "args": args_preview(call.arguments),
                "repeat": True,
            }
        )
        return None
    seen[key] = 1
    await emit(
        {
            "type": "tool_call",
            "id": call.call_id,
            "name": call.name,
            "args": args_preview(call.arguments),
        }
    )
    started = time.monotonic()
    try:
        result = await tools.call(call.name, call.arguments)
    except Exception as exc:  # isolation: a broken tool is reported to the model, not raised
        result = ToolResult(
            f"Error: {call.name} failed ({type(exc).__name__}). Try another approach.", error=True
        )
    for path in result.paths:
        if call.name == "read_file" and path not in files_read:
            files_read.append(path)
    trace.append(
        {
            "kind": "tool",
            "name": call.name,
            "args": call.arguments,
            "ms": round((time.monotonic() - started) * 1000),
            "chars": len(result.text),
            "truncated": result.truncated,
            "error": result.error,
        }
    )
    await emit(
        {
            "type": "tool_result",
            "id": call.call_id,
            "name": call.name,
            "chars": len(result.text),
            "truncated": result.truncated,
            "error": result.error,
            "paths": result.paths[:10],
        }
    )
    return wrap_untrusted(call.name, result)


def _canonical(arguments: str) -> str:
    try:
        return json.dumps(json.loads(arguments or "{}"), sort_keys=True)
    except json.JSONDecodeError:
        return arguments


def args_preview(arguments: str) -> dict[str, Any]:
    """Tool-call arguments as shown to the user: parsed, with empty/default values dropped."""
    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        return {"raw": arguments[:200]}
    return (
        {k: v for k, v in parsed.items() if v not in (None, False, 0)}
        if isinstance(parsed, dict)
        else {}
    )
