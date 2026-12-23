"""Compare the release inputs to the Apple preview policy reviewed in the PR."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import desktop_notices

APPLE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APPLE_ROOT.parents[1]
# The channel is the one the apple-preview workflow really uses.
PLATFORMS = {
    "ios": {
        "application": "ai.droverhand.client",
        "channel": "TestFlight, internal testers only",
        "slice": "ios-arm64",
    },
    "mac": {
        "application": "ai.droverhand.client",
        "channel": "Notarized disk image in a public GitHub prerelease",
        "slice": "ios-arm64_x86_64-maccatalyst",
    },
}


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def scope(platform: str, notices: Path) -> dict:
    """Bind one channel to its binaries and the entire shared notice inventory."""
    target = PLATFORMS[platform]
    return {
        **target,
        "frameworks": read(APPLE_ROOT / "audit" / "pins.json")["shippedSlices"][target["slice"]],
        "archives": (APPLE_ROOT / "frameworks.sha256").read_text().splitlines(),
        "components": read(notices / "components.json")["components"],
        "reviews": read(notices / "pending-reviews.json")["items"],
        "texts": (notices / "texts.sha256").read_text().splitlines(),
        # Only the Mac app carries the desktop helper.
        **({"desktop": desktop_notices.scope()} if platform == "mac" else {}),
    }


def scope_digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def missing(platform: str, notices: Path) -> list[str]:
    path = notices / "preview-approvals.json"
    policy = read(path) if path.is_file() else {}
    covered = scope(platform, notices)
    if policy.get("previews", {}).get(platform) != scope_digest(covered):
        return [f"Review changed {platform} preview inputs against the dependency policy"]
    return documentation_evidence(covered, notices)


def documentation_evidence(covered: dict, notices: Path) -> list[str]:
    """The named document must carry the notices that ask for it, word for word."""
    relative = "client/apple/README.md"
    path = REPO_ROOT / relative
    if not path.is_file():
        return ["the supporting documentation that accompanies this distribution"]
    document = path.read_text(encoding="utf-8")
    names = [
        Path(text).name for component in covered["components"]
        if "native-supporting-documentation" in component.get("reviews", [])
        for text in component["texts"]
    ]
    absent = [name for name in names if (notices / "texts" / name).read_text(encoding="utf-8").rstrip() not in document]
    return [f"{', '.join(absent)} in {relative}"] if absent else []
