"""Check the project ledger and index tracked declarations in a clean source checkout."""

import argparse
import csv
import io
import re
import subprocess
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
ROUTE = re.compile(
    r"\b(\w+)\.Map(Get|Post|Put|Delete|Patch|Methods|HealthChecks)\(\s*([^,\n)]+)"
)
WORKER = re.compile(r"\.AddHostedService(?:<(\w+)>|\(provider => new (\w+))")
EVENT = re.compile(r'public const string \w+ = "([^"]+)"')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="refresh surface.csv")
    args = parser.parse_args()
    files = (
        subprocess.check_output(
            ["git", "ls-files", "-z", "--", "*.csproj", "src/**/*.cs"], cwd=ROOT
        )
        .decode()
        .split("\0")
    )
    with (HERE / "projects.csv").open(encoding="utf-8", newline="") as stream:
        projects = list(csv.reader(stream))[1:]
    if any(len(row) != 4 or not all(row) for row in projects) or [
        row[0] for row in projects
    ] != sorted(name for name in files if name.endswith(".csproj")):
        raise SystemExit(
            "Review missing, duplicate, incomplete or unsorted project rows"
        )

    excluded = tuple(
        f"{Path(row[0]).parent}/" for row in projects if row[1] == "excluded-client"
    )
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["category", "source", "line", "receiver", "declaration"])
    totals: Counter[str] = Counter()
    for name in sorted(files):
        if not name.endswith(".cs") or name.startswith(excluded):
            continue
        source = (ROOT / name).read_text(encoding="utf-8-sig")
        for pattern in (ROUTE, WORKER, EVENT):
            if pattern is EVENT and not name.endswith(
                ("/RunEventTypes.cs", "/UserSignal.cs")
            ):
                continue
            for match in pattern.finditer(source):
                receiver = ""
                if pattern is ROUTE:
                    receiver, category, value = match.groups()
                elif pattern is WORKER:
                    category, value = "HostedService", match[1] or match[2]
                else:
                    category = (
                        "Signal" if name.endswith("/UserSignal.cs") else "RunEvent"
                    )
                    value = match[1]
                totals[category] += 1
                line = source.count("\n", 0, match.start()) + 1
                writer.writerow(
                    [
                        category,
                        name,
                        line,
                        receiver,
                        value.strip('"') if value.startswith('"') else value,
                    ]
                )

    target = HERE / "surface.csv"
    if args.write:
        target.write_text(buffer.getvalue(), encoding="utf-8")
    if target.read_text(encoding="utf-8") != buffer.getvalue():
        raise SystemExit("Surface changed. Review source and refresh with --write")
    print(f"{len(projects)} projects", dict(sorted(totals.items())))


if __name__ == "__main__":
    main()
