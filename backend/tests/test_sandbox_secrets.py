from uuid import uuid4

from pydantic import SecretStr

from drover.sandbox_secrets.contracts import CreateSandboxSecret
from drover.sandbox_secrets.rules import (
    CONFIRM_RAW,
    binding_problem,
    description_problem,
    host_problem,
    name_problem,
    normalize_hosts,
    value_problem,
)


def test_secret_input_repr_redacts_value() -> None:
    request = CreateSandboxSecret(
        name="TOKEN",
        value=SecretStr("do-not-print"),
        mode="brokered",
        hosts=["api.example.com"],
        scope="bots",
        botIds=[uuid4()],
    )
    assert "do-not-print" not in repr(request)
    assert "**********" in repr(request)


def test_secret_rules_fail_closed() -> None:
    assert name_problem("PATH")
    assert name_problem("lowercase")
    assert name_problem("DEPLOY_TOKEN") is None
    assert value_problem("")
    assert value_problem("a\0b")
    assert value_problem("x" * 16385)
    assert value_problem("token") is None
    assert description_problem("two\nlines")
    assert host_problem("127.0.0.1")
    assert host_problem("metadata.internal")
    assert host_problem("https://api.example.com")
    assert host_problem("*.example.com") is None
    assert normalize_hosts([" API.Example.com. ", "api.example.com"]) == ["api.example.com"]
    assert binding_problem("raw", [], "space", False) == CONFIRM_RAW
    assert binding_problem("raw", [], "project", True)
    assert binding_problem("brokered", [], "space", True)
    assert binding_problem("brokered", ["api.example.com"], "space", False) is None
