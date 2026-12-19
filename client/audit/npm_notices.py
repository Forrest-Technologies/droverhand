"""Verified notices for the React client build inputs and browser components."""
import hashlib
import json
from pathlib import Path


def render(root=Path(__file__).resolve().parent):
    pins = json.loads((root / "pins.json").read_text())
    texts = []
    for relative in pins["noticeFiles"]:
        data = (root / relative).read_bytes()
        if hashlib.sha256(data).hexdigest() != pins["evidenceFiles"][relative]:
            raise ValueError(f"Reviewed notice changed: {relative}")
        texts.append(data.decode().strip())
    return "\n\n".join(texts) + "\n"


if __name__ == "__main__":
    print(render(), end="")
