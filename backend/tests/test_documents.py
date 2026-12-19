import asyncio
import io
import time
from pathlib import Path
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


async def test_a_parser_that_writes_without_end_is_stopped_at_the_cap(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    worker = tmp_path / "pdf_worker.py"
    marker = tmp_path / "written"
    worker.write_text(
        "import sys\n"
        "block = b'x' * 65536\n"
        "written = 0\n"
        "try:\n"
        "    while written < 64 << 20:\n"
        "        sys.stdout.buffer.write(block)\n"
        "        sys.stdout.buffer.flush()\n"
        "        written += len(block)\n"
        "finally:\n"
        f"    open({str(marker)!r}, 'w').write(str(written))\n"
    )
    monkeypatch.setattr(documents, "__file__", str(tmp_path / "documents.py"))
    monkeypatch.setattr(documents, "_MAX_REPLY_BYTES", 1 << 20)

    with pytest.raises(ValueError):
        await documents.isolated(b"%PDF-")

    assert not marker.exists() or int(marker.read_text()) < 8 << 20


async def test_a_parser_that_never_answers_meets_its_own_deadline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "pdf_worker.py").write_text("import time\ntime.sleep(60)\n")
    monkeypatch.setattr(documents, "__file__", str(tmp_path / "documents.py"))
    started = time.monotonic()

    with pytest.raises(TimeoutError):
        await documents.isolated(b"%PDF-", deadline=0.5)

    assert time.monotonic() - started < 5
