"""grep / glob / read_file over one snapshot's checkout.

Security and quality rules (design plan 7.2, 8.8):
- The snapshot is bound when the tool set is created. No tool schema contains a repo,
  commit or snapshot argument, so the model cannot choose what it reads.
- Paths are relative to the checkout; absolute paths, `..` and anything resolving outside
  the checkout are refused.
- Every result is bounded (result count, line count, characters) and says when it was cut,
  with a hint to narrow the query. Errors come back as short, actionable messages.
- Regex search runs with a per-file timeout and an overall deadline, so a pathological
  pattern cannot hang a request.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import regex
from pydantic import BaseModel, Field, ValidationError

from onboardflow.ingest.scan import list_files

_MAX_GREP_FILE_BYTES = 2 * 1024 * 1024
_SNIFF = 8192
_GREP_DEADLINE_S = 8.0
_REGEX_TIMEOUT_S = 0.5
_MAX_LINE_CHARS = 240


class GrepArgs(BaseModel):
    pattern: str = Field(min_length=1, max_length=300)
    path_glob: str | None = None
    ignore_case: bool = False
    context_lines: int = Field(default=0, ge=0, le=3)
    max_results: int = Field(default=30, ge=1, le=60)


class GlobArgs(BaseModel):
    pattern: str = Field(min_length=1, max_length=300)
    max_results: int = Field(default=100, ge=1, le=300)


class ReadArgs(BaseModel):
    path: str = Field(min_length=1, max_length=500)
    start_line: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, ge=1)


TOOL_SPECS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "grep",
        "description": (
            "Search file contents with a regular expression (Python syntax; invalid patterns "
            "are searched literally). Use for exact identifiers, strings, config keys and error "
            "messages. Returns `path:line: text` matches. Narrow with path_glob (e.g. "
            "'src/**/*.py') when results are truncated."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string", "description": "Regex, e.g. 'def resolve_redirects'"},
                "path_glob": {
                    "type": ["string", "null"],
                    "description": "Only files matching this glob",
                },
                "ignore_case": {"type": "boolean"},
                "context_lines": {"type": "integer", "description": "Lines of context, 0-3"},
                "max_results": {"type": "integer", "description": "Max matches, 1-60"},
            },
            "required": ["pattern", "path_glob", "ignore_case", "context_lines", "max_results"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "glob",
        "description": (
            "List files whose path matches a glob, e.g. '**/*.py', 'tests/**', '**/settings*'. "
            "Use to discover where things live. Returns repository-relative paths."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "pattern": {"type": "string"},
                "max_results": {"type": "integer", "description": "1-300"},
            },
            "required": ["pattern", "max_results"],
            "additionalProperties": False,
        },
        "strict": True,
    },
    {
        "type": "function",
        "name": "read_file",
        "description": (
            "Read a file with line numbers, at most 300 lines per call. Read the code you rely "
            "on before answering; page through long files with start_line/end_line."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Repository-relative path"},
                "start_line": {"type": "integer"},
                "end_line": {"type": ["integer", "null"]},
            },
            "required": ["path", "start_line", "end_line"],
            "additionalProperties": False,
        },
        "strict": True,
    },
]


@dataclass
class ToolResult:
    text: str
    paths: list[str] = field(default_factory=list)  # files this call returned content from
    truncated: bool = False
    error: bool = False


class CodeTools:
    def __init__(self, root: Path, *, max_chars: int, max_files: int = 50_000) -> None:
        self.root = root.resolve()
        self.max_chars = max_chars
        self.max_files = max_files
        self._files: list[str] | None = None

    async def files(self) -> list[str]:
        if self._files is None:
            found = await asyncio.to_thread(list_files, self.root, self.max_files)
            self._files = [p.as_posix() for p in found]
        return self._files

    async def call(self, name: str, arguments: str) -> ToolResult:
        try:
            raw = json.loads(arguments or "{}")
            if name == "grep":
                return await self.grep(GrepArgs.model_validate(raw))
            if name == "glob":
                return await self.glob(GlobArgs.model_validate(raw))
            if name == "read_file":
                return await self.read_file(ReadArgs.model_validate(raw))
        except (json.JSONDecodeError, ValidationError) as exc:
            return ToolResult(f"Error: invalid arguments for {name}: {_short(exc)}", error=True)
        return ToolResult(
            f"Error: unknown tool {name!r}. Available: grep, glob, read_file.", error=True
        )

    # ── glob ──
    async def glob(self, args: GlobArgs) -> ToolResult:
        pattern = _strip_dot_slash(args.pattern.strip())
        matches = [p for p in await self.files() if _glob_match(p, pattern)]
        if not matches:
            return ToolResult(
                f"No files match {args.pattern!r}. Try a broader pattern like '**/*name*'."
            )
        shown = matches[: args.max_results]
        text = "\n".join(shown)
        truncated = len(matches) > len(shown)
        if truncated:
            text += f"\n... {len(matches) - len(shown)} more; narrow the pattern."
        return self._bounded(ToolResult(text, truncated=truncated))

    # ── grep ──
    async def grep(self, args: GrepArgs) -> ToolResult:
        flags = regex.MULTILINE | (regex.IGNORECASE if args.ignore_case else 0)
        note = ""
        try:
            compiled = regex.compile(args.pattern, flags)
        except regex.error:
            compiled = regex.compile(regex.escape(args.pattern), flags)
            note = "(invalid regex; searched literally)\n"
        candidates = [
            p for p in await self.files() if not args.path_glob or _glob_match(p, args.path_glob)
        ]
        lines, paths, truncated, timed_out = await asyncio.to_thread(
            self._grep_sync, compiled, candidates, args
        )
        if not lines:
            hint = " (search stopped at the time limit)" if timed_out else ""
            return ToolResult(
                f"{note}No matches for {args.pattern!r}{hint}. Try a shorter pattern, "
                "ignore_case=true, or glob to find the right files."
            )
        text = note + "\n".join(lines)
        if truncated:
            text += "\n... more matches; narrow with path_glob or a more specific pattern."
        if timed_out:
            text += "\n... search stopped at the time limit; results may be incomplete."
        return self._bounded(ToolResult(text, paths=paths, truncated=truncated or timed_out))

    def _grep_sync(
        self, compiled: regex.Pattern[str], candidates: list[str], args: GrepArgs
    ) -> tuple[list[str], list[str], bool, bool]:
        deadline = time.monotonic() + _GREP_DEADLINE_S
        out: list[str] = []
        paths: list[str] = []
        matches = 0
        for rel in candidates:
            if time.monotonic() > deadline:
                return out, paths, False, True
            text = _read_text(self.root / rel)
            if text is None:
                continue
            file_lines = text.splitlines()
            try:
                hits = [
                    i
                    for i, line in enumerate(file_lines)
                    if compiled.search(line, timeout=_REGEX_TIMEOUT_S)
                ]
            except TimeoutError:
                continue
            if not hits:
                continue
            paths.append(rel)
            for i in hits:
                if matches >= args.max_results:
                    return out, paths, True, False
                lo, hi = (
                    max(0, i - args.context_lines),
                    min(len(file_lines), i + args.context_lines + 1),
                )
                for j in range(lo, hi):
                    sep = ":" if j == i else "-"
                    out.append(f"{rel}{sep}{j + 1}{sep} {file_lines[j][:_MAX_LINE_CHARS]}")
                if args.context_lines:
                    out.append("--")
                matches += 1
        return out, paths, False, False

    # ── read_file ──
    async def read_file(self, args: ReadArgs) -> ToolResult:
        rel = _strip_dot_slash(args.path.strip())
        full = self._resolve(rel)
        if full is None:
            return ToolResult(f"Error: {args.path!r} is outside the repository.", error=True)
        if not await asyncio.to_thread(full.is_file):
            suggestions = [
                p for p in await self.files() if p.endswith("/" + PurePosixPath(rel).name)
            ]
            hint = (
                ("Did you mean: " + ", ".join(suggestions[:5]))
                if suggestions
                else "Use glob to find it."
            )
            return ToolResult(f"Error: file {args.path!r} not found. {hint}", error=True)
        text = await asyncio.to_thread(_read_text, full)
        if text is None:
            return ToolResult(f"Error: {args.path!r} is binary or too large to read.", error=True)
        lines = text.splitlines()
        start = min(args.start_line, max(len(lines), 1))
        end = min(args.end_line or start + 199, start + 299, len(lines))
        body = "\n".join(f"{n:>5} | {lines[n - 1]}" for n in range(start, end + 1))
        header = f"{rel} (lines {start}-{end} of {len(lines)})"
        truncated = end < len(lines)
        tail = f"\n... file continues; read from start_line={end + 1}." if truncated else ""
        rel_clean = full.relative_to(self.root).as_posix()
        return self._bounded(
            ToolResult(f"{header}\n{body}{tail}", paths=[rel_clean], truncated=truncated)
        )

    def _resolve(self, rel: str) -> Path | None:
        if rel.startswith("/") or "\\" in rel:
            return None
        candidate = (self.root / rel).resolve()
        return candidate if candidate.is_relative_to(self.root) else None

    def _bounded(self, result: ToolResult) -> ToolResult:
        if len(result.text) <= self.max_chars:
            return result
        cut = result.text[: self.max_chars].rsplit("\n", 1)[0]
        result.text = cut + "\n... output truncated; narrow your query."
        result.truncated = True
        return result


def _strip_dot_slash(value: str) -> str:
    # Remove leading "./" only. (str.lstrip("./") would also eat ".github" -> "github".)
    while value.startswith("./"):
        value = value[2:]
    return value


def _glob_match(path: str, pattern: str) -> bool:
    p = PurePosixPath(path)
    if p.full_match(pattern):
        return True
    # A pattern without a slash matches at any depth, like most people expect ("*.py").
    return "/" not in pattern and p.full_match(f"**/{pattern}")


def _read_text(path: Path) -> str | None:
    try:
        if path.stat().st_size > _MAX_GREP_FILE_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:_SNIFF]:
        return None
    return data.decode("utf-8", errors="replace")


def _short(exc: Exception) -> str:
    return str(exc).splitlines()[0][:200]
