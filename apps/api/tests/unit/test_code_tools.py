from __future__ import annotations

import json
from pathlib import Path

import pytest

from onboardflow.tools.code import TOOL_SPECS, CodeTools


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {
        "src/pkg/sessions.py": "class Session:\n    def request(self, method, url):\n"
        "        return self.send(method, url)\n\n    def send(self, method, url):\n        pass\n",
        "src/pkg/api.py": "from pkg.sessions import Session\n\ndef get(url):\n"
        "    return Session().request('GET', url)\n",
        "tests/test_api.py": "def test_get():\n    assert get('x')\n",
        ".github/workflows/ci.yml": "name: ci\n",
        "big.py": "\n".join(f"x{i} = {i}" for i in range(1000)) + "\n",
        "image.png": "\x89PNG\x00\x00",
    }
    for rel, content in files.items():
        path = tmp_path / "repo" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    (tmp_path / "secret.txt").write_text("TOP SECRET")
    return tmp_path / "repo"


def test_schemas_never_expose_repo_or_snapshot_arguments() -> None:
    for spec in TOOL_SPECS:
        properties = set(spec["parameters"]["properties"])
        assert not properties & {"repo", "repo_id", "snapshot_id", "commit", "commit_sha", "root"}
        assert spec["strict"] is True


async def test_grep_finds_exact_identifiers_with_locations(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=8000)
    result = await tools.call(
        "grep",
        json.dumps(
            {
                "pattern": r"def request\b",
                "path_glob": None,
                "ignore_case": False,
                "context_lines": 0,
                "max_results": 30,
            }
        ),
    )
    assert result.text == "src/pkg/sessions.py:2: " + "    def request(self, method, url):"
    assert result.paths == ["src/pkg/sessions.py"]


async def test_grep_path_glob_context_and_literal_fallback(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=8000)
    scoped = await tools.call(
        "grep",
        json.dumps(
            {
                "pattern": "Session",
                "path_glob": "src/**/api.py",
                "ignore_case": False,
                "context_lines": 1,
                "max_results": 30,
            }
        ),
    )
    assert "sessions.py" not in scoped.text
    assert "src/pkg/api.py-2- " in scoped.text  # context line marker
    literal = await tools.call(
        "grep",
        json.dumps(
            {
                "pattern": "request(",
                "path_glob": None,
                "ignore_case": False,
                "context_lines": 0,
                "max_results": 30,
            }
        ),
    )
    assert literal.text.startswith("(invalid regex; searched literally)")


async def test_grep_caps_results_and_says_so(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=8000)
    result = await tools.call(
        "grep",
        json.dumps(
            {
                "pattern": r"^x\d+",
                "path_glob": None,
                "ignore_case": False,
                "context_lines": 0,
                "max_results": 5,
            }
        ),
    )
    assert result.truncated
    assert result.text.count("big.py:") == 5
    assert "narrow" in result.text


async def test_catastrophic_regex_does_not_hang(repo: Path) -> None:
    (repo / "evil.txt").write_text("a" * 5000 + "!")
    tools = CodeTools(repo, max_chars=8000)
    result = await tools.call(
        "grep",
        json.dumps(
            {
                "pattern": r"(a+)+$",
                "path_glob": "evil.txt",
                "ignore_case": False,
                "context_lines": 0,
                "max_results": 5,
            }
        ),
    )
    assert "No matches" in result.text


async def test_glob_keeps_dotfiles_and_matches_any_depth(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=8000)
    assert (
        "ci.yml"
        in (await tools.call("glob", json.dumps({"pattern": ".github/**", "max_results": 10}))).text
    )
    found = (await tools.call("glob", json.dumps({"pattern": "test_*.py", "max_results": 10}))).text
    assert found == "tests/test_api.py"


async def test_read_file_numbers_lines_and_pages(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=100_000)
    first = await tools.call(
        "read_file", json.dumps({"path": "./big.py", "start_line": 1, "end_line": None})
    )
    assert first.text.startswith("big.py (lines 1-200 of 1000)")
    assert "    1 | x0 = 0" in first.text
    assert "start_line=201" in first.text
    window = await tools.call(
        "read_file", json.dumps({"path": "big.py", "start_line": 10, "end_line": 900})
    )
    assert "(lines 10-309 of 1000)" in window.text  # capped at 300 lines


@pytest.mark.parametrize(
    "path", ["../secret.txt", "/etc/passwd", "src/../../secret.txt", "..\\secret.txt"]
)
async def test_read_file_cannot_escape_the_checkout(repo: Path, path: str) -> None:
    result = await CodeTools(repo, max_chars=8000).call(
        "read_file", json.dumps({"path": path, "start_line": 1, "end_line": None})
    )
    assert result.error
    assert "TOP SECRET" not in result.text


async def test_errors_are_short_and_actionable(repo: Path) -> None:
    tools = CodeTools(repo, max_chars=8000)
    missing = await tools.call(
        "read_file", json.dumps({"path": "sessions.py", "start_line": 1, "end_line": None})
    )
    assert missing.error
    assert "Did you mean: src/pkg/sessions.py" in missing.text
    binary = await tools.call(
        "read_file", json.dumps({"path": "image.png", "start_line": 1, "end_line": None})
    )
    assert binary.error
    assert "binary" in binary.text
    bad = await tools.call("grep", "{not json")
    assert bad.error
    assert "invalid arguments" in bad.text
    unknown = await tools.call("rm_rf", "{}")
    assert unknown.error
    assert "unknown tool" in unknown.text


async def test_output_is_bounded(repo: Path) -> None:
    result = await CodeTools(repo, max_chars=300).call(
        "read_file", json.dumps({"path": "big.py", "start_line": 1, "end_line": None})
    )
    assert len(result.text) < 400
    assert result.truncated
    assert result.text.endswith("narrow your query.")
