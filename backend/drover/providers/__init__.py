"""Owned model-provider adapters."""

from dataclasses import dataclass, field
from typing import Literal

from drover.providers.fixed import (
    AnthropicClient,
    GeminiClient,
    OpenAIResponsesClient,
    VeniceClient,
    gemini_efforts,
    openai_api_efforts,
)
from drover.providers.openai_compatible import (
    ConnectionTest,
    ModelInfo,
    OpenAICompatibleChatClient,
    ProviderError,
)
from drover.providers.quotas import Quotas
from drover.providers.transport import (
    ConversationConnections,
    OutboundBlockedError,
    OutboundConnections,
    SecureTransport,
)

OPENAI_ADDRESS = "https://api.openai.com/v1"


def is_openai_address(base_url: str | None) -> bool:
    return (base_url or "").rstrip("/").lower() in (OPENAI_ADDRESS, "https://api.openai.com")


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    kind: Literal["openai_compatible", "openai", "venice", "anthropic", "gemini"]
    model: str
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    allow_private_network: bool = False
    discovery_max_bytes: int = 8 * 1024 * 1024
    allowed_efforts: frozenset[str] | None = None
    # The deployment's MaxModelStreamMinutes.
    stream_seconds: int = 30 * 60
    quotas: Quotas | None = field(default=None, repr=False, compare=False)
    max_output_tokens: int | None = None
    reasoning: bool | None = None
    lookup_model: bool = False

    @property
    def openai_api(self) -> bool:
        return self.kind == "openai" or (
            self.kind == "openai_compatible"
            and bool(self.api_key)
            and is_openai_address(self.base_url)
        )


class ProviderClientFactory:
    @staticmethod
    def create(
        config: ProviderConfig,
        connections: ConversationConnections | None = None,
    ) -> (
        OpenAICompatibleChatClient
        | OpenAIResponsesClient
        | VeniceClient
        | AnthropicClient
        | GeminiClient
    ):
        """A client for one model. It borrows ``connections``, or opens its own."""
        model = config.model.strip()
        if not model:
            raise ValueError("Provider model is required.")
        efforts = openai_api_efforts(model) if config.openai_api else ()
        kind = "openai" if efforts else config.kind
        if kind == "openai_compatible":
            if config.base_url is None:
                raise ValueError("OpenAI-compatible provider address is required.")
            return OpenAICompatibleChatClient(
                SecureTransport(
                    config.base_url,
                    allow_private_network=config.allow_private_network,
                    max_json_bytes=config.discovery_max_bytes,
                    model_stream_seconds=config.stream_seconds,
                    connections=connections,
                    quotas=config.quotas,
                ),
                model,
                config.api_key,
            )
        if not config.api_key:
            raise ValueError("Provider key is required.")
        address = {
            "openai": OPENAI_ADDRESS,
            "venice": "https://api.venice.ai/api/v1",
            "anthropic": "https://api.anthropic.com",
            "gemini": "https://generativelanguage.googleapis.com",
        }[kind]
        transport = SecureTransport(
            address,
            allow_private_network=False,
            max_json_bytes=config.discovery_max_bytes,
            model_stream_seconds=config.stream_seconds,
            connections=connections,
            quotas=config.quotas,
        )
        if kind == "openai":
            allowed = config.allowed_efforts
            api_efforts = (
                tuple(e for e in efforts if allowed is None or e in allowed) if efforts else None
            )
            return OpenAIResponsesClient(transport, model, config.api_key, api_efforts=api_efforts)
        if config.kind == "venice":
            return VeniceClient(transport, model, config.api_key)
        if config.kind == "anthropic":
            anthropic = AnthropicClient(transport, model, config.api_key)
            anthropic.max_output_tokens = config.max_output_tokens
            anthropic.reasoning = config.reasoning
            anthropic.lookup_model = config.lookup_model
            return anthropic
        return GeminiClient(transport, model, config.api_key)


__all__ = [
    "OPENAI_ADDRESS",
    "AnthropicClient",
    "ConnectionTest",
    "ConversationConnections",
    "GeminiClient",
    "ModelInfo",
    "OpenAICompatibleChatClient",
    "OpenAIResponsesClient",
    "OutboundBlockedError",
    "OutboundConnections",
    "ProviderClientFactory",
    "ProviderConfig",
    "ProviderError",
    "VeniceClient",
    "gemini_efforts",
    "openai_api_efforts",
]
