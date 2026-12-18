"""Owned model-provider adapters."""

from dataclasses import dataclass, field
from typing import Literal

from drover.providers.openai_compatible import (
    ConnectionTest,
    ModelInfo,
    OpenAICompatibleChatClient,
    ProviderError,
)
from drover.providers.transport import OutboundBlockedError, SecureTransport


@dataclass(frozen=True, slots=True)
class ProviderConfig:
    kind: Literal["openai_compatible"]
    model: str
    base_url: str
    api_key: str | None = field(default=None, repr=False)
    allow_private_network: bool = False


class ProviderClientFactory:
    @staticmethod
    def create(config: ProviderConfig) -> OpenAICompatibleChatClient:
        if config.kind != "openai_compatible":
            raise ValueError(f"Unsupported provider kind: {config.kind}")
        if not config.model.strip():
            raise ValueError("Provider model is required.")
        return OpenAICompatibleChatClient(
            SecureTransport(
                config.base_url,
                allow_private_network=config.allow_private_network,
            ),
            config.model.strip(),
            config.api_key,
        )


__all__ = [
    "ConnectionTest",
    "ModelInfo",
    "OpenAICompatibleChatClient",
    "OutboundBlockedError",
    "ProviderClientFactory",
    "ProviderConfig",
    "ProviderError",
]
