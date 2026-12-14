"""Flag listed models that need a newer device sign-in catalog client."""

import json
from pathlib import Path
import re
from urllib.request import urlopen


OPTIONS = Path(__file__).resolve().parents[1] / "src/Drover.Adapters.OpenAICompatible/OpenAIPlanCodeOptions.cs"


def version(value):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", value):
        raise ValueError("Expected a three-part release version")
    return tuple(map(int, value.split(".")))


def check(client, models):
    current = version(client)
    listed = [model for model in models if model["visibility"] == "list"]
    if not listed:
        raise SystemExit("No listed models in the release catalog")
    required = max(version(model["minimal_client_version"]) for model in listed)
    if required > current:
        minimum = ".".join(map(str, required))
        raise SystemExit(f"Listed models need {minimum} or later. Review OpenAIPlanCodeOptions.MinimumClientVersion ({client}).")


def read(url):
    with urlopen(url, timeout=30) as response:
        return json.load(response)


if __name__ == "__main__":
    client, = re.findall(r'private const string MinimumClientVersion = "([^"]+)";', OPTIONS.read_text())
    tag = read("https://api.github.com/repos/openai/codex/releases/latest")["tag_name"]
    if not re.fullmatch(r"rust-v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise SystemExit("Unexpected release tag")
    catalog = read(f"https://raw.githubusercontent.com/openai/codex/{tag}/codex-rs/models-manager/models.json")
    check(client, catalog["models"])
    print(f"Catalog client {client} covers listed models in {tag}.")
