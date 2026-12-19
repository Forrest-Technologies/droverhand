"""One-shot PDF inspection with per-process resource and stream budgets."""

import base64
import io
import json
import resource
import sys

from PIL import Image
from pypdf import PdfReader, apply_configuration
from pypdf.errors import LimitReachedError, PyPdfError
from pypdf.generic import DictionaryObject, IndirectObject, StreamObject

LIMIT = 1 << 20


class Oversized(Exception):
    pass


class ComplexDocument(Exception):
    pass


def inspect_objects(reader: PdfReader) -> None:
    count = sum(len(objects) for objects in reader.xref.values()) + len(reader.xref_objStm)
    if count > 257:
        raise ComplexDocument
    streams = decoded = interiors = 0
    for generation, entries in reader.xref.items():
        for number in list(entries):
            if (
                not number
                or generation == 65535
                or reader.xref_free_entry.get(generation, {}).get(number)
            ):
                continue
            obj = reader.get_object(IndirectObject(number, generation, reader))
            if not isinstance(obj, DictionaryObject):
                continue
            if obj.get("/Type") == "/Pages":
                interiors += 1
                if interiors > 4:
                    raise ComplexDocument
                if int(str(obj.get("/Count", 0))) > 10:
                    raise Oversized
            if not isinstance(obj, StreamObject):
                continue
            streams += 1
            if streams > 64 or "/F" in obj or obj.get("/Type") == "/EmbeddedFile":
                raise ComplexDocument
            filters = obj.get("/Filter")
            if filters is not None:
                resolved = filters.get_object()
                names = resolved if isinstance(resolved, list) else [resolved]
                if any(
                    str(name.get_object())
                    not in {
                        "/FlateDecode",
                        "/ASCIIHexDecode",
                        "/ASCII85Decode",
                        "/LZWDecode",
                        "/RunLengthDecode",
                        "/DCTDecode",
                    }
                    for name in names
                ):
                    raise ComplexDocument
            if obj.get("/Subtype") == "/Image":
                width, height = (int(str(obj[k])) for k in ("/Width", "/Height"))
                if min(width, height) <= 0:
                    raise ValueError
                if width * height > 4_000_000:
                    raise Oversized
            length = len(obj.get_data())
            decoded += length
            if length > LIMIT or decoded > 2 * LIMIT:
                raise Oversized


def preview(data: bytes) -> dict[str, object]:
    if len(data) > LIMIT:
        raise Oversized
    Image.MAX_IMAGE_PIXELS = 4_000_000
    reader = PdfReader(
        io.BytesIO(data),
        strict=True,
        root_object_recovery_limit=256,
        xref_stream_maximum_entries=256,
        xref_rebuild_maximum_entries=256,
    )
    if reader.is_encrypted:
        raise ValueError
    inspect_objects(reader)
    if len(reader.pages) > 10:
        raise Oversized
    if not reader.pages:
        raise ValueError
    pages = []
    characters = 0
    for number, page in enumerate(reader.pages, 1):
        images = page.images
        if len(images) > 4:
            raise ComplexDocument
        text = page.extract_text().strip()
        characters += len(text.encode("utf-16-le")) // 2
        if characters > 16384:
            raise Oversized
        picture = None
        area = 0
        for item in images:
            image = item.image
            if image is None:
                continue
            pixels = image.width * image.height
            if pixels > 4_000_000 or len(item.data or b"") > LIMIT:
                raise Oversized
            if not text and pixels > area:
                output = io.BytesIO()
                rgb = image.convert("RGB")
                rgb.info.clear()
                rgb.save(output, format="PNG")
                if output.tell() <= LIMIT:
                    area = pixels
                    picture = base64.b64encode(output.getvalue()).decode("ascii")
        pages.append({"number": number, "text": text, "image": picture})
    return {"pages": pages}


def main() -> dict[str, object]:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 3))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    try:
        with apply_configuration(
            jbig2dec_binary=None,
            zlib_maximum_output_length=LIMIT,
            lzw_maximum_output_length=LIMIT,
            run_length_maximum_output_length=LIMIT,
            ascii85_maximum_output_length=LIMIT,
            brotli_maximum_output_length=LIMIT,
            maximum_declared_stream_length=LIMIT,
            stream_decoding_work_maximum_length=2 * LIMIT,
            stream_parsing_work_maximum_count=64,
            image_maximum_buffer_size=4 * LIMIT,
            page_tree_maximum_entries=256,
            page_tree_maximum_depth=6,
        ):
            return preview(sys.stdin.buffer.read(LIMIT + 1))
    except Oversized:
        return {"refusal": "tooLarge"}
    except (MemoryError, RecursionError, LimitReachedError, ComplexDocument):
        return {"refusal": "tooComplex"}
    except (
        PyPdfError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        ArithmeticError,
        AttributeError,
    ):
        # Untrusted parser diagnostics can contain private document content.
        return {"refusal": "malformed"}


if __name__ == "__main__":
    print(json.dumps(main(), allow_nan=False))
