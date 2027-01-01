"""Provider metadata shared by connection settings and price lookup."""

import json
from pathlib import Path

KINDS: list[dict[str, object]] = json.loads(Path(__file__).with_name("kinds.json").read_bytes())
