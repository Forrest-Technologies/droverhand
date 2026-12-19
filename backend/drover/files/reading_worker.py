"""Extract document text without resolving external relationships or writing archive members."""

from __future__ import annotations

import base64
import importlib
import io
import json
import posixpath
import resource
import sys
import warnings
import zipfile
from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, TreeBuilder
from xml.parsers import expat

# The PDF and picture libraries cost about 100 ms of the roughly 130 ms this one-shot
# process takes to start. Word, Excel and PowerPoint files use neither, so only the PDF
# path loads them. main() loads them before the resource limits so the PDF budget is unchanged.
if TYPE_CHECKING:
    from PIL import Image
    from pypdf import PageObject, PdfReader

MAX_UNITS = 100_000
MAX_EXPANDED = 64 << 20
MAX_PICTURES = 20
MAX_PICTURE_EDGE = 1_568
MAX_PICTURE_BYTES = 3_750_000
MAX_PICTURE_BYTES_TOTAL = 10 << 20
MAX_DECODED_BYTES = 64 << 20
MAX_SOURCE_PIXELS = MAX_DECODED_BYTES // 4
JPEG_QUALITY = 85


class Collected:
    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.remaining = MAX_UNITS * 2
        self.cut = False

    def add(self, piece: str) -> None:
        if self.cut:
            return
        chunk = piece.encode("utf-16-le")
        self.cut = len(chunk) > self.remaining
        self.parts.append(chunk[: self.remaining])
        self.remaining = max(0, self.remaining - len(chunk))

    def result(self, unit: str | None = None, read: int = 0, total: int = 0) -> dict[str, object]:
        return {
            "text": b"".join(self.parts).decode("utf-16-le", "ignore").rstrip(),
            "cut": self.cut,
            "unit": unit,
            "read": read,
            "total": total,
        }


# Rust candidate: the element callbacks below run in Python for every node. A sheet of
# 10,000 rows by 14 cells (290,000 nodes, near the limit) costs 0.30 s of CPU, about nine
# tenths of it here. Benchmark sheets and slides at the node limit against the 4 s CPU
# budget. Preserve the depth, node and attribute limits, the DOCTYPE refusal and name stripping.
def xml(archive: zipfile.ZipFile, path: str) -> Element:
    info = archive.getinfo(path)
    if info.file_size > 20_000_000:
        raise ValueError
    builder = TreeBuilder()
    parser = expat.ParserCreate(namespace_separator="}")
    depth = nodes = 0

    def start(name: str, attrs: dict[str, str]) -> None:
        nonlocal depth, nodes
        depth += 1
        nodes += 1
        if depth > 128 or nodes > 300_000 or len(attrs) > 128:
            raise ValueError
        builder.start(name.rsplit("}", 1)[-1], attrs)

    def end(name: str) -> None:
        nonlocal depth
        depth -= 1
        builder.end(name.rsplit("}", 1)[-1])

    def reject(*args: object) -> None:
        raise ValueError

    parser.StartDoctypeDeclHandler = reject
    parser.StartElementHandler = start
    parser.CharacterDataHandler = builder.data
    parser.EndElementHandler = end
    with archive.open(info) as stream:
        parser.ParseFile(stream)
    return builder.close()


def paragraphs(root: Element, out: Collected, *, slide: bool = False) -> None:
    for paragraph in root.iter("p"):
        text = "".join(node.text or "" for node in paragraph.iter("t"))
        if text or not slide:
            out.add(text + "\n")
        if out.cut:
            break


def worksheet(root: Element, out: Collected, strings: list[str]) -> None:
    for row in root.iter("row"):
        for index, cell in enumerate(row.findall("c")):
            if index:
                out.add("\t")
            value = cell.findtext("v", "")
            if cell.get("t") == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter("t"))
            elif (
                cell.get("t") == "s"
                and value.isdecimal()
                and len(value) < 10
                and int(value) < len(strings)
            ):
                value = strings[int(value)]
            out.add(value)
            if out.cut:
                return
        out.add("\n")
    out.add("\n")


def office(data: bytes, kind: str, limit: int) -> dict[str, object]:
    out = Collected()
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if (
            len(entries) > 4096
            or len(set(archive.namelist())) != len(entries)
            or sum(e.file_size for e in entries) > MAX_EXPANDED
        ):
            raise ValueError
        if any(
            e.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED) or e.flag_bits & 1
            for e in entries
        ):
            raise ValueError
        if kind == "docx":
            paragraphs(xml(archive, "word/document.xml"), out)
            return out.result()
        slides = kind == "pptx"
        folder, main, unit, tag = (
            ("ppt", "presentation.xml", "slides", "sldId")
            if slides
            else ("xl", "workbook.xml", "sheets", "sheet")
        )
        links = xml(archive, f"{folder}/_rels/{main}.rels")
        targets = {
            link.attrib["Id"]: link.attrib["Target"]
            for link in links
            if link.get("TargetMode", "Internal") == "Internal"
        }
        strings = []
        if not slides and "xl/sharedStrings.xml" in archive.namelist():
            strings = [
                "".join(n.text or "" for n in item.iter("t"))
                for item in xml(archive, "xl/sharedStrings.xml").iter("si")
            ]
        parts = list(xml(archive, f"{folder}/{main}").iter(tag))
        read = 0
        for item in parts[:limit]:
            read += 1
            key = next((v for k, v in item.attrib.items() if k.endswith("}id")), None)
            if key is None or key not in targets:
                continue
            path = posixpath.normpath(posixpath.join(folder, targets[key])).lstrip("/")
            if not path.startswith(folder + "/"):
                raise ValueError
            part = xml(archive, path)
            if slides:
                out.add(f"[Slide {read}]\n")
                paragraphs(part, out, slide=True)
                out.add("\n")
            else:
                out.add(f"[Sheet {item.get('name', '')}]\n")
                worksheet(part, out, strings)
            if out.cut:
                break
        return out.result(unit, read, len(parts))


def _largest_picture(page: PageObject) -> Image.Image | None:
    largest: Image.Image | None = None
    area = 0
    for item in page.images:
        image = item.image
        if image is None:
            continue
        raw = item.data
        if raw is not None and raw.startswith(b"\xff\xd8\xff") and len(raw) > MAX_PICTURE_BYTES:
            image.close()
            raise ValueError
        width, height = image.size
        pixels = width * height
        if pixels > area:
            if largest is not None:
                largest.close()
            largest, area = image, pixels
        else:
            image.close()
    return largest


def page_pictures(reader: PdfReader, pages: int) -> list[dict[str, object]]:
    from PIL import Image, ImageOps

    pictures: list[dict[str, object]] = []
    encoded_total = decoded_total = 0
    Image.MAX_IMAGE_PIXELS = MAX_SOURCE_PIXELS
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        for page in reader.pages[: min(pages, MAX_PICTURES)]:
            source = _largest_picture(page)
            if source is None:
                continue
            try:
                width, height = source.size
                pixels = width * height
                decoded = pixels * 4
                if (
                    width <= 0
                    or height <= 0
                    or pixels > MAX_SOURCE_PIXELS
                    or decoded_total + decoded > MAX_DECODED_BYTES
                ):
                    break
                fitted = ImageOps.exif_transpose(source).convert("RGB")
                try:
                    fitted.info.clear()
                    fitted.thumbnail((MAX_PICTURE_EDGE, MAX_PICTURE_EDGE), Image.Resampling.LANCZOS)
                    output = io.BytesIO()
                    fitted.save(output, format="JPEG", quality=JPEG_QUALITY, optimize=True)
                    content = output.getvalue()
                    if (
                        len(content) > MAX_PICTURE_BYTES
                        or encoded_total + len(content) > MAX_PICTURE_BYTES_TOTAL
                    ):
                        break
                    pictures.append(
                        {
                            "data": base64.b64encode(content).decode("ascii"),
                            "width": fitted.width,
                            "height": fitted.height,
                        }
                    )
                    encoded_total += len(content)
                    decoded_total += decoded
                finally:
                    fitted.close()
            finally:
                source.close()
    return pictures


def pdf(data: bytes, limit: int, max_images: int) -> dict[str, object]:
    from pypdf.errors import LimitReachedError

    try:
        return _pdf(data, limit, max_images)
    except LimitReachedError:
        return {"error": "expanded"}


def _pdf(data: bytes, limit: int, max_images: int) -> dict[str, object]:
    from PIL import Image
    from pypdf import PdfReader, apply_configuration

    with apply_configuration(
        jbig2dec_binary=None,
        maximum_declared_stream_length=MAX_EXPANDED,
        stream_decoding_work_maximum_length=MAX_EXPANDED,
        stream_parsing_work_maximum_count=20000,
        page_tree_maximum_page_entries=20000,
        zlib_maximum_output_length=16 << 20,
        ascii85_maximum_output_length=16 << 20,
    ):
        reader = PdfReader(
            io.BytesIO(data),
            strict=True,
            xref_stream_maximum_entries=100000,
            xref_rebuild_maximum_entries=100000,
        )
        if reader.is_encrypted:
            return {"error": "password"}
        out = Collected()
        total = len(reader.pages)
        read = 0
        while read < min(total, limit) and not out.cut:
            text = reader.pages[read].extract_text().strip()
            read += 1
            if text:
                out.add(f"[Page {read}]\n{text}\n\n")
        result = out.result("pages", read, total)
        if not result["text"] and max_images > 0:
            try:
                result["pictures"] = page_pictures(reader, min(read, max_images, MAX_PICTURES))
            except (
                Image.DecompressionBombError,
                Image.DecompressionBombWarning,
                OSError,
                TypeError,
                ValueError,
            ):
                result["pictures"] = []
        return result


def main() -> None:
    kind = sys.argv[1]
    if kind == "pdf":
        for module in ("PIL.Image", "PIL.ImageOps", "pypdf"):
            importlib.import_module(module)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 5))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    limit = int(sys.argv[2])
    max_images = min(MAX_PICTURES, max(0, int(sys.argv[3]))) if len(sys.argv) > 3 else 0
    data = sys.stdin.buffer.read(MAX_EXPANDED + 1)
    if len(data) > MAX_EXPANDED:
        raise ValueError
    result = pdf(data, limit, max_images) if kind == "pdf" else office(data, kind, limit)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
