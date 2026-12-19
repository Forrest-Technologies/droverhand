"""Strictly allowlisted bot file exchange. Credentials, grants and memory never travel."""

import unicodedata

from pydantic import Field, ValidationError

from drover.bots.contracts import WireModel
from drover.bots.service import Access
from drover.data import DatabasePool, TenantContext, TenantScope
from drover.http import Problem


class FileText(WireModel):
    file: str


class BotFile(WireModel):
    version: int
    name: str
    instructions: str = Field(max_length=32000)
    description: str = Field("", max_length=2000)
    suggestedModel: str | None = Field(None, max_length=200)


def read(body: FileText) -> BotFile:
    if len(body.file.encode()) > 256 * 1024:
        raise Problem(400, "This file is larger than a bot file can be (256 KB).")
    try:
        value = BotFile.model_validate_json(body.file)
    except ValidationError:
        raise Problem(400, "Choose a valid DroverHand bot file.") from None
    value.name = value.name.strip()
    if value.version != 1 or not 1 <= len(value.name) <= 200:
        raise Problem(400, "Choose a version 1 bot file with a name of up to 200 characters.")
    for text, limit in (
        (value.name, 200),
        (value.instructions, 32000),
        (value.description, 2000),
        (value.suggestedModel or "", 200),
    ):
        if "\x00" in text or len(text.encode("utf-16-le")) > limit * 2:
            raise Problem(400, "A field contains a null character or exceeds its length limit.")
    return value


def show_hidden(text: str) -> tuple[str, int]:
    shown = []
    count = 0
    for c in text:
        if c not in "\n\r\t" and unicodedata.category(c) in {
            "Cc",
            "Cf",
            "Zl",
            "Zp",
            "Co",
            "Cs",
            "Cn",
        }:
            count += 1
            shown.append(f"[U+{ord(c):04X}]")
        else:
            shown.append(c)
    return "".join(shown), count


async def choose(pool: DatabasePool, access: Access, file: BotFile) -> tuple[str, str, str] | None:
    async with TenantScope(
        pool.raw_pool, TenantContext(access.space_id, access.user_id)
    ).begin() as work:
        row = await work.connection.fetchrow("""SELECT id,name,default_model FROM model_connections WHERE status<>'disabled'
            ORDER BY (status='ready') DESC,last_checked_at DESC NULLS LAST,id LIMIT 1""")
        if not row:
            return None
        listed = await work.connection.fetchval(
            """SELECT model FROM model_catalog WHERE model_connection_id=$1 AND state='available'
            ORDER BY (model=$2) DESC NULLS LAST,model LIMIT 1""",
            row["id"],
            file.suggestedModel,
        )
        model = (
            listed if listed and listed == file.suggestedModel else row["default_model"] or listed
        )
        return (str(row["id"]), row["name"], model) if model and model.strip() else None
