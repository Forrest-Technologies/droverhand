"""Owned model-provider adapters."""

from dataclasses import dataclass, field
from typing import Literal

from drover.providers.fixed import (
    AnthropicClient,
    GeminiClient,
    OpenAIResponsesClient,
    VeniceClient,
)
from drover.providers.openai_compatible import (
    ConnectionTest,
    ModelInfo,
    OpenAICompatibleChatClient,
    ProviderError,
)
from drover.providers.transport import OutboundBlockedError, SecureTransport


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    kind: Literal["openai_compatible", "openai", "venice", "anthropic", "gemini"]
    model: str
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    allow_private_network: bool = False
    discovery_max_bytes: int = 8 * 1024 * 1024


class ProviderClientFactory:
    @staticmethod
    def create(
        config: ProviderConfig,
    ) -> (
        OpenAICompatibleChatClient
        | OpenAIResponsesClient
        | VeniceClient
        | AnthropicClient
        | GeminiClient
    ):
        if not config.model.strip():
            raise ValueError("Provider model is required.")
        if config.kind == "openai_compatible":
            if config.base_url is None:
                raise ValueError("OpenAI-compatible provider address is required.")
            return OpenAICompatibleChatClient(
                SecureTransport(
                    config.base_url,
                    allow_private_network=config.allow_private_network,
                    max_json_bytes=config.discovery_max_bytes,
                ),
                config.model.strip(),
                config.api_key,
            )
        if not config.api_key:
            raise ValueError("Provider key is required.")
        address = {
            "openai": "https://api.openai.com/v1",
            "venice": "https://api.venice.ai/api/v1",
            "anthropic": "https://api.anthropic.com",
            "gemini": "https://generativelanguage.googleapis.com",
        }[config.kind]
        transport = SecureTransport(
            address,
            allow_private_network=False,
            max_json_bytes=config.discovery_max_bytes,
        )
        if config.kind == "openai":
            return OpenAIResponsesClient(transport, config.model.strip(), config.api_key)
        if config.kind == "venice":
            return VeniceClient(transport, config.model.strip(), config.api_key)
        if config.kind == "anthropic":
            return AnthropicClient(transport, config.model.strip(), config.api_key)
        return GeminiClient(transport, config.model.strip(), config.api_key)


__all__ = [
    "AnthropicClient",
    "ConnectionTest",
    "GeminiClient",
    "ModelInfo",
    "OpenAICompatibleChatClient",
    "OpenAIResponsesClient",
    "OutboundBlockedError",
    "ProviderClientFactory",
    "ProviderConfig",
    "ProviderError",
    "VeniceClient",
]
