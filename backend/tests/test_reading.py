import io
import zipfile
from pathlib import Path

import pytest

from drover.files.inspection import inspect
from drover.files.reading import extract
from drover.files.settings import FileSettings
from drover.policy import Policy
from tests.test_documents import pdf


def archive(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as output:
        for name, xml in parts.items():
            output.writestr(name, xml)
    return buffer.getvalue()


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
