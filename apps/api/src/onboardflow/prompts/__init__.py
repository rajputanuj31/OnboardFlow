"""Versioned prompts.

Prompts live in this directory as Markdown files. Each loaded prompt carries a version
`<name>@<first 8 hex of sha256(text)>`, recorded on every message and eval run, so any
answer can be traced to the exact prompt that produced it. Changing a prompt changes its
version automatically.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_DIR = Path(__file__).parent


@dataclass(frozen=True)
class Prompt:
    name: str
    text: str

    @property
    def version(self) -> str:
        return f"{self.name}@{hashlib.sha256(self.text.encode()).hexdigest()[:8]}"


@cache
def load_prompt(name: str) -> Prompt:
    return Prompt(name=name, text=(_DIR / f"{name}.md").read_text(encoding="utf-8").strip())
