"""Prevent new runtime dependencies on vendor internals or migration tooling."""

import ast
from pathlib import Path

from drover.memory.registry import ADAPTERS

ROOT = Path(__file__).parents[1] / "drover"


def test_backend_import_boundaries() -> None:
    exceptions = {"providers/fixed.py", "providers/openai_compatible.py", "signins/runner.py"}
    violations = []
    for path in sorted(ROOT.rglob("*.py")):
        local = path.relative_to(ROOT)
        area = local.parts[0]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                package = module.split(".")[0]
                if (
                    package in {"cutover", "tests", "checks"}
                    or (
                        package == "agent_framework"
                        and area != "agents"
                        and local.as_posix() not in exceptions
                    )
                    or (
                        area in {"engine_gate", "claude_runner", "desktop_overlay"}
                        and package == "drover"
                        and not module.startswith("drover." + area)
                    )
                    # The overlay is a program of its own that draws and never loads the server.
                    or (
                        package == "PIL"
                        and area not in {"bots", "desktop_overlay", "files", "voice"}
                    )
                ):
                    violations.append(f"{local}:{node.lineno} imports {module}")
    assert not violations, violations


def test_no_module_outside_memory_names_a_memory_service() -> None:
    """A service is added or replaced in drover/memory alone. Comments count: the text is read.
    Set-up is the exception: it makes the database of the service that ships (ADR 0072)."""
    set_up = "schema/memory_database.py"
    its_password = {"config.py", "policy.py"}
    names = {name.lower() for a in ADAPTERS.values() for name in (a.kind, a.name)}
    assert names
    violations = [
        f"{path.relative_to(ROOT)}:{number} names {name}"
        for path in sorted(ROOT.rglob("*.py"))
        if path.relative_to(ROOT).parts[0] != "memory"
        for number, line in enumerate(path.read_text(encoding="utf-8").lower().splitlines(), 1)
        for name in sorted(names)
        if name in line
        and path.relative_to(ROOT).as_posix() != set_up
        and not (path.relative_to(ROOT).as_posix() in its_password and "mem0password" in line)
    ]
    assert not violations, violations
