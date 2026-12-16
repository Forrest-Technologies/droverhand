from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from textwrap import dedent


workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
preview = Path(".github/workflows/android-preview.yml").read_text(encoding="utf-8")
docs = Path("docs/desktop-installers.md").read_text(encoding="utf-8")
tag_gate = "if: github.event_name == 'push' && github.ref_type == 'tag'"

def jobs(text):
    lines = text.splitlines()
    start = next(index for index, line in enumerate(lines) if line == "jobs:")
    found = {}
    current = None
    body = []
    for line in lines[start + 1 :]:
        if line.startswith("  ") and not line.startswith("   ") and line.endswith(":"):
            if current is not None:
                found[current] = "\n".join(body)
            current = line.strip()[:-1]
            body = [line]
        elif current is not None:
            body.append(line)
    if current is not None:
        found[current] = "\n".join(body)
    return found


parsed = jobs(workflow)

for name in ("linux-finalize", "windows-finalize", "macos-finalize", "ios-testflight", "ios-ipa-attest", "ios-upload", "update-feed", "publish"):
    if tag_gate not in parsed[name]:
        raise SystemExit(f"{name} must require a pushed tag.")

dispatch_rejection = '"$GITHUB_EVENT_NAME" == workflow_dispatch && "$GITHUB_REF_TYPE" == tag'
if dispatch_rejection not in workflow:
    raise SystemExit("Manual runs must reject tag refs.")

publish = parsed["publish"]
if "gh release create" not in publish or tag_gate not in publish:
    raise SystemExit("The public release command must remain behind the pushed-tag gate.")

if "GH_REPO: ${{ github.repository }}" not in publish:
    raise SystemExit("The release job must provide repository context without a checkout.")

apple_jobs = ("ios-testflight", "ios-upload", "macos-finalize")
apple_environment = "environment: ${{ needs.metadata.outputs.scope == 'ios' && 'apple-preview' || 'release' }}"


def reject_wide_secrets(parsed_jobs):
    secret_names = re.compile(r"secrets\.([A-Za-z0-9_]+)")
    for name, body in parsed_jobs.items():
        environment = apple_environment if name in apple_jobs else "environment: release"
        if name in apple_jobs and ("needs: [metadata," not in body or environment not in body):
            raise SystemExit(f"{name} must select its signing environment from validated metadata.")
        if name not in apple_jobs and "apple-preview" in body:
            raise SystemExit(f"{name} must not use the Apple preview environment.")
        for secret in secret_names.findall(body):
            if secret == "GITHUB_TOKEN":
                continue
            if environment not in body or tag_gate not in body:
                raise SystemExit(
                    f"{name} references secrets.{secret} outside a tag-gated release environment job."
                )


reject_wide_secrets(parsed)

for job in apple_jobs:
    for wrong in ("environment: release", "environment: apple-preview"):
        try:
            reject_wide_secrets({job: parsed[job].replace(apple_environment, wrong)})
        except SystemExit:
            continue
        raise SystemExit(f"{job} must reject a fixed signing environment.")

leaked = False
try:
    reject_wide_secrets(
        jobs(
            "jobs:\n"
            "  leak:\n"
            "    runs-on: ubuntu-24.04\n"
            "    steps:\n"
            "      - run: echo ${{ secrets.LEAKED }}\n"
        )
    )
except SystemExit:
    leaked = True
if not leaked:
    raise SystemExit("A secret outside the release environment must fail this check.")

for name in ("source", "linux-build", "windows-build", "macos-build", "connector-build", "ios-simulator", "ios-testflight"):
    body = parsed[name]
    if "id-token:" in body or "attestations:" in body or "actions/attest-" in body:
        raise SystemExit(f"{name} must not mint attestations.")

for name in ("source-attest", "linux-attest", "windows-attest", "macos-attest", "connector-attest", "ios-ipa-attest"):
    body = parsed[name]
    if "dotnet " in body or "scripts/package" in body:
        raise SystemExit(f"{name} must only download and attest.")
    if "id-token: write" not in body or "attestations: write" not in body:
        raise SystemExit(f"{name} must hold attestation permissions.")
    if "secrets." in body or "environment:" in body:
        raise SystemExit(f"{name} must not read secrets or enter an environment.")

for name, label in (
    ("linux-finalize", "Linux"),
    ("windows-finalize", "Windows"),
    ("macos-finalize", "macOS"),
):
    body = parsed[name]
    if f"{label} signing secrets are incomplete." not in body:
        raise SystemExit(f"{name} must fail when its signing secret set is partial.")
    if "Publishing the unsigned package." not in body:
        raise SystemExit(f"{name} must still publish an unsigned package when every secret is absent.")

linux = parsed["linux-finalize"]
if "GNUPGHOME" not in linux or "--passphrase-fd" not in linux or "trap cleanup EXIT" not in linux:
    raise SystemExit("Linux signing must use a throwaway GNUPGHOME, a passphrase file descriptor, and an EXIT trap.")

windows = parsed["windows-finalize"]
if "finally" not in windows or "Remove-Item $certificate -Force" not in windows:
    raise SystemExit("Windows signing must delete the certificate in a finally block.")
if re.search(r"(?m)(^|[\s])/p([\s]|$)", windows):
    raise SystemExit("signtool must not take the certificate password on the command line.")

macos = parsed["macos-finalize"]
if "trap cleanup EXIT" not in macos or "drover-signing.p12" not in macos or "AuthKey.p8" not in macos:
    raise SystemExit("macOS signing must delete the certificate, the notary key, and the keychain on exit.")

if not (
    macos.index("xcrun stapler validate")
    < macos.index("spctl --assess --type open --context context:primary-signature")
    < macos.index('codesign --verify --deep --strict "$mount/DroverHand.app"')
    < macos.index("uses: actions/attest-build-provenance")
    < macos.index("uses: actions/upload-artifact")
):
    raise SystemExit("Gatekeeper must check the stapled DMG before it is uploaded.")

for name, expected in (
    ("macos-build", 'scripts/check-macos-app.sh "$mount/DroverHand.app"'),
    ("linux-build", "scripts/package-desktop-appimage.sh"),
    ("linux-attest", "package/*.AppImage"),
    ("linux-finalize", "release/*.AppImage"),
    ("ios-simulator", "-p:RuntimeIdentifier=iossimulator-arm64"),
    ("ios-testflight", "scripts/check-ios-ipa.sh"),
    ("ios-upload", "needs: [metadata, ios-testflight, ios-ipa-attest]"),
    ("android-dry-run", "if: github.event_name == 'workflow_dispatch'"),
):
    if expected not in parsed[name]:
        raise SystemExit(f"{name} is missing its build or verification step: {expected}")

connector = parsed["connector-build"]
for needle in ("rid: linux-x64", "rid: win-x64", "rid: osx-arm64", "--self-contained true", "-p:PublishSingleFile=true"):
    if needle not in connector:
        raise SystemExit(f"connector-build must publish all three drover-connector programs: {needle}")
if "needs: connector-build" not in parsed["connector-attest"] or "connector-attest" not in parsed["publish"]:
    raise SystemExit("Every drover-connector program must be attested before the release publishes it.")

if any("environment:" in parsed[name] for name in ("ios-simulator", "android-dry-run")):
    raise SystemExit("Dry-run mobile builds must stay outside protected environments.")
if "ios-testflight" in publish or "ios-upload" in publish:
    raise SystemExit("The desktop release must work independently of Apple credentials.")

ipa_check = Path("scripts/check-ios-ipa.sh").read_text(encoding="utf-8")
if "codesign -d --entitlements - --xml" not in ipa_check:
    raise SystemExit("Request XML entitlements so plistlib can read the signed IPA.")

ios_packaging = Path("scripts/package-ios-testflight.sh").read_text(encoding="utf-8")
if "trap cleanup EXIT" not in ios_packaging or "security delete-keychain" not in ios_packaging:
    raise SystemExit("iOS signing must clean up the temporary keychain, even after failure.")


for needle in (
    "--source-ref refs/tags/v1.2.3",
    "--signer-workflow Forrest-Technologies/droverhand/.github/workflows/release.yml",
    "The attestation is the trust anchor.",
    '"custom_branch_policies": true',
    '"name": "v*"',
    '"type": "tag"',
):
    if needle not in docs:
        raise SystemExit(f"Desktop installer docs must keep this release check: {needle}")

feed = parsed["update-feed"]
if "environment: release" not in feed or "secrets.UPDATE_SIGNING_PRIVATE_KEY" not in feed:
    raise SystemExit("The private update key must remain inside the protected release environment.")
if workflow.count("secrets.UPDATE_SIGNING_PRIVATE_KEY") != 2:
    raise SystemExit("Only the protected update feed steps may receive the private update key.")
if "secrets.UPDATE_SIGNING_PRIVATE_KEY" in workflow[: workflow.index("  update-feed:\n")]:
    raise SystemExit("Pull request and unsigned package jobs must not receive the private update key.")
if "SecurityMode.Strict" in workflow:
    raise SystemExit("Runtime signature policy belongs in compiled code, not workflow text.")
for platform in ("linux", "windows", "macos"):
    if f'--output-file-name "$prefix-{platform}"' not in feed:
        raise SystemExit(f"The signed update feed must include {platform}.")
if workflow.count("DroverReleaseVersion") != 3:
    raise SystemExit("Every packaged desktop build must carry the release channel version.")


desktop_jobs = ("desktop-linux", "desktop-windows", "desktop-macos")
push_guard = (
    "github.event_name == 'push' && github.ref_protected && "
    "(github.ref == 'refs/heads/develop' || github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/v'))"
)


def check_preview_desktop(text):
    found = jobs(text)
    for name in (*desktop_jobs, "publish-desktop", "publish"):
        if name not in found:
            raise SystemExit(f"android-preview.yml must define the {name} job.")
    for name in (*desktop_jobs, "chromium"):
        body = found[name]
        if "secrets." in body or "environment:" in body:
            raise SystemExit(f"{name} must not read secrets or enter an environment.")
        if "contents: write" in body:
            raise SystemExit(f"{name} must not hold write permission.")
        if "gh release" in body:
            raise SystemExit(f"{name} must not publish.")
    writers = [name for name, body in found.items() if "contents: write" in body]
    if writers != ["publish", "publish-desktop"]:
        raise SystemExit(f"Only publish and publish-desktop may hold contents: write, found {writers}.")
    if push_guard not in found["publish-desktop"]:
        raise SystemExit("publish-desktop must require a push to a protected branch or version tag.")
    needs = re.search(r"(?m)^    needs: (.*)$", found["publish"])
    publish_needs = needs.group(1) if needs else ""
    for name in (*desktop_jobs, "publish-desktop"):
        if re.search(rf"(?<![\w-]){name}(?![\w-])", publish_needs):
            raise SystemExit(f"The Android publish job must not depend on {name}.")
    desktop_needs = re.search(r"(?m)^    needs: (.*)$", found["publish-desktop"])
    desktop_list = desktop_needs.group(1) if desktop_needs else ""
    for name in ("publish", "chromium", *desktop_jobs):
        if not re.search(rf"(?<![\w-]){name}(?![\w-])", desktop_list):
            raise SystemExit(f"publish-desktop must wait for {name}.")
    for name in desktop_jobs:
        job_needs = re.search(r"(?m)^    needs: (.*)$", found[name])
        if job_needs is None or re.search(r"(?<![\w-])(sign|publish)(?![\w-])", job_needs.group(1)):
            raise SystemExit(f"{name} must need only the build job.")
        if "if: github.ref_type != 'tag'" not in found[name]:
            raise SystemExit(f"{name} must skip version tags, whose version names a stable release.")
    for line in text.splitlines():
        match = re.match(r"\s*(?:- )?uses: (\S+)", line)
        if match is None or match.group(1).startswith("./"):
            continue
        if not re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", match.group(1)):
            raise SystemExit(f"Pin every action by a full commit SHA: {match.group(1)}")


def check_android_signing(text):
    found = jobs(text)
    sign = found["sign"]
    publish = found["publish"]
    if push_guard not in sign or push_guard not in publish or "environment: android-preview" not in sign:
        raise SystemExit("Signing and publishing APKs must stay behind the protected push gate.")
    if "needs: [build, sign]" not in publish or "name: signed-android-apk" not in publish:
        raise SystemExit("Android releases must use the output of the protected signing job.")
    for name, body in found.items():
        if name not in ("sign", "play-internal") and "secrets." in body:
            raise SystemExit(f"Only the Android signing job may use secrets, found {name}.")
    if (sign.count("secrets.ANDROID_KEYSTORE_BASE64") != 1
            or sign.count("secrets.ANDROID_KEYSTORE_PASSWORD") != 1):
        raise SystemExit("Both APKs must use the existing Android signing key.")

    for suffix, package, asset in (
        ("", "client", "apk"),
        ("-companion", "companion", "companion"),
    ):
        download = f"name: unsigned-android{suffix}-apk"
        signing = f'sign_apk unsigned/com.forresttechnologies.drover.{package}.apk "drover{suffix}-$RELEASE_TAG.apk"'
        declaration = f'{asset}="drover{suffix}-$RELEASE_TAG.apk"'
        upload = f'"release/${asset}" "release/${asset}.sha256"'
        if download not in sign or signing not in sign or declaration not in publish or upload not in publish:
            raise SystemExit(f"The release must sign and attach the {package} APK and its checksum.")


def check_play_release(text):
    body = jobs(text)["play-internal"]
    guard = next(line for line in body.splitlines() if line.strip().startswith("if:"))
    if ("github.event_name == 'push' && github.ref_protected" not in guard
            or "(github.ref == 'refs/heads/develop' || github.ref == 'refs/heads/main')" not in guard
            or "vars.ANDROID_PLAY_INTERNAL_ENABLED == 'true'" not in guard
            or "github.repository_id == '1453320200'" not in guard
            or "environment: android-play-internal" not in body
            or "group: android-play-internal" not in body
            or "cancel-in-progress: false" not in body
            or "needs: [build, play-build]" not in body
            or "name: unsigned-android-aab" not in body
            or "scripts/android-play-release.py" not in body):
        raise SystemExit("Play uploads must stay on enabled protected branches in the Play environment.")
    if set(re.findall(r"secrets\.([A-Za-z0-9_]+)", body)) != {
        "ANDROID_PLAY_UPLOAD_KEYSTORE_BASE64", "ANDROID_PLAY_UPLOAD_KEYSTORE_PASSWORD",
    }:
        raise SystemExit("The Play job may use only its separate upload signing secrets.")


check_android_signing(preview)
check_play_release(preview)
for label, broken in (
    ("unguarded signing", preview.replace(push_guard, "always()", 1)),
    ("a missing companion artifact", preview.replace("name: unsigned-android-companion-apk", "", 1)),
    ("an unsigned companion", preview.replace("sign_apk unsigned/com.forresttechnologies.drover.companion.apk", "skip", 1)),
    ("a missing companion checksum attachment", preview.replace('"release/$companion.sha256"', "", 1)),
):
    try:
        check_android_signing(broken)
    except SystemExit:
        continue
    raise SystemExit(f"The Android signing check must reject {label}.")


check_preview_desktop(preview)

# Each rule must fail when broken.
for label, broken in (
    ("a secret in a desktop build", preview.replace("UPDATE_PUBLIC_KEY: ${{ vars.UPDATE_SIGNING_PUBLIC_KEY }}", "UPDATE_PUBLIC_KEY: ${{ secrets.LEAK }}", 1)),
    ("an environment on a desktop build", preview.replace("  desktop-macos:\n", "  desktop-macos:\n    environment: release\n", 1)),
    ("write permission on a desktop build", preview.replace("  desktop-linux:\n", "  desktop-linux:\n    permissions:\n      contents: write\n", 1)),
    ("a missing publish-desktop guard", preview.replace(push_guard, "always()")),
    ("an APK publish that needs a desktop job", preview.replace("needs: [build, sign]", "needs: [build, sign, desktop-linux]", 1)),
    ("a publish-desktop that skips waiting for a desktop job", preview.replace("needs: [build, publish, desktop-linux, desktop-windows, desktop-macos, chromium]", "needs: [build, publish, desktop-linux, desktop-macos, chromium]", 1)),
    ("a desktop build that waits for the APK publish", preview.replace("  desktop-macos:\n    name: Build unsigned macOS arm64 DMG\n    needs: build", "  desktop-macos:\n    name: Build unsigned macOS arm64 DMG\n    needs: [build, publish]", 1)),
    ("a desktop build that runs on version tags", preview.replace("    if: github.ref_type != 'tag'\n", "", 1)),
    ("an unpinned action", preview.replace("actions/setup-dotnet@0f4a354dd5547a28c70b7853dbd95d5b67886e73", "actions/setup-dotnet@v6", 1)),
):
    try:
        check_preview_desktop(broken)
    except SystemExit:
        continue
    raise SystemExit(f"The preview workflow check must reject {label}.")


def glob_to_regex(pattern):
    parts = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        if char == "*":
            # GitHub's '*' matches within a path segment, never across a '/'.
            parts.append("[^/]*")
        elif char == "?":
            parts.append("[^/]")
        elif char == "[":
            end = pattern.index("]", index + 1)
            body = pattern[index + 1 : end]
            if body.startswith("!"):
                body = "^" + body[1:]
            parts.append("[" + body + "]")
            index = end
        else:
            parts.append(re.escape(char))
        index += 1
    return re.compile("".join(parts))


def tags_match(tag, patterns):
    matched = False
    for pattern in patterns:
        negated = pattern.startswith("!")
        candidate = pattern[1:] if negated else pattern
        if glob_to_regex(candidate).fullmatch(tag):
            matched = not negated
    return matched


push = re.search(r"(?ms)^  push:\n(.*?)(?=^\S|\Z)", workflow)
if push is None:
    raise SystemExit("release.yml must define a push trigger.")
tags_line = re.search(r"^    tags:\s*\[(.*)\]\s*$", push.group(1), re.M)
if tags_line is None:
    raise SystemExit("release.yml must define a push tag filter.")
tag_patterns = [item.strip().strip("'\"") for item in tags_line.group(1).split(",")]

# Prove the matcher follows GitHub's filter rules: '*' stays in its segment, '?' is one character,
# '!' excludes, and the last matching pattern wins.
if tags_match("release/v1.2.3", ["*v1.2.3"]):
    raise SystemExit("A star must not cross a slash.")
if not tags_match("v1.2.3", ["v?.?.?"]) or tags_match("v1.2.34", ["v?.?.?"]):
    raise SystemExit("A question mark must match exactly one character.")
if tags_match("v1.2.3", ["v*", "!v1.2.3"]):
    raise SystemExit("A negated pattern must exclude a match.")
if not tags_match("v1.2.3", ["!v1.2.3", "v*"]):
    raise SystemExit("The last matching pattern must win.")

release_tags = (
    ("v0.1.0-android-preview.16", False),
    ("v1.2.3", True),
    ("v1.2.3-preview.1", True),
    ("v1.2.3-ios-preview.1", True),
)
for tag, expected in release_tags:
    actual = tags_match(tag, tag_patterns)
    print(f"{tag}: {'match' if actual else 'no match'}")
    if actual is not expected:
        raise SystemExit(
            f"Tag filter {tag_patterns} gives {actual} for {tag}, expected {expected}."
        )


# Execute the actual workflow shell against two branches with different tips.
def run_step(job, step, directory, **env):
    body = parsed[job].split(f"id: {step}\n", 1)[1].split("        run: |\n", 1)[1]
    script = dedent(body.split("\n      - ", 1)[0])
    output = Path(directory) / "output"
    output.write_text("", encoding="utf-8")
    result = subprocess.run(
        ["bash", "-e", "-c", script], cwd=directory, capture_output=True, text=True,
        env={"GITHUB_OUTPUT": str(output), **env},
    )
    return result.returncode, dict(line.split("=", 1) for line in output.read_text().splitlines())


with TemporaryDirectory() as directory:
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=directory, text=True).strip()

    git("init", "-q")
    for branch in ("main", "develop", "unmerged"):
        git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "commit", "--allow-empty", "-qm", branch)
        git("update-ref", f"refs/remotes/origin/{branch}", "HEAD")

    ios_tag = "v1.2.3-ios-preview.4"
    for tag, commit, protected, expected in (
        (ios_tag, "origin/develop", "true", "ios"),
        (ios_tag, "origin/develop", "false", None),
        ("v1.2.3-ios-preview.x", "origin/develop", "true", None),
        ("v1.2.3", "origin/develop", "true", None),
        ("v1.2.3-preview.4", "origin/develop", "true", None),
        ("v1.2.3", "origin/main", "true", "full"),
        ("v1.2.3-preview.4", "origin/main", "true", "full"),
        (ios_tag, "origin/main", "true", "ios"),
        (ios_tag, "HEAD", "true", None),
    ):
        status, outputs = run_step(
            "metadata", "version", directory, GITHUB_REF_NAME=tag, GITHUB_REF_TYPE="tag",
            GITHUB_EVENT_NAME="push",
            GITHUB_REF_PROTECTED=protected, GITHUB_SHA=git("rev-parse", commit),
        )
        if expected is None:
            if status == 0:
                raise SystemExit(f"Unexpectedly accepted {tag} at {commit} ({protected}).")
        elif status or outputs != {
            "macos_version": tag[1:].replace("-ios-preview.", "-preview."),
            "scope": expected, "version": tag[1:], "channel": "preview" if "-" in tag else "stable"
        }:
            raise SystemExit(f"Wrong release metadata for {tag}: {outputs}")

    status, outputs = run_step(
        "metadata", "version", directory, GITHUB_EVENT_NAME="workflow_dispatch",
        GITHUB_REF_TYPE="branch", REQUESTED_VERSION="1.2.3",
    )
    if status or outputs.get("scope") != "full":
        raise SystemExit("Manual branch runs must still build the unsigned packages.")

    status, _ = run_step(
        "metadata", "version", directory, GITHUB_EVENT_NAME="workflow_dispatch",
        GITHUB_REF_TYPE="tag", GITHUB_REF_NAME=ios_tag, GITHUB_REF_PROTECTED="true",
        GITHUB_SHA=git("rev-parse", "origin/develop"),
    )
    if status == 0:
        raise SystemExit("Manual dispatch on an iOS tag must fail.")

    names = sorted(set(re.findall(r"secrets\.(IOS_\w+)", parsed["ios-testflight"])))
    for scope, count, expected in (("ios", 0, 1), ("full", 0, 0), ("ios", 5, 1), ("ios", 6, 0)):
        status, outputs = run_step(
            "ios-testflight", "signing", directory, SCOPE=scope,
            **{name: "present" for name in names[:count]},
        )
        if status != expected or (outputs.get("enabled") == "true") != (count == 6):
            raise SystemExit(f"Wrong signing decision for {scope} with {count} secrets.")

    # Exercise the fallback without touching a keychain or contacting Apple.
    package = Path(directory) / "scripts/package-desktop-macos.sh"
    package.parent.mkdir()
    package.write_text('#!/bin/sh\necho "package=unsigned" >> "$GITHUB_OUTPUT"\n')
    package.chmod(0o755)
    names = ("CERTIFICATE_BASE64", "CERTIFICATE_PASSWORD", "NOTARY_KEY_BASE64", "NOTARY_KEY_ID", "NOTARY_ISSUER_ID")
    for scope in ("ios", "full"):
        for count in range(len(names)):
            status, outputs = run_step(
                "macos-finalize", "signing", directory, SCOPE=scope, VERSION="1.2.3-preview.4",
                **{name: "present" for name in names[:count]},
            )
            unsigned = scope == "full" and count == 0
            if status != (0 if unsigned else 1) or outputs != ({"package": "unsigned"} if unsigned else {}):
                raise SystemExit(f"Wrong macOS signing decision for {scope} with {count} secrets.")

for name in ("macos-build", "macos-finalize"):
    if "scope == 'full'" in parsed[name] or "needs.metadata.outputs.macos_version" not in parsed[name]:
        raise SystemExit(f"{name} must also package the normalized Apple preview version.")

mac_preview = parsed["macos-preview"]
for required in (
    tag_gate + " && needs.metadata.outputs.scope == 'ios'",
    "needs: [metadata, macos-finalize]", "name: desktop-macos",
    'gh release create "$GITHUB_REF_NAME" "$dmg" "$dmg.sha256" --verify-tag --prerelease',
    'dmg="drover-macos-arm64-$VERSION-signed-notarized.dmg"',
):
    if required not in mac_preview:
        raise SystemExit(f"Missing Mac prerelease guard or asset: {required}")
if any(item in mac_preview for item in ("actions/checkout", "secrets.", "environment:")):
    raise SystemExit("Mac publication must be isolated from signing and repository code.")

for name in (
    "source",
    "linux-build",
    "windows-build",
    "connector-build",
    "linux-finalize",
    "windows-finalize",
    "update-feed",
    "publish",
):
    if "needs.metadata.outputs.scope == 'full'" not in parsed[name]:
        raise SystemExit(f"{name} must be excluded from iOS previews.")
