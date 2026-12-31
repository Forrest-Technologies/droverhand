"""The vectors of many texts from one model connection of a space, bounded and priced."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from drover.data import DatabasePool, TenantContext, TenantScope
from drover.models.catalog import project
from drover.models.discovery import provider_config
from drover.policy import Policy
from drover.providers import ProviderConfig, ProviderError
from drover.providers.embeddings import EMBEDDERS, NO_EMBEDDER, Embed, EmbeddingRequest
from drover.providers.failures import Retries, from_refusal
from drover.vault import Vault

_BATCH_SIZE = "Drover__Models__Embeddings__BatchSize"
_MAX_TEXT = "Drover__Models__Embeddings__MaxTextCharacters"
# Room in an answer for one vector of about 6,000 numbers.
_BYTES_PER_TEXT = 128 * 1024
_BYTES_AROUND = 64 * 1024


@dataclass(frozen=True, slots=True)
class EmbeddingOptions:
    batch_size: int = 96
    """Texts in one request. A longer list goes out as several requests, in order."""

    max_text_characters: int | None = 8000
    """A longer text is cut here before it is sent. None sends it whole."""

    def __post_init__(self) -> None:
        if self.batch_size < 1:
            raise ValueError(f"{_BATCH_SIZE} must be a whole number of 1 or more.")
        if self.max_text_characters is not None and self.max_text_characters < 1:
            raise ValueError(f'{_MAX_TEXT} must be a whole number of 1 or more, or "No limit".')

    @classmethod
    def load(cls, environ: Mapping[str, str]) -> "EmbeddingOptions":
        """Read Drover:Models:Embeddings. A value out of range names its setting."""
        longest = environ.get(_MAX_TEXT, "8000").strip()
        return cls(
            batch_size=_whole(environ.get(_BATCH_SIZE, "96")),
            max_text_characters=None if longest.casefold() == "no limit" else _whole(longest),
        )


@dataclass(frozen=True, slots=True)
class EmbeddingBatch:
    """``vectors[i]`` belongs to the text at ``i``."""

    vectors: tuple[tuple[float, ...], ...]
    dimensions: int
    input_tokens: int | None
    """None when the provider did not say for every request."""

    input_price_per_million: Decimal | None
    currency: str
    cut_inputs: int
    """How many texts were longer than MaxTextCharacters and were cut."""

    @property
    def cost(self) -> Decimal | None:
        if self.input_tokens is None or self.input_price_per_million is None:
            return None
        return self.input_tokens * self.input_price_per_million / 1_000_000


@dataclass(frozen=True, slots=True)
class EmbeddingService:
    pool: DatabasePool
    vault: Vault | None
    policy: Policy
    options: EmbeddingOptions = field(default_factory=EmbeddingOptions)
    embedders: Mapping[str, Embed] = field(default_factory=lambda: EMBEDDERS)
    retries: Retries = field(default_factory=Retries)

    async def embed(
        self, space: UUID, user: UUID, connection: UUID, model: str, texts: Sequence[str]
    ) -> EmbeddingBatch:
        """Reads what the call needs in one short scope, closes it, then calls the provider."""
        if not texts:
            raise from_refusal("Give at least one text to turn into a vector.")
        embed, config, price, currency = await self._prepare(space, user, connection, model)
        longest = self.options.max_text_characters
        cut = [text if longest is None else text[:longest] for text in texts]
        vectors: list[tuple[float, ...]] = []
        tokens: int | None = 0
        for start in range(0, len(cut), self.options.batch_size):
            inputs = tuple(cut[start : start + self.options.batch_size])
            result = await embed(
                config,
                EmbeddingRequest(inputs, _BYTES_AROUND + _BYTES_PER_TEXT * len(inputs)),
                self.retries,
            )
            vectors.extend(result.vectors)
            if tokens is not None:
                tokens = None if result.input_tokens is None else tokens + result.input_tokens
        dimensions = len(vectors[0])
        if any(len(vector) != dimensions for vector in vectors):
            raise from_refusal("The provider answered with vectors of different lengths.")
        return EmbeddingBatch(
            tuple(vectors),
            dimensions,
            tokens,
            price,
            currency,
            sum(1 for text, sent in zip(texts, cut, strict=True) if len(sent) < len(text)),
        )

    async def _prepare(
        self, space: UUID, user: UUID, connection: UUID, model: str
    ) -> tuple[Embed, ProviderConfig, Decimal | None, str]:
        async with TenantScope(self.pool.raw_pool, TenantContext(space, user)).begin() as work:
            row = await work.connection.fetchrow(
                "SELECT * FROM model_connections WHERE id=$1", connection
            )
            if row is None:
                raise ProviderError("This model connection is no longer available.")
            embed = self.embedders.get(row["kind"])
            if embed is None:
                raise from_refusal(NO_EMBEDDER)
            config = await provider_config(work, space, row, self.vault, model, self.policy)
            entry = await work.connection.fetchrow(
                "SELECT * FROM model_catalog WHERE model_connection_id=$1 AND model=$2",
                connection,
                model,
            )
        price = project(entry, row)["price"] if entry else None
        if not isinstance(price, dict):
            return embed, config, None, "USD"
        found = price.get("inputPerMillion")
        return (
            embed,
            config,
            Decimal(str(found)) if found is not None else None,
            str(price["currency"]),
        )


def _whole(value: str) -> int:
    """0, which every setting here refuses with its own sentence, when it is not a whole number."""
    return int(value) if value.strip().isdecimal() else 0
