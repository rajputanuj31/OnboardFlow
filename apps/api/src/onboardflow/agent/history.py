"""Conversation history for the agent.

The server is the source of truth: history comes from the database, never from the client.
The last `history_turns` messages are passed verbatim; anything older is folded into a
running summary (compaction), so follow-up questions keep their referents without the
context growing without bound.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from onboardflow.agent.llm import ChatModel, Usage
from onboardflow.pricing import cost_usd
from onboardflow.prompts import load_prompt


class CompactionSummary(BaseModel):
    summary: str


def history_items(summary: str | None, recent: list[dict[str, Any]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if summary:
        items.append(
            {"role": "developer", "content": f"Summary of the earlier conversation:\n{summary}"}
        )
    items.extend({"role": m["role"], "content": m["content"]} for m in recent)
    return items


async def compact(
    model: ChatModel,
    summary_model: str,
    previous_summary: str | None,
    folded: list[dict[str, Any]],
) -> tuple[str, Usage, float]:
    transcript = "\n\n".join(f"{m['role']}: {m['content']}" for m in folded)
    user = (
        f"## Previous summary\n{previous_summary or '(none)'}\n\n"
        f"## Messages to fold into the summary\n{transcript[:30_000]}"
    )
    result, usage = await model.parse(
        model=summary_model,
        instructions=load_prompt("compaction").text,
        user=user,
        schema=CompactionSummary,
        max_output_tokens=800,
    )
    return result.summary, usage, cost_usd(summary_model, usage.input_tokens, usage.output_tokens)
