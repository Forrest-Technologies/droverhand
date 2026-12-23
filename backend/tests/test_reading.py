import asyncio
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfWriter, Transformation
from test_documents import pdf

from drover.files import reading
from drover.files.inspection import HEAD_BYTES, inspect
from drover.files.reading import extract
from drover.files.settings import FileSettings
from drover.policy import Policy


def archive(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for name, xml in parts.items():
            output.writestr(name, xml)
    return buffer.getvalue()


def scanned_pdf(sizes: list[tuple[int, int]]) -> bytes:
    images = [Image.new("L", size, 128 + index) for index, size in enumerate(sizes)]
    try:
        output = io.BytesIO()
        images[0].save(output, format="PDF", save_all=True, append_images=images[1:])
        return output.getvalue()
    finally:
        for image in images:
            image.close()


def scanned_pdf_with_two_images() -> bytes:
    parts = [scanned_pdf([(200, 100)]), scanned_pdf([(2_400, 1_200)])]
    writer = PdfWriter()
    for part in parts:
        writer.append(io.BytesIO(part))
    writer.pages[0].merge_transformed_page(
        writer.pages[1], Transformation().translate(250, 0), over=True
    )
    combined = PdfWriter()
    combined.add_page(writer.pages[0])
    output = io.BytesIO()
    combined.write(output)
    return output.getvalue()


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("file.pdf", pdf(2), "[Page 1]\nhello\n\n[Page 2]\nhello"),
        (
            "note.docx",
            archive(
                {
                    "word/document.xml": "<document><body><p><r><t>hello </t><t>world</t></r></p></body></document>"
                }
            ),
            "hello world",
        ),
        (
            "file.xlsx",
            archive(
                {
                    "xl/workbook.xml": '<book xmlns:r="urn:r"><sheet name="A" r:id="r1"/></book>',
                    "xl/_rels/workbook.xml.rels": '<Relationships><Relationship Id="r1" Target="worksheets/a.xml"/></Relationships>',
                    "xl/sharedStrings.xml": "<sst><si><t>name</t></si></sst>",
                    "xl/worksheets/a.xml": '<sheet><row><c t="s"><v>0</v></c><c><v>12</v></c><c t="inlineStr"><is><t>abc</t></is></c></row></sheet>',
                }
            ),
            "[Sheet A]\nname\t12\tabc",
        ),
        (
            "file.pptx",
            archive(
                {
                    "ppt/presentation.xml": '<p xmlns:r="urn:r"><sldId r:id="r1"/></p>',
                    "ppt/_rels/presentation.xml.rels": '<Relationships><Relationship Id="r1" Target="slides/slide1.xml"/></Relationships>',
                    "ppt/slides/slide1.xml": "<slide><p><t>abc</t></p></slide>",
                }
            ),
            "[Slide 1]\nabc",
        ),
    ],
)
async def test_document_text(tmp_path: Path, name: str, content: bytes, expected: str) -> None:
    path = tmp_path / name
    path.write_bytes(content)
    reading = await extract(path, inspect(content, name).content_type, len(content), 5)
    assert reading.note(False) is None
    assert reading.text == expected
    assert reading.for_model(name).endswith(f"{expected}\n[End of {name}.]")


async def test_bounded_pages_controls_and_entities(tmp_path: Path) -> None:
    policy = Policy.load(
        {
            "Drover__Policy__Rules__MaxDocumentPages": "1",
            "Drover__Policy__Rules__MaxFileBytes": "4096",
        }
    )
    settings = FileSettings(tmp_path).constrained(policy)
    path = tmp_path / "file"
    path.write_bytes(pdf(2))
    read = await extract(
        path, "application/pdf", settings.max_file_bytes, settings.max_document_pages
    )
    assert read.note(False) == "A bot reads only its first 1 of its 2 pages."
    assert "[Page 2]" not in read.text
    for body in [
        '<!DOCTYPE document [<!ENTITY a "unsafe">]><document><p><t>&a;</t></p></document>',
        "<broken>",
    ]:
        data = archive({"word/document.xml": body})
        path.write_bytes(data)
        read = await extract(path, inspect(data, "x.docx").content_type, 4096, 10)
        assert not read.text
        assert (
            read.note(False)
            == "A bot cannot read it: it is damaged, or not the kind of file its name says."
        )


async def test_scanned_pdf_uses_largest_page_picture_and_strips_metadata(tmp_path: Path) -> None:
    content = scanned_pdf_with_two_images()
    path = tmp_path / "scan.pdf"
    path.write_bytes(content)

    reading = await extract(path, "application/pdf", len(content), 5, max_images=1)

    assert reading.reason is None
    assert reading.text == ""
    assert reading.read == reading.total == 1
    assert len(reading.pictures) == 1
    picture, width, height = reading.pictures[0]
    assert (width, height) == (1_568, 784)
    assert len(picture) <= 3_750_000
    with Image.open(io.BytesIO(picture)) as opened:
        assert opened.format == "JPEG"
        assert opened.size == (width, height)
        assert not opened.getexif()
        assert "icc_profile" not in opened.info
    assert (
        reading.for_model("scan.pdf")
        == "[The person attached scan.pdf, a PDF document of 1 page. It has no text, "
        "so pictures of its pages follow, from the first.]"
    )


async def test_scanned_pdf_picture_count_and_decoded_budgets(tmp_path: Path) -> None:
    small = scanned_pdf([(64, 64)] * 21)
    path = tmp_path / "many.pdf"
    path.write_bytes(small)
    limited = await extract(path, "application/pdf", len(small), 21, max_images=100)
    assert len(limited.pictures) == 20
    assert limited.total == 21
    assert "Only 20 of its 21 pages are shown." in limited.for_model("many.pdf")

    decoded = scanned_pdf([(1_024, 1_024)] * 17)
    path.write_bytes(decoded)
    bounded = await extract(path, "application/pdf", len(decoded), 17, max_images=20)
    assert len(bounded.pictures) == 16
    assert sum(len(picture) for picture, _, _ in bounded.pictures) <= 10 << 20


async def test_scanned_pdf_picture_opt_in_and_hostile_dimensions(tmp_path: Path) -> None:
    content = scanned_pdf([(200, 100)])
    path = tmp_path / "scan.pdf"
    path.write_bytes(content)
    text_only = await extract(path, "application/pdf", len(content), 1)
    assert text_only.pictures == ()

    with_text = pdf(1)
    path.write_bytes(with_text)
    readable = await extract(path, "application/pdf", len(with_text), 1, max_images=1)
    assert readable.text == "[Page 1]\nhello"
    assert readable.pictures == ()

    oversized = scanned_pdf([(4_097, 4_097)])
    path.write_bytes(oversized)
    rejected = await extract(path, "application/pdf", len(oversized), 1, max_images=1)
    assert rejected.reason is None
    assert rejected.pictures == ()

    path.write_bytes(b"%PDF-1.7\nnot a pdf")
    damaged = await extract(path, "application/pdf", 4096, 1, max_images=1)
    assert damaged.reason == "it is damaged, or not the kind of file its name says"


def test_a_long_text_cut_inside_a_character_is_still_text() -> None:
    long = ("a" + "\u20ac" * 100_000).encode()
    for cut in range(HEAD_BYTES - 3, HEAD_BYTES + 1):
        # Every place a three-byte character can be cut.
        head = b"b" * (HEAD_BYTES - cut) + long
        assert inspect(head[:HEAD_BYTES], "note.md").content_type == "text/markdown"
    assert inspect("\u20ac".encode()[:2], "note.md").kind == "other"
    assert inspect(b"\xff" + long[: HEAD_BYTES - 1], "note.md").kind == "other"


async def test_waiting_for_another_document_is_not_counted_as_reading_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "file.pdf"
    path.write_bytes(b"%PDF-")

    async def read(*_: object) -> dict[str, object]:
        return {"text": "hello", "unit": "pages", "read": 1, "total": 1, "cut": False}

    readers = asyncio.Semaphore(0)
    monkeypatch.setattr(reading, "isolated", read)
    monkeypatch.setattr(reading, "_READERS", readers)
    monkeypatch.setattr(reading, "_READ_SECONDS", 1)
    waiting = asyncio.create_task(extract(path, "application/pdf", 1 << 20, 1))
    await asyncio.sleep(1.2)
    readers.release()
    assert (await waiting).text == "hello"
