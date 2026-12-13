"""A narrow interface over the model provider, so the agent loop can be tested with a
scripted fake and the provider can change without touching agent logic."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar, cast

import openai
from openai import AsyncStream
from openai.types.responses import (
    ResponseCompletedEvent,
    ResponseErrorEvent,
    ResponseFailedEvent,
    ResponseIncompleteEvent,
    ResponseStreamEvent,
    ResponseTextDeltaEvent,
)
from openai.types.shared_params import Reasoning
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)
OnText = Callable[[str], Awaitable[None]]


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class FunctionCall:
    call_id: str
    name: str
    arguments: str


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cached_tokens += other.cached_tokens


@dataclass
class TurnResult:
    text: str
    function_calls: list[FunctionCall]
    output_items: list[dict[str, Any]]  # appended to the next turn's input as-is
    usage: Usage
    incomplete_reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class ChatModel(Protocol):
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
    ) -> TurnResult: ...

    async def parse(
        self, *, model: str, instructions: str, user: str, schema: type[T], max_output_tokens: int
    ) -> tuple[T, Usage]: ...


def _usage(raw: Any) -> Usage:
    if raw is None:
        return Usage()
    details = getattr(raw, "input_tokens_details", None)
    return Usage(
        input_tokens=raw.input_tokens,
        output_tokens=raw.output_tokens,
        cached_tokens=getattr(details, "cached_tokens", 0) or 0,
    )


class OpenAIChatModel:
    """OpenAI Responses API, streamed. `store=False`: nothing is kept on OpenAI's side, so
    reasoning items are round-tripped encrypted (`include=reasoning.encrypted_content`)."""

    def __init__(self, api_key: str, timeout_s: float) -> None:
        self.client = openai.AsyncOpenAI(api_key=api_key, timeout=timeout_s, max_retries=2)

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
        reasoning = cast(Reasoning, {"effort": effort}) if effort else openai.omit
        stream = await self.client.responses.create(
            model=model,
            instructions=instructions,
            input=input_items,  # type: ignore[arg-type]
            tools=tools if tools else openai.omit,  # type: ignore[arg-type]
            tool_choice=tool_choice if tools else openai.omit,
            max_output_tokens=max_output_tokens,
            reasoning=reasoning,
            include=["reasoning.encrypted_content"],
            parallel_tool_calls=True,
            store=False,
            stream=True,
        )
        final = None
        events = cast(AsyncStream[ResponseStreamEvent], stream)
        async for event in events:
            if isinstance(event, ResponseTextDeltaEvent):
                await on_text(event.delta)
            elif isinstance(event, ResponseCompletedEvent | ResponseIncompleteEvent):
                final = event.response
            elif isinstance(event, ResponseFailedEvent):
                error = event.response.error
                raise LLMError(f"model response failed: {error.code if error else 'unknown'}")
            elif isinstance(event, ResponseErrorEvent):
                raise LLMError(f"model stream error: {event.code or 'unknown'}")
        if final is None:
            raise LLMError("model stream ended without a response")

        items = [item.model_dump(mode="json", exclude_none=True) for item in final.output]
        calls = [
            FunctionCall(call_id=i["call_id"], name=i["name"], arguments=i.get("arguments", "{}"))
            for i in items
            if i.get("type") == "function_call"
        ]
        details = final.incomplete_details
        return TurnResult(
            text=final.output_text or "",
            function_calls=calls,
            output_items=items,
            usage=_usage(final.usage),
            incomplete_reason=getattr(details, "reason", None) if details else None,
        )

    async def parse(
        self, *, model: str, instructions: str, user: str, schema: type[T], max_output_tokens: int
    ) -> tuple[T, Usage]:
        response = await self.client.responses.parse(
            model=model,
            instructions=instructions,
            input=user,
            text_format=schema,
            max_output_tokens=max_output_tokens,
            store=False,
        )
        if response.output_parsed is None:
            raise LLMError("model returned no structured output")
        return response.output_parsed, _usage(response.usage)
