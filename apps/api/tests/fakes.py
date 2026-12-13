"""A scripted stand-in for the model provider (deterministic, free, no network)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

from onboardflow.agent.llm import FunctionCall, OnText, TurnResult, Usage
from onboardflow.agent.router import RouteDecision

T = TypeVar("T", bound=BaseModel)


def call(name: str, **args: Any) -> FunctionCall:
    defaults: dict[str, dict[str, Any]] = {
        "grep": {"path_glob": None, "ignore_case": False, "context_lines": 0, "max_results": 30},
        "read_file": {"start_line": 1, "end_line": None},
        "glob": {"max_results": 100},
    }
    full = defaults.get(name, {})
    return FunctionCall(
        call_id=f"call_{name}_{len(json.dumps(args))}",
        name=name,
        arguments=json.dumps({**full, **args}),
    )


def tools(*calls: FunctionCall, text: str = "") -> TurnResult:
    items = [
        {"type": "function_call", "call_id": c.call_id, "name": c.name, "arguments": c.arguments}
        for c in calls
    ]
    return TurnResult(
        text=text, function_calls=list(calls), output_items=items, usage=Usage(1000, 100)
    )


def answer(text: str) -> TurnResult:
    return TurnResult(
        text=text,
        function_calls=[],
        output_items=[{"role": "assistant", "content": text}],
        usage=Usage(1500, 200, cached_tokens=1000),
    )


Step = TurnResult | Callable[[list[dict[str, Any]]], TurnResult]


@dataclass
class ScriptedModel:
    """Returns scripted turns in order; repeats the last step when the script runs out."""

    script: list[Step]
    route: RouteDecision = field(default_factory=lambda: RouteDecision(route="qa", reply=""))
    delay_s: float = 0.0
    calls: list[dict[str, Any]] = field(default_factory=list)
    parse_calls: list[str] = field(default_factory=list)

    async def turn(
        self,
        *,
        model: str,
        instructions: str,
        input_items: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        tool_choice: Literal["auto", "none"],
        max_output_tokens: int,
        effort: str | None,
        on_text: OnText,
    ) -> TurnResult:
        self.calls.append(
            {"input": list(input_items), "tool_choice": tool_choice, "instructions": instructions}
        )
        step = self.script[min(len(self.calls) - 1, len(self.script) - 1)]
        result = step(input_items) if callable(step) else step
        for word in result.text.split(" "):
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            await on_text(word + " ")
        return result

    async def parse(
        self, *, model: str, instructions: str, user: str, schema: type[T], max_output_tokens: int
    ) -> tuple[T, Usage]:
        self.parse_calls.append(user)
        if schema is RouteDecision:
            return self.route, Usage(200, 20)  # type: ignore[return-value]
        return schema.model_validate({"summary": "summary of earlier turns"}), Usage(500, 50)
