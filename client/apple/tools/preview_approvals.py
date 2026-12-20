"""Scoped approvals for the pinned Apple previews. Nothing here grants one.

notices/pending-reviews.json lists what needs a decision. notices/preview-approvals.json records the
evidence for each decision, for iOS and the Mac apart. A review opens for one platform only when that
evidence is complete. Each approval names the SHA-256 of the exact scope it covers, so a changed pin,
notice, component, identity or channel needs fresh approvals.

These checks read the form of the evidence offline. They cannot tell whether a link says what the record
claims. Whoever reviews a change to the record must open every link.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path


APPLE_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APPLE_ROOT.parents[1]
# The two maintainers that AGENTS.md section 14 names. Both must approve, so one is never the author.
MAINTAINERS = ("VelocityLabs", "steven-forresttechnologies")
VALID_MONTHS = 6
LINK_RE = re.compile(
    r"https://github\.com/Forrest-Technologies/droverhand/"
    r"(pull/[1-9]\d*#(pullrequestreview|issuecomment)|issues/[1-9]\d*#issuecomment)-[1-9]\d*"
)
# The channel is the one the apple-preview workflow really uses.
PLATFORMS = {
    "ios": {
        "application": "ai.droverhand.client",
        "channel": "TestFlight, internal testers only",
        "slice": "ios-arm64",
    },
    "mac": {
        "application": "com.forresttechnologies.drover.client",
        "channel": "Notarized disk image in a public GitHub prerelease",
        "slice": "ios-arm64_x86_64-maccatalyst",
    },
}


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def scope(platform: str, review: dict, notices: Path) -> dict:
    """Everything an approval covers, read from the pins and the notice inventory."""
    target = PLATFORMS[platform]
    lines = (notices / "texts.sha256").read_text().splitlines()
    hashes = {name: digest for digest, name in (line.split() for line in lines)}
    value = {
        "review": review["id"],
        "kind": review["kind"],
        **target,
        "frameworks": read(APPLE_ROOT / "audit" / "pins.json")["shippedSlices"][target["slice"]],
        "components": [
            {
                "name": item["name"],
                "version": item["version"],
                "terms": item["terms"],
                "texts": {Path(text).name: hashes[Path(text).name] for text in item["texts"]},
            }
            for item in read(notices / "components.json")["components"]
            if review["id"] in item.get("reviews", [])
        ],
    }
    if review["kind"] == "obligation":
        value["documentation"] = decision(platform, review, notices).get("documentation")
    return value


def decision(platform: str, review: dict, notices: Path) -> dict:
    path = notices / "preview-approvals.json"
    decisions = read(path)["decisions"] if path.is_file() else {}
    return decisions.get(platform, {}).get(review["id"]) or {}


def scope_digest(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def status(platform: str, review: dict, notices: Path, today: date | None = None) -> tuple[list[str], date | None]:
    """Return the missing evidence and, once two approvals are recorded, the expiry date."""
    today = today or datetime.now(timezone.utc).date()
    covered = scope(platform, review, notices)
    digest = scope_digest(covered)
    record = decision(platform, review, notices)

    missing = []
    approvals = record.get("approvals") or []
    dates = {item.get("maintainer"): past_date(item.get("date"), today) for item in approvals if linked(item, digest)}
    for maintainer in MAINTAINERS:
        if dates.get(maintainer) is None:
            missing.append(f"a dated, linked approval by {maintainer} for scope {digest}")
    if len(approvals) > len(MAINTAINERS) or len({item.get("link") for item in approvals}) != len(approvals):
        missing.append("exactly one approval, with its own link, from each maintainer")
    expires = None
    if not missing and review["kind"] == "approval":
        expires = months_after(max(dates[name] for name in MAINTAINERS), VALID_MONTHS)
        if today >= expires:
            missing.append(f"fresh approvals, because these expired on {expires}")

    if review["kind"] == "approval":
        missing += patent_evidence(record, digest, today)
    elif review["kind"] == "obligation":
        missing += documentation_evidence(covered, notices)
    return missing, expires


def patent_evidence(record: dict, digest: str, today: date) -> list[str]:
    missing = []
    counsel = record.get("counsel") or {}
    entities = counsel.get("distributingEntities")
    if (
        not linked(counsel, digest)
        or past_date(counsel.get("date"), today) is None
        or counsel.get("exposure") != "resolved"
        or not isinstance(entities, list)
        or not entities
        or not all(isinstance(name, str) and name.strip() for name in entities)
    ):
        missing.append("a dated, linked counsel disposition that names each distributing entity")
    replacement = record.get("replacement") or {}
    due = parse_date(replacement.get("reviewBy"))
    if not replacement.get("owner") or due is None or due < today:
        missing.append("a replacement owner with a review date that has not passed")
    return missing


def documentation_evidence(covered: dict, notices: Path) -> list[str]:
    """The named document must carry the notices that ask for it, word for word."""
    relative = covered["documentation"]
    path = REPO_ROOT / relative if isinstance(relative, str) and relative else None
    if path is None or not path.is_file():
        return ["the supporting documentation that accompanies this distribution"]
    document = path.read_text(encoding="utf-8")
    names = [name for component in covered["components"] for name in component["texts"]]
    absent = [name for name in names if (notices / "texts" / name).read_text(encoding="utf-8").rstrip() not in document]
    return [f"{', '.join(absent)} in {relative}"] if absent else []


def linked(item: dict, digest: str) -> bool:
    return item.get("scope") == digest and LINK_RE.fullmatch(str(item.get("link"))) is not None


def parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def past_date(value: object, today: date) -> date | None:
    parsed = parse_date(value)
    return parsed if parsed is not None and parsed <= today else None


def months_after(start: date, months: int) -> date:
    years, month = divmod(start.month - 1 + months, 12)
    year = start.year + years
    return date(year, month + 1, min(start.day, calendar.monthrange(year, month + 1)[1]))
