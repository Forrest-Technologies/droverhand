"""License inventory checks shared by the Android and Apple hosts.

The inventory says what terms each native component carries. The license policy
says which terms need no approval. This module compares the two. It never
approves anything: an unresolved term can only be held by an open review.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# approval: terms that need a recorded maintainer approval.
# terms: a text that matches no identifier on the allowlist yet.
# obligation: permitted terms that ask for something a package check cannot prove.
REVIEW_KINDS = ("approval", "terms", "obligation")


def permitted_terms(repo_root: Path = REPO_ROOT) -> set[str]:
    return set(json.loads((repo_root / "licenses" / "allowed.json").read_text()))


def load_inventory(path: Path) -> list[dict]:
    inventory = json.loads(path.read_text())
    if inventory.get("grantsApproval") is not False:
        raise SystemExit(f"{path.name} must not grant approval.")
    return inventory["components"]


def inventory_problems(components: list[dict], reviews: list[dict], permitted: set[str]) -> list[str]:
    """List every way the inventory, the open reviews and the policy disagree."""
    problems = []
    kinds = {}
    for review in reviews:
        if review["id"] in kinds:
            problems.append(f"{review['id']} is listed twice in pending-reviews.json.")
        if review.get("kind") not in REVIEW_KINDS:
            problems.append(f"{review['id']} needs a kind from {', '.join(REVIEW_KINDS)}.")
        kinds[review["id"]] = review.get("kind")

    refs = set()
    named = set()
    for component in components:
        ref = component["ref"]
        if ref in refs:
            problems.append(f"{ref} is listed twice in components.json.")
        refs.add(ref)
        needed = component.get("reviews", [])
        # Only an unapproved component can wait for its texts: its review blocks distribution.
        awaits_approval = any(kinds.get(review) == "approval" for review in needed)
        if not component.get("terms") or not (component.get("texts") or awaits_approval):
            problems.append(f"{ref} must name its terms and its notice texts.")
        named.update(needed)
        problems.extend(
            f"{ref} needs the review {review}, which pending-reviews.json no longer lists."
            for review in needed
            if review not in kinds
        )
        offered = component.get("offered")
        if offered and not set(component["terms"]) <= set(offered):
            problems.append(f"{ref} selects terms that upstream does not offer.")

        unresolved = [term for term in component.get("terms", []) if term not in permitted]
        holds_terms = any(kinds.get(review) in ("approval", "terms") for review in needed)
        if unresolved and not holds_terms:
            problems.append(f"{ref} carries {', '.join(unresolved)} without an open review.")
        if holds_terms and not unresolved:
            problems.append(f"{ref} waits for a license review, but the policy permits all its terms.")

    problems.extend(f"{review} names no component in components.json." for review in kinds if review not in named)
    return problems


def require_inventory(components: list[dict], reviews: list[dict], repo_root: Path = REPO_ROOT) -> None:
    problems = inventory_problems(components, reviews, permitted_terms(repo_root))
    if problems:
        raise SystemExit("The notice inventory does not match the license policy.\n - " + "\n - ".join(problems))


def notice_text(path: Path) -> str:
    return path.read_text(encoding="utf-8").replace("\r\n", "\n").rstrip()


def review_lines(reviews: list[dict]) -> str:
    return "\n".join(f"- {item['id']} ({item['kind']}): {item['component']}. {item['reason']}" for item in reviews)


def require_packaged(notices: str, expected: dict[str, str], package: str) -> None:
    """Fail when a package lacks any required text, word for word."""
    missing = [name for name, text in expected.items() if not text.strip() or text not in notices]
    if missing:
        raise SystemExit(f"{package} notices are missing or out of date: {', '.join(missing)}")


def npm_name(key: str, meta: dict) -> str:
    """The package name with its scope. A lockfile key can nest node_modules."""
    return meta.get("name") or key.rsplit("node_modules/", 1)[-1]
