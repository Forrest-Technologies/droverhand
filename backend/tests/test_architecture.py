"""Prevent new runtime dependencies on vendor internals or migration tooling."""

import ast
from pathlib import Path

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
