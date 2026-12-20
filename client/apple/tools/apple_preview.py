#!/usr/bin/env python3
"""Decide what the apple-preview workflow may build and release. Reads no secret.

plan       reports every open gate, then writes the version and the open platforms for later jobs
toolchain  fails when this Mac lacks the pinned Xcode, Node.js or Apple SDK
scopes     prints the exact scope that each maintainer review must approve, with its SHA-256
slices     checks a packaged app's frameworks against the audited slices

A closed license gate skips the release. A broken environment setting or push configuration fails the run.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import apple_signing
import catalyst_signing
import preview_approvals
from apple_push_config import load_push_config
from apple_release import CLIENT_ROOT, NOTICES, RELEASE_IDENTITY, fail, pending_reviews, read_json
from catalyst_release import CATALYST_SLICE, MAC_IDENTITY, parse_macos_version


ENVIRONMENT = "apple-preview"
RELEASE_REF = "refs/heads/develop"
# 0.1.0-preview.4 already shipped under the earlier Mac identity, so a run number alone would repeat or go back.
BUILD_OFFSET = 100
MAXIMUM_PREVIEW = 99998
SLICES = {"ios": "ios-arm64", "mac": CATALYST_SLICE}
IDENTITIES = {"ios": RELEASE_IDENTITY, "mac": MAC_IDENTITY}


def versions(run_number: str) -> dict[str, str]:
    marketing = read_json(CLIENT_ROOT / "package.json")["version"]
    if not re.fullmatch(r"\d+\.\d+\.\d+", marketing):
        fail(f"client/package.json must hold a version like 1.2.3, found {marketing!r}")
    if not re.fullmatch(r"[1-9]\d{0,8}", run_number):
        fail("GITHUB_RUN_NUMBER must be a positive integer.")
    build = int(run_number) + BUILD_OFFSET
    if build > MAXIMUM_PREVIEW:
        fail(f"Build {build} is over {MAXIMUM_PREVIEW}, the largest Mac preview number.")
    mac = f"{marketing}-preview.{build}"
    parse_macos_version(mac)
    return {"version": marketing, "build": str(build), "mac_version": mac}


def github(path: str) -> dict | None:
    """Return None when GitHub does not answer, so an unreadable setting stays closed."""
    result = subprocess.run(["gh", "api", path], capture_output=True, text=True, check=False)
    return json.loads(result.stdout) if result.returncode == 0 else None


def environment_gates(repository: str) -> list[str]:
    """Without these settings the signing jobs would run with no approval."""
    root = f"repos/{repository}/environments/{ENVIRONMENT}"
    environment = github(root)
    policies = github(f"{root}/deployment-branch-policies")
    if environment is None or policies is None:
        return [f"The {ENVIRONMENT} environment settings could not be read"]
    gates = []
    rules = environment.get("protection_rules") or []
    if not any(rule.get("type") == "required_reviewers" and rule.get("reviewers") for rule in rules):
        gates.append(f"The {ENVIRONMENT} environment has no required reviewer")
    allowed = sorted((item.get("type"), item.get("name")) for item in policies.get("branch_policies") or [])
    if allowed != [("branch", "develop")]:
        named = ", ".join(f"{kind} {name}" for kind, name in allowed) or "nothing"
        gates.append(f"The {ENVIRONMENT} environment must allow only the branch develop, found {named}")
    return gates


def summary(title: str, gates: list[str]) -> str:
    return "\n".join([f"### {title}", "", *(f"- {gate}" for gate in gates or ["Open"]), ""])


def append(variable: str, text: str) -> None:
    with open(os.environ[variable], "a", encoding="utf-8") as file:
        file.write(text + "\n")


def plan() -> None:
    event, ref = os.environ["GITHUB_EVENT_NAME"], os.environ["GITHUB_REF"]
    if event not in {"push", "workflow_dispatch"} or (event == "push" and ref != RELEASE_REF):
        fail(f"Nothing here runs for {event} on {ref}.")
    chosen = versions(os.environ["GITHUB_RUN_NUMBER"])
    push = load_push_config()
    reviews = {"ios": apple_signing.review_gates(), "mac": catalyst_signing.review_gates()}
    settings = environment_gates(os.environ["GITHUB_REPOSITORY"])

    released = [name for name, gates in reviews.items() if not gates] if event == "push" else []
    builds = released if event == "push" else list(reviews)
    report = "\n".join(
        [
            summary(f"iOS license gates for {IDENTITIES['ios']}", reviews["ios"]),
            summary(f"Mac license gates for {IDENTITIES['mac']}", reviews["mac"]),
            summary("Approval settings", settings),
            f"Version {chosen['mac_version']}, iOS build {chosen['build']}, push {'on' if push.configured else 'off'}.",
            "This run signs nothing." if not released else f"Waiting for approval: {', '.join(released)}.",
        ]
    )
    print(report)
    append("GITHUB_STEP_SUMMARY", report)
    if released and settings:
        fail("Signing needs a protected environment. See docs/ios-release.md.")
    for name, gates in reviews.items():
        if gates:
            print(f"::notice::{name} distribution is closed. {len(gates)} license gates remain.")
    outputs = {**chosen, "builds": json.dumps(builds)}
    outputs |= {f"release_{name}": str(name in released).lower() for name in reviews}
    append("GITHUB_OUTPUT", "\n".join(f"{key}={value}" for key, value in outputs.items()))


def scopes() -> None:
    for platform in preview_approvals.PLATFORMS:
        for review in pending_reviews()["items"]:
            value = preview_approvals.scope(platform, review, NOTICES)
            print(f"{platform} {review['id']} scope {preview_approvals.scope_digest(value)}")
            print(json.dumps(value, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan")
    commands.add_parser("toolchain")
    commands.add_parser("scopes")
    slices = commands.add_parser("slices")
    slices.add_argument("platform", choices=SLICES)
    slices.add_argument("frameworks", type=Path)
    args = parser.parse_args(argv)
    if args.command == "plan":
        plan()
    elif args.command == "toolchain":
        apple_signing.require_open("The Apple build", apple_signing.build_gates())
    elif args.command == "scopes":
        scopes()
    else:
        apple_signing.require_audited_slices(args.frameworks, SLICES[args.platform])
    return 0


if __name__ == "__main__":
    sys.exit(main())
