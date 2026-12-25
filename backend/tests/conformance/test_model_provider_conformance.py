"""Every Python model provider adapter through the one model provider suite
(model_provider_suite.py), offline.

Ports the .NET classes that derive ModelProviderConformance (tests/Drover.Adapters.Tests:
OpenAICompatibleConformanceTests, OpenAIResponsesConformanceTests, OpenAIPlanConformanceTests,
AnthropicConformanceTests, GeminiConformanceTests, VeniceConformanceTests, OpenRouterConformanceTests,
PoeConformanceTests, XaiPlanConformanceTests, CopilotPlanConformanceTests) with their claims and
the rigs of Support/Rigs.cs: each adapter is served the recorded answers under
tests/Drover.Adapters.Tests/Fixtures/<provider>. A sign-in kind's client is built as
drover/signins/service.py load_signed_in_provider builds it, aimed at the local server.

Not ported here: ClaudeCodeConformanceTests (the Claude runner client) has no recorded fixtures
and is driven by its runner stand-in in tests/test_signins.py.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from secrets import token_urlsafe
from typing import Any

import pytest

pytest.register_assert_rewrite("model_provider_suite")

from conformance_http import RecordedServer, load
from model_provider_suite import (
    AnthropicWire,
    ChatCompletionsWire,
    Claims,
    GeminiWire,
    PlanWire,
    ProviderUnderTest,
    ResponsesWire,
    Rig,
    Scenario,
    Wire,
    run,
    scenarios_for,
)

from drover.providers import (
    AnthropicClient,
    GeminiClient,
    OpenAICompatibleChatClient,
    OpenAIResponsesClient,
    ProviderClientFactory,
    ProviderConfig,
    VeniceClient,
)
from drover.providers.failures import Retries
from drover.providers.transport import SecureTransport


async def _no_wait(_: float) -> None:
    return None


# The adapters' standard retries, without the waits: a repeated failure is served again at once.
_RETRIES = Retries(sleep=_no_wait, jitter=lambda: 0.0)

type Build = Callable[[str, str, str], Any]
"""(server root, model id, key) -> chat client."""


@dataclass(frozen=True)
class Adapter:
    folder: str
    model_id: str
    claims: Claims
    wire: Wire
    build: Build
    folder_for: Callable[[Scenario], str] | None = None


def _transport(root: str, path: str) -> SecureTransport:
    return SecureTransport(f"{root.rstrip('/')}{path}", allow_private_network=True)


def _compatible(path: str, **extra: Any) -> Build:
    def build(root: str, model: str, key: str) -> Any:
        return OpenAICompatibleChatClient(
            _transport(root, path), model, key, retries=_RETRIES, **extra
        )

    return build


def _responses(path: str, **extra: Any) -> Build:
    def build(root: str, model: str, key: str) -> Any:
        return OpenAIResponsesClient(_transport(root, path), model, key, retries=_RETRIES, **extra)

    return build


def _copilot_folder(scenario: Scenario) -> str:
    """CopilotRig: the model list and connection test are Copilot's own; the rest is the common
    chat protocol, served from the compatible fixtures."""
    if scenario in (Scenario.LIST_MODELS, Scenario.TEST_CONNECTION):
        return "copilot"
    return "openai-compatible"


ADAPTERS: dict[str, Adapter] = {
    "openai_compatible": Adapter(
        "openai-compatible",
        "local-model",
        Claims(
            structured_output=False,
            reasoning_text=False,
            protected_reasoning=False,
            cached_usage=True,
        ),
        ChatCompletionsWire(),
        _compatible("/v1"),
    ),
    "openai": Adapter(
        "openai-responses",
        "gpt-test-reasoner",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=True,
            cached_usage=True,
        ),
        ResponsesWire(),
        _responses("/v1"),
    ),
    "openai_plan": Adapter(
        "openai-plan",
        "gpt-test-reasoner",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=True,
            cached_usage=True,
        ),
        PlanWire(),
        _responses(
            "/backend-api",
            responses_path="/codex/responses",
            models_path="/codex/models",
            extra_headers={
                "chatgpt-account-id": "account-1",
                "originator": "drover",
                "OpenAI-Beta": "responses=experimental",
            },
            plan="browser",
        ),
    ),
    "xai_plan": Adapter(
        "xai_signin",
        "gpt-test-reasoner",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=True,
            cached_usage=True,
        ),
        ResponsesWire(),
        _responses("/v1"),
    ),
    "anthropic": Adapter(
        "anthropic",
        "claude-test-model",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=True,
            cached_usage=True,
            json_object=False,
            pdf_input=True,
        ),
        AnthropicWire(),
        lambda root, model, key: AnthropicClient(
            _transport(root, ""), model, key, retries=_RETRIES
        ),
    ),
    "gemini": Adapter(
        "gemini",
        "gemini-test-thinker",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=True,
            cached_usage=True,
        ),
        GeminiWire(),
        lambda root, model, key: GeminiClient(_transport(root, ""), model, key, retries=_RETRIES),
    ),
    "venice": Adapter(
        "venice",
        "kimi-k3",
        Claims(
            structured_output=True,
            reasoning_text=True,
            protected_reasoning=False,
            cached_usage=False,
        ),
        ChatCompletionsWire(),
        lambda root, model, key: VeniceClient(
            _transport(root, "/api/v1"), model, key, retries=_RETRIES
        ),
    ),
    "openrouter": Adapter(
        "openrouter_signin",
        "local-model",
        Claims(
            structured_output=False,
            reasoning_text=False,
            protected_reasoning=False,
            cached_usage=False,
        ),
        ChatCompletionsWire(),
        _compatible("/api/v1"),
    ),
    "poe": Adapter(
        "poe_signin",
        "local-model",
        Claims(
            structured_output=False,
            reasoning_text=False,
            protected_reasoning=False,
            cached_usage=False,
        ),
        ChatCompletionsWire(),
        _compatible("/v1"),
    ),
    "copilot_plan": Adapter(
        "copilot",
        "gpt-4.1",
        Claims(
            structured_output=False,
            reasoning_text=False,
            protected_reasoning=False,
            cached_usage=True,
        ),
        ChatCompletionsWire(),
        _compatible("", extra_headers={"User-Agent": "DroverHand"}, close_tool_objects=True),
        _copilot_folder,
    ),
}


def _rig(adapter: Adapter) -> Rig:
    @asynccontextmanager
    async def start(scenario: Scenario) -> AsyncIterator[ProviderUnderTest]:
        folder = adapter.folder_for(scenario) if adapter.folder_for else adapter.folder
        server = RecordedServer(load(folder, scenario.value))
        root = await server.start()
        key = token_urlsafe(24)
        made: list[Any] = []

        def create() -> Any:
            client = adapter.build(root, adapter.model_id, key)
            made.append(client)
            return client

        try:
            yield ProviderUnderTest(
                create, key, adapter.model_id, lambda: server.sent, adapter.wire
            )
        finally:
            for client in made:
                await client.aclose()
            await server.close()

    return start


_ASKED = [
    (name, scenario)
    for name, adapter in ADAPTERS.items()
    for scenario in scenarios_for(adapter.claims)
]


@pytest.mark.parametrize(("adapter", "scenario"), _ASKED)
async def test_passes_the_model_provider_suite(adapter: str, scenario: str) -> None:
    chosen = ADAPTERS[adapter]
    await run(scenario, _rig(chosen), chosen.claims)


@pytest.mark.parametrize(
    ("adapter", "model", "levels"),
    [
        ("anthropic", "claude-test-model", ("low", "medium", "high", "xhigh", "max")),
        ("anthropic", "claude-small-test-model", None),
        ("venice", "qwen-3-8-27b", ("none", "low", "medium", "xhigh")),
        ("gemini", "gemini-test-thinker", None),
    ],
)
async def test_discovery_retains_advertised_efforts(
    adapter: str, model: str, levels: tuple[str, ...] | None
) -> None:
    async with _rig(ADAPTERS[adapter])(Scenario.LIST_MODELS) as subject:
        listed = await subject.create().list_models()
    assert next(m.reasoning_efforts for m in listed if m.model_id == model) == levels


def test_every_adapter_is_asked_exactly_the_scenarios_it_claims() -> None:
    """What each adapter claims decides what it is asked, and nothing else does."""
    asked = {
        name: {scenario for adapter, scenario in _ASKED if adapter == name} for name in ADAPTERS
    }
    gated = {
        "returns_structured_output_where_claimed": "structured_output",
        "returns_reasoning_text_where_claimed": "reasoning_text",
        "sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed": (
            "protected_reasoning"
        ),
        "reports_cached_input_as_part_of_input_where_claimed": "cached_usage",
        "sends_a_pdf_as_a_document_where_claimed": "pdf_input",
    }
    for name, adapter in ADAPTERS.items():
        for scenario, claim in gated.items():
            assert (scenario in asked[name]) is getattr(adapter.claims, claim), (name, scenario)
        assert "answers_a_plain_message" in asked[name]
        assert "a_json_only_request_asks_for_a_json_object_and_any_other_does_not" in asked[name]
    assert "sends_a_pdf_as_a_document_where_claimed" in asked["anthropic"]
    assert "returns_structured_output_where_claimed" not in asked["openai_compatible"]
    assert (
        "sends_protected_reasoning_back_unchanged_in_a_tool_loop_where_claimed"
        not in (asked["venice"])
    )


@pytest.mark.parametrize("kind", ["openai", "venice", "anthropic", "gemini"])
def test_a_provider_whose_key_is_required_is_refused_without_one_in_words_that_name_it(
    kind: str,
) -> None:
    """The key half of A_provider_describes_itself_with_a_kind_a_name_and_rules_that_match_its_behavior,
    through the path Python builds a client by: refused before any client or request is made."""
    with pytest.raises(ValueError, match="key"):
        ProviderClientFactory.create(ProviderConfig(kind, "a-model"))  # type: ignore[arg-type]


async def test_a_provider_whose_key_is_optional_answers_without_one() -> None:
    server = RecordedServer(load("openai-compatible", "plain_reply"))
    root = await server.start()
    try:
        client = ProviderClientFactory.create(
            ProviderConfig(
                "openai_compatible", "local-model", f"{root}v1", allow_private_network=True
            )
        )
        async with client:
            from agent_framework import Content, Message

            response = await client.get_response(
                [Message(role="user", contents=[Content.from_text("Say hello.")])]
            )
        assert response.text.strip()
        assert "Authorization" not in server.sent[0].headers
    finally:
        await server.close()
