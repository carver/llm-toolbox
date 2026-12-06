"""paperkit runs in the project's own uv environment, on the Python that project pins, so its source keeps
to Python 3.11's grammar: a project pinned to 3.11 builds its paper with a vendored copy. `ast` refuses the
newer statements (a type parameter list, `type X = ...`) but not a 3.12 f-string that reuses its quotes."""

import ast
from pathlib import Path

PAPERKIT = Path(__file__).resolve().parent / "lib" / "paperkit"


def test_every_module_parses_as_python_3_11():
    modules = sorted(PAPERKIT.rglob("*.py"))
    assert modules
    for module in modules:
        ast.parse(module.read_text(), filename=str(module), feature_version=(3, 11))
