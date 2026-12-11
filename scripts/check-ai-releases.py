"""Check reviewed NuGet pins offline or report newer listed builds, including prereleases."""

import argparse
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "Microsoft.Agents.AI": "https://github.com/microsoft/agent-framework/releases/tag/dotnet-",
    "Microsoft.Extensions.AI": "https://github.com/dotnet/extensions/releases/tag/v",
}


def family(name):
    return next((prefix for prefix in SOURCES if name == prefix or name.startswith(prefix + ".")), None)


def pins():
    packages = ET.parse(ROOT / "Directory.Packages.props").iter("PackageVersion")
    versions = {p.attrib["Include"]: p.attrib["Version"] for p in packages if family(p.attrib["Include"])}
    if not SOURCES.keys() <= versions.keys():
        raise SystemExit("Both Microsoft AI runtimes must be pinned in Directory.Packages.props")
    return versions


def restored():
    for folder in ("src", "tests", "tools"):
        for path in (ROOT / folder).glob("*/obj/project.assets.json"):
            for key in json.loads(path.read_bytes())["libraries"]:
                name, version = key.split("/", 1)
                if family(name):
                    yield name, version, path.relative_to(ROOT)


def check_graph(versions, graph, reviews):
    seen = set()
    for name, version, path in graph:
        if versions.get(name) != version:
            raise SystemExit(f"{path} resolved {name} {version}, central pin is {versions.get(name)}")
        seen.add(name)
    for name, version in versions.items():
        if name not in seen:
            raise SystemExit(f"No restored project uses {name}. Restore Drover.slnx first.")
        heading = f"### [{family(name)} {version}](https://"
        if not any(line.startswith(heading) for line in reviews.splitlines()):
            raise SystemExit(f"Record the upstream changes and decisions for {name} {version} in 14-agent-framework.md")
        print(f"Verified {name} {version}")


def published(name):
    query = urlencode({"q": f"packageid:{name}", "prerelease": "true", "semVerLevel": "2.0.0"})
    with urlopen(f"https://azuresearch-usnc.nuget.org/query?{query}", timeout=30) as response:
        data = json.load(response)["data"]
    package, = [item for item in data if item["id"].casefold() == name.casefold()]
    return package["version"], [entry["version"] for entry in package["versions"]]


def report(versions, lookup):
    changed = False
    for name, pinned in versions.items():
        latest, releases = lookup(name)
        print(f"{name} pinned {pinned}, latest listed {latest}")
        if latest.casefold() == pinned.casefold():
            continue
        changed = True
        # NuGet's search service returns the version history in ascending order.
        history = [version.casefold() for version in releases]
        if pinned.casefold() not in history or history[-1] != latest.casefold():
            print(f"Verify the full release history at https://www.nuget.org/packages/{name}")
            continue
        for version in releases[history.index(pinned.casefold()) + 1:]:
            print(f"  https://www.nuget.org/packages/{name}/{version}")
            print(f"  {SOURCES[family(name)]}{version}")
    if changed:
        raise SystemExit("Review each intervening release against the adoption rules in 14-agent-framework.md.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latest", action="store_true", help="query NuGet instead of the restored solution")
    if parser.parse_args().latest:
        report(pins(), published)
    else:
        check_graph(pins(), restored(), (ROOT / "docs/architecture/14-agent-framework.md").read_text())
