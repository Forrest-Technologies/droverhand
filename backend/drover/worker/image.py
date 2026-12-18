"""Generate one reviewed, metered image and attach it to the current reply."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import replace
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4

import asyncpg

from drover.agents import ToolOutcome
from drover.agents.governance import JsonValue
from drover.data import DatabasePool
from drover.files.service import Files, StoredFile
from drover.files.settings import FileSettings
from drover.limits import Limits, RunLimit
from drover.models.discovery import provider_config
from drover.policy import Policy
from drover.providers import ProviderConfig, ProviderError
from drover.providers.images import PROVIDERS, generate
from drover.vault import Vault
from drover.worker.ledger import Claim

type ImageGenerator = Callable[
    [ProviderConfig, str, bool, int], Awaitable[bytes]
]

_SIZES = frozenset({"1024x1024", "1536x1024", "1024x1536"})
_MAX_PROMPT = 1500
_MAX_MODEL = 200
_MAX_CAPTION = 200


class ImageTool:
    def __init__(
        self,
        pool: DatabasePool,
        vault: Vault | None,
        settings: FileSettings,
        policy: Policy,
        generator: ImageGenerator | None = None,
    ) -> None:
        self._pool = pool
        self._vault = vault
        self._settings = self._effective_settings(settings, policy)
        self._policy = policy
        self._generator = generator

    async def create(
        self,
        claim: Claim,
        tool_call_id: UUID,
        reply_message_id: UUID,
        arguments: Mapping[str, object],
    ) -> ToolOutcome:
        problem = self._arguments(arguments)
        if isinstance(problem, str):
            return self._error(problem)
        prompt, model, size, caption = problem
        if not self._policy.enabled("AllowImageGeneration"):
            return self._error("This server does not offer image generation.")
        try:
            prepared = await self._prepare(
                claim, tool_call_id, reply_message_id, model
            )
        except (ProviderError, RunLimit, ValueError) as error:
            return self._error(str(error) or "Image generation is unavailable.")
        if isinstance(prepared, ToolOutcome):
            return prepared
        config, connection_id, selected_model, price, currency = prepared
        try:
            if self._generator is None:
                content = await generate(
                    config,
                    prompt,
                    False,
                    self._settings.max_file_bytes,
                    size=size,
                )
            else:
                content = await self._generator(
                    config, prompt, False, self._settings.max_file_bytes
                )
        except (OSError, ProviderError, TimeoutError, ValueError):
            return self._error("The image provider could not generate a usable picture.")
        if not 0 < len(content) <= self._settings.max_file_bytes:
            return self._error("The generated picture exceeds the file limit.")
        files = Files(self._pool, self._settings, claim.space, claim.user)

        async def chunks() -> AsyncIterator[bytes]:
            yield content

        uploaded = await files.upload_generated(
            claim.thread,
            claim.bot,
            "generated-image.png",
            chunks(),
            len(content),
        )
        if uploaded.file is None:
            return self._error(self._file_problem(uploaded.problem))
        try:
            kept = await self._attach(
                claim,
                tool_call_id,
                reply_message_id,
                uploaded.file,
                caption,
                connection_id,
                selected_model,
                price,
                currency,
            )
        except BaseException:
            await files.remove_generated_pending(uploaded.file.id, claim.bot)
            raise
        if not kept:
            await files.remove_generated_pending(uploaded.file.id, claim.bot)
            return self._error("The reply for this image is no longer available.")
        return ToolOutcome(
            cast(
                "JsonValue",
                {
                    "file_id": str(uploaded.file.id),
                    "name": uploaded.file.name,
                    "media_type": uploaded.file.content_type,
                    "size": uploaded.file.size,
                },
            )
        )

    async def _prepare(
        self,
        claim: Claim,
        tool_call_id: UUID,
        reply_message_id: UUID,
        requested_model: str | None,
    ) -> tuple[ProviderConfig, UUID, str, Decimal | None, str] | ToolOutcome:
        async with claim.begin(self._pool) as work:
            run = await claim.lock(work)
            row = await self._authorized(work.connection, claim, tool_call_id)
            if row is None:
                raise ValueError("This image call is no longer authorized.")
            if run["parent_run_id"] is not None:
                raise ValueError(
                    "Work handed to another bot cannot add files to the person's conversation."
                )
            reply = await work.connection.fetchrow(
                """SELECT parts::text parts FROM messages
                    WHERE id=$1 AND thread_id=$2 AND run_id=$3 FOR UPDATE""",
                reply_message_id,
                claim.thread,
                claim.run,
            )
            if reply is None or not self._has_call(reply["parts"], tool_call_id):
                raise ValueError("The reply for this image is no longer available.")
            existing = await self._existing(
                work.connection, reply_message_id, tool_call_id
            )
            if existing is not None:
                await work.commit()
                return self._result(existing)
            if self._file_count(reply["parts"]) >= self._settings.max_files_per_message:
                raise ValueError("This reply already has the maximum number of files.")
            bot = await work.connection.fetchrow(
                "SELECT model_connection_id,run_limits FROM bots WHERE id=$1 AND status='active'",
                claim.bot,
            )
            space_settings = await work.connection.fetchval(
                "SELECT settings FROM spaces WHERE id=$1", claim.space
            )
            if bot is None or space_settings is None:
                raise ValueError("This bot is unavailable.")
            choices = await work.connection.fetch(
                """SELECT c.*,m.model image_model,m.capabilities catalog_capabilities,
                          m.operator_capabilities catalog_operator_capabilities,
                          m.pricing catalog_pricing,m.operator_pricing catalog_operator_pricing
                     FROM model_connections c JOIN model_catalog m ON m.model_connection_id=c.id
                    WHERE c.status<>'disabled' AND m.state='available'
                      AND coalesce(m.operator_capabilities->>'image_generation',
                                   m.capabilities->>'image_generation')='true'
                    ORDER BY c.id,m.model"""
            )
            candidates = [
                choice
                for choice in choices
                if choice["kind"] in PROVIDERS and self._policy.offers(choice["kind"])
            ]
            if requested_model is not None:
                candidates = [choice for choice in candidates if choice["image_model"] == requested_model]
            if not candidates:
                raise ValueError("This space has no enabled image model matching that request.")
            candidates.sort(
                key=lambda choice: (
                    choice["id"] != bot["model_connection_id"],
                    self._image_price(choice) is None,
                    self._image_price(choice) or Decimal(0),
                    str(choice["id"]),
                    choice["image_model"],
                )
            )
            selected = candidates[0]
            config = await provider_config(
                work,
                claim.space,
                selected,
                self._vault,
                selected["image_model"],
                self._policy,
            )
            limits = Limits.resolve(self._policy, space_settings, bot["run_limits"])
            usage = json.loads(run["usage"], parse_float=Decimal)
            made = int(usage.get("model_calls", 0))
            if made >= limits.steps:
                raise RunLimit("step_limit")
            if made - int(usage.get("metered_calls", 0)) >= limits.unmetered and made:
                raise RunLimit("unmetered_limit")
            if Decimal(usage.get("cost", 0)) * 100 >= limits.cents:
                raise RunLimit("cost_limit")
            await work.connection.execute(
                """UPDATE runs SET usage=usage||jsonb_build_object('model_calls',$2::int)
                    WHERE id=$1""",
                claim.run,
                made + 1,
            )
            await work.commit()
        price, currency = self._image_price(selected), self._currency(selected)
        return config, selected["id"], selected["image_model"], price, currency

    async def _attach(
        self,
        claim: Claim,
        tool_call_id: UUID,
        reply_message_id: UUID,
        file: StoredFile,
        caption: str | None,
        connection_id: UUID,
        model: str,
        price: Decimal | None,
        currency: str,
    ) -> bool:
        async with claim.begin(self._pool) as work:
            run = await claim.lock(work)
            if await self._authorized(work.connection, claim, tool_call_id) is None:
                return False
            reply = await work.connection.fetchrow(
                """SELECT parts::text parts FROM messages
                    WHERE id=$1 AND thread_id=$2 AND run_id=$3 FOR UPDATE""",
                reply_message_id,
                claim.thread,
                claim.run,
            )
            if (
                reply is None
                or not self._has_call(reply["parts"], tool_call_id)
                or self._file_count(reply["parts"]) >= self._settings.max_files_per_message
            ):
                return False
            stored = await work.connection.fetchrow(
                """SELECT id FROM files WHERE id=$1 AND thread_id=$2 AND message_id IS NULL
                    AND created_by_bot_id=$3 AND created_by_user_id IS NULL FOR UPDATE""",
                file.id,
                claim.thread,
                claim.bot,
            )
            if stored is None:
                return False
            part: dict[str, object] = {
                "type": "image",
                "name": file.name,
                "file_id": str(file.id),
                "media_type": file.content_type,
                "size": file.size,
                "caption": caption,
                "width": file.width,
                "height": file.height,
                "alt_text": None,
                "tool_call_id": str(tool_call_id),
            }
            await work.connection.execute(
                """UPDATE files SET message_id=$2,created_by_user_id=NULL,created_by_bot_id=$3,
                       reading_note=$4 WHERE id=$1""",
                file.id,
                reply_message_id,
                claim.bot,
                caption,
            )
            await work.connection.execute(
                "UPDATE messages SET parts=parts||$2::jsonb WHERE id=$1",
                reply_message_id,
                json.dumps([part]),
            )
            await work.connection.execute(
                """INSERT INTO usage_records(id,space_id,run_id,root_run_id,bot_id,
                       model_connection_id,model,input_tokens,output_tokens,cached_tokens,cost,
                       currency,principal_user_id)
                   VALUES($1,$2,$3,$4,$5,$6,$7,0,0,0,$8,$9,$10)""",
                uuid4(),
                claim.space,
                claim.run,
                run["root_run_id"],
                claim.bot,
                connection_id,
                model,
                price,
                currency,
                claim.user,
            )
            if price is not None:
                await work.connection.execute(
                    """UPDATE runs SET usage=usage||jsonb_build_object(
                           'cost',coalesce((usage->>'cost')::numeric,0)+$2::numeric)
                       WHERE id=$1""",
                    claim.run,
                    price,
                )
            await work.commit()
            return True

    @staticmethod
    async def _authorized(
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        claim: Claim,
        tool_call_id: UUID,
    ) -> asyncpg.Record | None:
        return await connection.fetchrow(
            """SELECT c.id FROM tool_calls c JOIN tools t ON t.id=c.tool_id
                WHERE c.id=$1 AND c.run_id=$2 AND c.status='running'
                  AND c.tool_name='image.create' AND t.name='image.create'
                  AND c.tool_definition_hash=t.definition_hash
                  AND EXISTS(SELECT 1 FROM effective_grants($3) g
                              WHERE g.tool_id=c.tool_id AND g.effect IN ('ask','allow'))
                  AND NOT EXISTS(SELECT 1 FROM tool_grants x
                    JOIN bot_ancestors a ON a.ancestor_bot_id=x.bot_id
                    WHERE a.descendant_bot_id=$3 AND x.tool_id=c.tool_id
                      AND x.review_state<>'current')
                FOR UPDATE OF c,t""",
            tool_call_id,
            claim.run,
            claim.bot,
        )

    @staticmethod
    async def _existing(
        connection: asyncpg.pool.PoolConnectionProxy[asyncpg.Record],
        message: UUID,
        tool_call: UUID,
    ) -> StoredFile | None:
        row = await connection.fetchrow(
            """SELECT f.* FROM files f JOIN messages m ON m.id=f.message_id
                WHERE f.message_id=$1 AND EXISTS(SELECT 1 FROM jsonb_array_elements(m.parts) p
                  WHERE p->>'type'='image' AND p->>'file_id'=f.id::text
                    AND p->>'tool_call_id'=$2)""",
            message,
            str(tool_call),
        )
        return StoredFile.read(row) if row is not None else None

    @staticmethod
    def _arguments(
        arguments: Mapping[str, object],
    ) -> tuple[str, str | None, str, str | None] | str:
        prompt = arguments.get("prompt")
        if not isinstance(prompt, str) or not 0 < len(prompt.strip()) <= _MAX_PROMPT:
            return f"The prompt is required and holds at most {_MAX_PROMPT} characters."
        model = arguments.get("model")
        if model is not None and (
            not isinstance(model, str) or not 0 < len(model.strip()) <= _MAX_MODEL
        ):
            return f"The model holds at most {_MAX_MODEL} characters."
        size = arguments.get("size", "1024x1024")
        if not isinstance(size, str) or size not in _SIZES:
            return "The size must be 1024x1024, 1536x1024 or 1024x1536."
        caption = arguments.get("caption")
        if caption is not None and not isinstance(caption, str):
            return "The caption must be text."
        clean = ImageTool._caption(caption)
        return prompt.strip(), model.strip() if isinstance(model, str) else None, size, clean

    @staticmethod
    def _caption(value: str | None) -> str | None:
        clean = " ".join((value or "").split())
        clean = "".join(
            character for character in clean if not unicodedata.category(character).startswith("C")
        )
        if not clean:
            return None
        return clean[: _MAX_CAPTION - 1] + "…" if len(clean) > _MAX_CAPTION else clean

    @staticmethod
    def _has_call(parts: str, tool_call: UUID) -> bool:
        return any(
            item.get("type") == "tool_call" and item.get("tool_call_id") == str(tool_call)
            for item in json.loads(parts)
            if isinstance(item, dict)
        )

    @staticmethod
    def _file_count(parts: str) -> int:
        return sum(
            1
            for item in json.loads(parts)
            if isinstance(item, dict) and item.get("type") in {"image", "file"}
        )

    @staticmethod
    def _image_price(row: asyncpg.Record) -> Decimal | None:
        operator = json.loads(row["catalog_operator_pricing"] or "{}", parse_float=Decimal)
        pricing = json.loads(row["catalog_pricing"] or "{}", parse_float=Decimal)
        value = operator.get(
            "image_per_generation",
            operator.get(
                "imagePerGeneration",
                pricing.get("image_per_generation", pricing.get("imagePerGeneration")),
            ),
        )
        if value is None:
            return None
        amount = Decimal(str(value))
        return amount if amount.is_finite() and amount >= 0 else None

    @staticmethod
    def _currency(row: asyncpg.Record) -> str:
        operator = json.loads(row["catalog_operator_pricing"] or "{}")
        pricing = json.loads(row["catalog_pricing"] or "{}")
        value = str(operator.get("currency", pricing.get("currency", "USD"))).upper()
        return value if 3 <= len(value) <= 8 and value.isalpha() else "USD"

    @staticmethod
    def _effective_settings(settings: FileSettings, policy: Policy) -> FileSettings:
        def maximum(name: str, current: int) -> int:
            raw = policy.values[name]
            return current if raw == "No limit" else min(current, int(raw))

        return replace(
            settings,
            max_file_bytes=maximum("MaxFileBytes", settings.max_file_bytes),
            max_space_bytes=min(
                settings.max_space_bytes,
                int(policy.values["MaxSpaceFileMegabytes"]) * 1024 * 1024,
            ),
            max_files_per_message=maximum(
                "MaxFilesPerMessage", settings.max_files_per_message
            ),
        )

    @staticmethod
    def _result(file: StoredFile) -> ToolOutcome:
        return ToolOutcome(
            {
                "file_id": str(file.id),
                "name": file.name,
                "media_type": file.content_type,
                "size": file.size,
            }
        )

    @staticmethod
    def _file_problem(problem: str | None) -> str:
        return {
            "too_large": "The generated picture exceeds the file limit.",
            "space_full": "This space has no room for another file.",
            "model_cannot_read_images": "This conversation cannot keep generated images.",
            "private_conversation": "This image can be kept only in a private conversation.",
        }.get(problem or "", "The generated picture could not be kept.")

    @staticmethod
    def _error(message: str) -> ToolOutcome:
        return ToolOutcome({"error": message}, True)
