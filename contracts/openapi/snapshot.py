"""Normalize a local development export and compare it with the reviewed HTTP contract."""
import argparse
import json
from pathlib import Path

SNAPSHOT = Path(__file__).with_name("v1.json")


def canonical(document):
    if not document["openapi"].startswith("3.") or not document["info"]["version"].startswith("1."):
        raise ValueError("Expected OpenAPI 3 and API contract major 1")
    for route in ["/api/sign-in", "/api/setup", "/api/spaces/{spaceId}"]:
        if route not in document["paths"]:
            raise ValueError(f"Missing required route {route}")
    # The origin belongs to the user's deployment. Preserve order in all arrays.
    normalized = dict(document)
    normalized.pop("servers", None)
    return json.dumps(normalized, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--write", action="store_true", help="Replace v1.json for review")
    args = parser.parse_args()
    result = canonical(json.loads(args.export.read_text(encoding="utf-8")))
    if args.write:
        SNAPSHOT.write_bytes(result.encode())
    elif SNAPSHOT.read_bytes() != result.encode():
        raise SystemExit("OpenAPI drift. Review the server change and regenerate v1.json if intended.")


if __name__ == "__main__":
    main()
