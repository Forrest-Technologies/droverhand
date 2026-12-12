"""Select client jobs for a PR merge tree. Unrecognized inputs require every client."""

import json
import subprocess
import sys

ALL = {"android", "browser", "desktop", "ios"}
PLATFORMS = {
    "src/Drover.Native/Platforms/Android/": "android",
    "src/Drover.Native/Platforms/Desktop/": "desktop",
    "src/Drover.Native/Platforms/WebAssembly/": "browser",
    "src/Drover.Native/Platforms/iOS/": "ios",
    "src/Shared/Android/": "android",
    "src/Drover.Connector/": "desktop",
    "tests/Drover.Native.Android.Tests/": "android",
    "tests/Drover.Native.Desktop.Tests/": "desktop",
    "tests/Drover.Native.Desktop.FakeDriver/": "desktop",
}
# These affect the server used by the harness, including the iOS sign-in after restart.
SESSION_INPUTS = (
    "src/Drover.Server/Accounts/", "src/Drover.Server/Security/", "src/Drover.Server/Clients/",
    "src/Drover.Server/Program.cs", "src/Drover.Engine/Accounts/", "src/Drover.Engine/Permissions/",
    "src/Drover.Data/Repositories/AccountRepository.cs", "src/Drover.Data/Repositories/SessionRepository.cs",
    "src/Drover.Adapters.DataProtection/",
)
SERVER = (
    "src/Drover.Server/", "src/Drover.Engine/", "src/Drover.Agents/", "src/Drover.Adapters.",
    "src/Drover.Data/", "src/Drover.Domain/",
)
CORE_ONLY = (
    "src/Drover.Connector.Cli/",
    "tests/Drover.Server.Tests/", "tests/Drover.Data.Tests/", "tests/Drover.Domain.Tests/",
    "tests/Drover.Engine.Tests/", "tests/Drover.Adapters.Tests/", "tests/Drover.Client.Tests/",
    "tests/Drover.Connector.Tests/", "tests/Drover.Analyzers.Tests/", "tests/Drover.Presentation.Tests/",
)


def affected(path):
    if path.startswith("docs/") or path.endswith(".md"):
        return set()
    if path.startswith(SESSION_INPUTS) or path.startswith("tests/Drover.Server.Tests/Support/"):
        return ALL
    if path.endswith(".cs"):
        if path.startswith(CORE_ONLY):
            return set()
        if path.startswith(SERVER):
            # The same scripted server interaction runs on Linux without an emulator.
            return {"linux"}
    if path.endswith((".cs", ".java", ".js", ".css", ".plist", ".html", ".xml")):
        for prefix, platform in PLATFORMS.items():
            if path.startswith(prefix):
                return {platform}
    return ALL


def select(delta):
    targets = set()
    # --raw -z with rename detection off gives a metadata record and a literal path per change.
    # Both the old and new location matter. A link or submodule can redirect other inputs.
    records = iter(delta.split(b"\0"))
    for record in records:
        if not record:
            break
        before, after = record[1:].split()[:2]
        if any(mode not in (b"000000", b"100644", b"100755") for mode in (before, after)):
            return ALL
        targets.update(affected(next(records).decode("utf-8", "surrogateescape")))
    if "desktop" in targets:
        targets.discard("linux")
    return targets


if __name__ == "__main__":
    delta = subprocess.check_output(["git", "diff", "--raw", "-z", "--no-renames", "--ignore-submodules=none", "HEAD^1", "HEAD", "--"])
    targets = select(delta)
    # An iOS-only fork cannot use the Xcode runner. Keep the portable verification jobs.
    if sys.argv[1] == "true" and targets == {"ios"}:
        targets = ALL
    print(json.dumps(sorted(targets)))
