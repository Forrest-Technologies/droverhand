"""Upload a signed ai.droverhand.client app bundle to the Google Play internal testing track.

CI only. The access token comes from Workload Identity Federation in the workflow
(PLAY_ACCESS_TOKEN); there is no JSON key. The workflow runs preflight-distribution.py
first and stops there while a license review is open. Local builders stop at a verified
signed bundle, see tools/build-signed-aab.sh.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

HOST = "https://androidpublisher.googleapis.com"
PACKAGE_NAME = "ai.droverhand.client"
EDITS = f"/androidpublisher/v3/applications/{PACKAGE_NAME}/edits"
TRACK = "/tracks/internal"
STATUSES = ("completed", "draft")

PlayRequest = Callable[..., dict]


class PlayRequestError(Exception):
    pass


def play_request(
    token: str,
    method: str,
    path: str,
    body: dict | BinaryIO | None = None,
    content_type: str = "application/json",
) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    data: bytes | BinaryIO | None = None
    if body is not None:
        headers["Content-Type"] = content_type
        if content_type == "application/json":
            data = json.dumps(body).encode()
        else:
            data = body
            headers["Content-Length"] = str(os.fstat(body.fileno()).st_size)
    request = Request(HOST + path, data=data, method=method, headers=headers)
    try:
        with urlopen(request, timeout=180) as response:
            return json.loads(response.read() or "{}")
    except HTTPError as error:
        try:
            status = json.load(error).get("error", {})
            reason = status.get("status") or (status.get("errors") or [{}])[0].get("reason")
        except (ValueError, TypeError, AttributeError):
            reason = None
        raise PlayRequestError(
            f"Google Play {method} returned HTTP {error.code} ({reason or 'unknown reason'})."
        ) from None


def publish(request: PlayRequest, bundle: Path, code: int, name: str, status: str) -> None:
    edit = quote(request("POST", EDITS, {})["id"], safe="")
    path = f"{EDITS}/{edit}"
    try:
        existing = request("GET", path + TRACK)
        versions = [
            int(version)
            for release in existing.get("releases", [])
            for version in release.get("versionCodes", [])
        ]
        if versions and max(versions) >= code:
            raise PlayRequestError(
                f"Internal testing already has version {max(versions)}; version code {code} must be higher."
            )
        with bundle.open("rb") as stream:
            upload = request(
                "POST",
                f"/upload{path}/bundles?uploadType=media",
                stream,
                "application/octet-stream",
            )
        if int(upload["versionCode"]) != code:
            raise PlayRequestError("The uploaded bundle version code does not match the requested one.")
        request(
            "PUT",
            path + TRACK,
            {
                "track": "internal",
                "releases": [{"name": name, "versionCodes": [str(code)], "status": status}],
            },
        )
        request("POST", path + ":commit")
    except Exception:
        discard_edit(request, path)
        raise
    print(f"Committed {name} (version {code}, {status}) to Play internal testing.")


def discard_edit(request: PlayRequest, path: str) -> None:
    try:
        request("DELETE", path)
    except Exception:
        print("The unused Play edit could not be discarded. Edits expire automatically.", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("code", type=int)
    parser.add_argument("name", help="release name shown in Play Console")
    parser.add_argument("--status", choices=STATUSES, default="completed")
    args = parser.parse_args(argv)
    token = os.environ.get("PLAY_ACCESS_TOKEN", "")
    if not token:
        print("PLAY_ACCESS_TOKEN is required.", file=sys.stderr)
        return 1
    if args.code < 1 or not args.bundle.is_file():
        print("Give an existing bundle and a positive version code.", file=sys.stderr)
        return 1

    def request(method, path, body=None, content_type="application/json"):
        return play_request(token, method, path, body, content_type)

    try:
        publish(request, args.bundle, args.code, args.name, args.status)
    except PlayRequestError as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
