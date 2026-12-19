"""One-shot image decoder. Run with an empty environment and bounded stdin."""

import io
import resource
import sys


def main() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (5, 6))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
    from PIL import Image

    with Image.open(io.BytesIO(sys.stdin.buffer.read()), formats=("PNG", "JPEG", "WEBP")) as source:
        w, h = source.size
        if max(w, h) > 32768 or w * h > 32_000_000 or getattr(source, "n_frames", 1) != 1:
            raise ValueError
        square = min(w, h)
        x, y = (w - square) // 2, (h - square) // 2
        edge = min(256, square)
        result = source.crop((x, y, x + square, y + square)).convert("RGBA")
        result = result.resize((edge, edge), Image.Resampling.BICUBIC)
        result.info.clear()
        result.save(sys.stdout.buffer, format="PNG")


if __name__ == "__main__":
    main()
