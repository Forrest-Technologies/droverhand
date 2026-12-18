from drover.files.diagram import diagram


def test_diagram_builds_bounded_native_wire_shape() -> None:
    assert diagram(
        """%% harmless comment
        flowchart TB;
        start[Start]; choice{"Choose; one"}
        start -->|next| choice
        choice -.-> done((Done))
        start[Begin]
        """
    ) == {
        "diagram": {
            "direction": "TD",
            "nodes": [
                {"id": "start", "label": "Begin"},
                {"id": "choice", "label": "Choose; one"},
                {"id": "done", "label": "Done"},
            ],
            "edges": [
                {"from": "start", "to": "choice", "label": "next"},
                {"from": "choice", "to": "done", "label": None},
            ],
        }
    }


def test_diagram_handles_single_fence_and_leaves_ordinary_markdown_alone() -> None:
    assert diagram("```mermaid\ngraph LR\nA --> B\n```") == {
        "diagram": {
            "direction": "LR",
            "nodes": [{"id": "A", "label": "A"}, {"id": "B", "label": "B"}],
            "edges": [{"from": "A", "to": "B", "label": None}],
        }
    }
    assert diagram("# Notes\n\n```mermaid\ngraph TD\nA --> B\n```\n") is None
    assert diagram("plain text") is None
    assert diagram("```python\nprint('safe')\n```") is None
    assert diagram("\ufeffgraph TD\nA --> B") is not None
    assert diagram("notes\x01") == {"refusal": "unsupported"}


def test_diagram_fences_fail_closed_when_diagram_body_is_invalid() -> None:
    assert diagram("```mermaid\ngraph TD\nA --> B") == {"refusal": "malformed"}
    assert diagram("# Notes\n```diagram\ngraph TD\nclick A href x\n```\n") == {
        "refusal": "malformed"
    }
    assert diagram("````mermaid\ngraph TD\nA --> B\n````") is not None
    assert diagram("```mer`maid\ngraph TD\nA --> B\n```") is None


def test_diagram_refuses_active_or_address_bearing_mermaid() -> None:
    hostile = (
        "click A href https://evil.test",
        "href A javascript:alert(1)",
        "style A fill:red",
        "classDef bad fill:url(https://evil.test)",
        "subgraph secrets",
        "A[<img src=x>]",
        "A[data:text/html,boom]",
        "A -->|href=evil| B",
    )
    for statement in hostile:
        assert diagram(f"graph TD\n{statement}") == {"refusal": "malformed"}


def test_diagram_refuses_malformed_and_unsupported_grammars() -> None:
    malformed = (
        "graph SIDEWAYS\nA",
        "graph TD extra\nA",
        "graph TD",
        "graph TD\nA -->",
        "graph TD\nA[ ]",
        "graph TD\nA label",
        "%%{init: {}}%%\ngraph TD\nA",
        "graph TD\nA -->|missing B",
    )
    for value in malformed:
        assert diagram(value) == {"refusal": "malformed"}
    for header in ("sequenceDiagram", "classDiagram", "gantt", "mindmap"):
        assert diagram(f"{header}\nA") == {"refusal": "unsupported"}


def test_diagram_enforces_node_edge_label_and_text_budgets() -> None:
    nodes = ";".join(f"n{index}" for index in range(32))
    accepted = diagram(f"graph TD\n{nodes}")
    assert accepted is not None and "diagram" in accepted
    assert diagram(f"graph TD\n{nodes};overflow") == {"refusal": "tooComplex"}

    edges = "\n".join("a --> b" for _ in range(64))
    accepted = diagram(f"graph TD\n{edges}")
    assert accepted is not None and "diagram" in accepted
    assert diagram(f"graph TD\n{edges}\na --> overflow") == {"refusal": "tooComplex"}

    assert diagram(f"graph TD\nA[{'x' * 121}]") == {"refusal": "tooComplex"}
    assert diagram(f"graph TD\nA[{'😀' * 61}]") == {"refusal": "tooComplex"}
    assert diagram("graph TD\nA\n" + "x" * (16 * 1024)) == {"refusal": "tooLarge"}


def test_diagram_only_splits_arrows_and_semicolons_outside_shapes() -> None:
    value = diagram('graph RL\nA["show - literally; safe"] --> B[[Result]]')
    assert value == {
        "diagram": {
            "direction": "RL",
            "nodes": [
                {"id": "A", "label": "show - literally; safe"},
                {"id": "B", "label": "Result"},
            ],
            "edges": [{"from": "A", "to": "B", "label": None}],
        }
    }
