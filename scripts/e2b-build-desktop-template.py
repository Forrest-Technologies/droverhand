#!/usr/bin/env python3
"""Build drover-desktop, the template DroverHand starts a sandbox with a screen from.

It is E2B's public desktop image at 2 vCPU and 2 GB, about a quarter of the public image's cost per second. Run it once
for the E2B account whose key the server uses, and again to pick up a newer public desktop image:

    E2B_API_KEY=... python3 scripts/e2b-build-desktop-template.py

--cpu and --memory-mb change the size, within the limits of the account's plan. Only the Python standard library is
used, so nothing is installed.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

SOURCE_TEMPLATE = "desktop"
DEFAULT_NAME = "drover-desktop"


def call(api: str, key: str, method: str, path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(f"{api}{path}", data=data, method=method)
    request.add_header("X-API-Key", key)
    request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            text = response.read().decode()
    except urllib.error.HTTPError as error:
        sys.exit(f"E2B answered {method} {path} with HTTP {error.code}: {error.read().decode(errors='replace')[:500]}")
    return json.loads(text) if text.strip() else {}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default=DEFAULT_NAME)
    parser.add_argument("--cpu", type=int, default=2)
    parser.add_argument("--memory-mb", type=int, default=2048)
    parser.add_argument("--domain", default=os.environ.get("E2B_DOMAIN", "e2b.app"))
    arguments = parser.parse_args()

    key = os.environ.get("E2B_API_KEY", "")
    if not key.startswith("e2b_"):
        sys.exit("Set E2B_API_KEY to the key of the account the template belongs in.")

    api = f"https://api.{arguments.domain}"
    created = call(
        api,
        key,
        "POST",
        "/v3/templates",
        {"name": arguments.name, "cpuCount": arguments.cpu, "memoryMB": arguments.memory_mb},
    )
    template_id, build_id = created["templateID"], created["buildID"]
    call(api, key, "POST", f"/v2/templates/{template_id}/builds/{build_id}", {"fromTemplate": SOURCE_TEMPLATE})
    print(f"Building {arguments.name} from {SOURCE_TEMPLATE} at {arguments.cpu} vCPU and {arguments.memory_mb} MB.")

    while True:
        time.sleep(5)
        status = call(api, key, "GET", f"/templates/{template_id}/builds/{build_id}/status")
        state = status.get("status")
        if state == "ready":
            print(f"Built {arguments.name} ({template_id}).")
            return
        if state == "error":
            reason = status.get("reason") or {}
            sys.exit(f"The build failed: {reason.get('message', 'no reason given')}")
        print(f"  {state}")


if __name__ == "__main__":
    main()
