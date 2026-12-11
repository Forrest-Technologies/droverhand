import argparse
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen


HOST = "https://androidpublisher.googleapis.com"
EDITS = "/androidpublisher/v3/applications/com.forresttechnologies.drover.client/edits"
TRACK = "/tracks/internal"


class PlayRequestError(Exception):
    pass


def play_request(token, method, path, body=None, content_type="application/json"):
    headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        headers["Content-Type"] = content_type
        if content_type == "application/json":
            body = json.dumps(body).encode()
        else:
            headers["Content-Length"] = str(os.fstat(body.fileno()).st_size)
    try:
        with urlopen(Request(HOST + path, data=body, method=method, headers=headers), timeout=180) as response:
            return json.loads(response.read() or "{}")
    except HTTPError as error:
        try:
            status = json.load(error).get("error", {})
            reason = status.get("status") or (status.get("errors") or [{}])[0].get("reason")
        except (ValueError, TypeError, AttributeError):
            reason = None
        raise PlayRequestError(f"Google Play {method} returned HTTP {error.code} ({reason or 'unknown reason'}).") from None


def publish(request, bundle, code, display, channel):
    edit = quote(request("POST", EDITS, {})["id"], safe="")
    path = f"{EDITS}/{edit}"
    try:
        existing = request("GET", path + TRACK)
        versions = [int(version) for release in existing.get("releases", [])
                    for version in release.get("versionCodes", [])]
        if versions and max(versions) >= code:
            print(f"Internal testing already has version {max(versions)}. Skipping version {code}.")
            discard_edit(request, path)
            return

        with bundle.open("rb") as stream:
            upload = request("POST", f"/upload{path}/bundles?uploadType=media", stream, "application/octet-stream")
        if int(upload["versionCode"]) != code:
            raise ValueError("The uploaded bundle version does not match the workflow version.")

        label = {"preview": "Beta", "stable": "Stable"}[channel]
        request("PUT", path + TRACK, {
            "track": "internal",
            "releases": [{"name": f"{label} {display}", "versionCodes": [str(code)], "status": "completed"}],
        })
        request("POST", path + ":commit")
    except Exception:
        discard_edit(request, path)
        raise
    else:
        print(f"Committed {label} {display} (version {code}) to Play Internal testing.")


def discard_edit(request, path):
    try:
        request("DELETE", path)
    except Exception:
        print("The unused Play edit could not be discarded. Edits expire automatically.")


def main():
    parser = argparse.ArgumentParser(description="Publish the signed DroverHand bundle to Play Internal testing.")
    parser.add_argument("bundle", type=Path)
    parser.add_argument("code", type=int)
    parser.add_argument("display")
    parser.add_argument("channel", choices=("preview", "stable"))
    args = parser.parse_args()
    token = os.environ["PLAY_ACCESS_TOKEN"]

    def request(method, path, body=None, content_type="application/json"):
        return play_request(token, method, path, body, content_type)

    try:
        publish(request, args.bundle, args.code, args.display, args.channel)
    except PlayRequestError as error:
        raise SystemExit(str(error)) from None


if __name__ == "__main__":
    main()
