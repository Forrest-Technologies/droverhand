import asyncio
import io
from uuid import uuid4

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from drover.files import documents
from drover.files.documents import Documents


def pdf(pages: int = 1, text: str = "hello") -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 10 Tf 20 100 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    data = io.BytesIO()
    writer.write(data)
    return data.getvalue()


async def test_isolated_pdf_preview_and_limits() -> None:
    documents = Documents()
    user = uuid4()
    assert (await documents.read(pdf(), user))["pages"] == [
        {"number": 1, "text": "hello", "image": None}
    ]
    assert (await documents.read(pdf(11), user))["refusal"] == "tooLarge"
    assert (await documents.read(pdf(text="a" * 16385), user))["refusal"] == "tooLarge"
    assert (await documents.read(b"%PDF-1.7", user))["refusal"] == "malformed"
    assert (await documents.read(b"%PDF-" + bytes(1 << 20), user))["refusal"] == "tooLarge"


async def test_pdf_request_limits_are_per_user(monkeypatch: pytest.MonkeyPatch) -> None:
    async def parse(data: bytes) -> dict[str, object]:
        return {"pages": []}

    monkeypatch.setattr(documents, "_parse", parse)
    service = Documents()
    user = uuid4()
    for _ in range(10):
        assert (await service.read(b"%PDF-", user))["pages"] == []
    assert (await service.read(b"%PDF-", user))["refusal"] == "tooComplex"
    assert (await service.read(b"%PDF-", uuid4()))["pages"] == []
    assert (await service.read(b"\xef\xbb\xbfmarkdown", user))["markdown"] == "markdown"
    assert (await service.read(b"\x01x", user))["refusal"] == "unsupported"
    assert (await service.read(b"graph LR\nA-->B", user))["diagram"] is not None


async def test_pdf_deadline_releases_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(data: bytes) -> dict[str, object]:
        await asyncio.sleep(10)
        raise AssertionError

    monkeypatch.setattr(documents, "_parse", slow)
    service = Documents()
    assert (await service.read(b"%PDF-", uuid4()))["refusal"] == "tooComplex"
    assert not service._gate.locked()
