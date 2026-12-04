"""Every env var a bin/ tool's -h names or its code reads, its README entry names
too, but for those it only passes through (test_env_documented.py's PASSED_THROUGH).

A tool is documented twice, in its docstring (what -h prints) and in README.md,
and an edit to one is easy to leave out of the other. A variable the docstring
names only in prose is still one the code reads, so the code is checked as well.
A tool that is a link to another, such as claude-json to claude-fresh, prints its
target's docstring and answers to its target's entry."""

import ast
import re
from pathlib import Path

import pytest

from test_env_documented import (
    TOOLS_WITH_DOCS,
    TREES,
    WRAPPERS,
    env_rows,
    passed_through,
    reads,
)

ROOT = Path(__file__).resolve().parent
ENV_VAR = re.compile(r"\$\{?([A-Z][A-Z0-9_]+)")


def env_vars(docstring: str) -> set[str]:
    """The variables a docstring names: as `$NAME`, or opening a row of its
    Environment table. A wrapped description names none."""
    return set(ENV_VAR.findall(docstring)) | {name for name, _ in env_rows(docstring)}


def readme_entry(name: str) -> str:
    """The README bullet for a tool: from the line bolding its name to the next."""
    lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
    start = next((i for i, line in enumerate(lines) if f"**{name}**" in line), None)
    if start is None:
        return ""
    end = next(
        (i for i in range(start + 1, len(lines)) if lines[i].startswith(("- **", "#"))),
        len(lines),
    )
    return "\n".join(lines[start:end])


def readme_misses(entry: str, docstring: str, tree: ast.Module) -> list[str]:
    """The variables the docstring names or the code reads, other than those it only
    passes through, that the README entry leaves out."""
    named = env_vars(docstring) | {
        name for name in reads(tree, WRAPPERS) if not passed_through(name)
    }
    return sorted(v for v in named if not re.search(rf"\b{v}\b", entry))


TOOL_SAMPLE = '''"""Do a thing, with $FROM_DOLLAR set.

Environment:
  FROM_TABLE   a knob
"""
import os

os.environ.get("FROM_CODE")
os.environ.get("HOME")
os.environ.get("https_proxy")
os.environ.get("NAMED_ALREADY")
'''


def test_readme_misses_names_from_the_help_and_the_code():
    tree = ast.parse(TOOL_SAMPLE)
    entry = "- **tool**: does a thing; set `NAMED_ALREADY`."
    assert readme_misses(entry, ast.get_docstring(tree), tree) == [
        "FROM_CODE",
        "FROM_DOLLAR",
        "FROM_TABLE",
        "https_proxy",
    ]


@pytest.mark.parametrize("tool", TOOLS_WITH_DOCS, ids=lambda p: p.name)
def test_readme_names_every_env_var_the_help_names_or_the_code_reads(tool):
    tree = TREES[tool]
    entry_name = tool.resolve().name
    missing = readme_misses(
        readme_entry(entry_name), ast.get_docstring(tree) or "", tree
    )
    assert not missing, f"README's {entry_name} entry doesn't name {missing}"


@pytest.mark.parametrize(
    "docstring, names",
    [
        (
            (
                "Environment:\n  FOO_DIR   the folder, wrapped onto\n"
                "            PR and other words\n  BAR_N     a count\n"
            ),
            {"FOO_DIR", "BAR_N"},
        ),
        ("Environment variables:\n\tFOO_DIR\tthe folder\n", {"FOO_DIR"}),
        ("Uses $FOO_DIR.\n", {"FOO_DIR"}),
        ("Options:\n  ALSO_CAPS   not a variable\n", set()),
    ],
    ids=["wrapped-line", "tabs", "dollar", "other-section"],
)
def test_env_vars_reads_the_table_and_dollar_names_only(docstring, names):
    assert env_vars(docstring) == names
