"""Shared helpers for Android notices, SBOM generation, and artifact checks."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import zipfile
from pathlib import Path


ANDROID_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ANDROID_ROOT.parents[1]
AUDIT = ANDROID_ROOT / "audit"
NOTICES = ANDROID_ROOT / "notices"
CLIENT_ROOT = ANDROID_ROOT.parent
sys.path.insert(0, str(CLIENT_ROOT / "audit"))
import npm_notices

NOTICE_ASSET = "THIRD-PARTY-NOTICES.txt"
RELEASE_APPLICATION_ID = "ai.droverhand.client"

LICENSE_MARKERS = ("license", "notice", "patent", "copying")


def fail(message: str) -> None:
    raise SystemExit(message)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def read_json(path: Path) -> dict:
    return json.loads(path.read_text())


def verify_public_suffix(path: Path) -> None:
    """Tie the cookie boundary investigation to both shipped OkHttp resources."""
    pins = read_json(ANDROID_ROOT / "experiments/publicsuffix/pins.json")["okhttp492"]
    prefix = "base/root/" if path.suffix == ".aab" else ""
    with zipfile.ZipFile(path) as archive:
        for name, digest in [("publicsuffixes.gz", pins["publicsuffixesGzSha256"]), ("NOTICE", pins["noticeSha256"])]:
            entry = f"{prefix}okhttp3/internal/publicsuffix/{name}"
            if archive.namelist().count(entry) != 1 or sha256_bytes(archive.read(entry)) != digest:
                fail(f"{path.name} changed the audited OkHttp {name}. Repeat the public suffix review.")


def verify_hermes_images(path: Path) -> None:
    """Keep the ZIP and Boost evidence tied to the exact release images."""
    pins = read_json(ANDROID_ROOT / "experiments/hermes/pins.json")["releaseNative"]
    prefix = "base/lib" if path.suffix == ".aab" else "lib"
    expected = {f"{prefix}/{abi}/libhermesvm.so": pin["strippedSha256"] for abi, pin in pins.items()}
    with zipfile.ZipFile(path) as archive:
        images = [name for name in archive.namelist() if name.split("/")[-1] == "libhermesvm.so"]
        if not expected or sorted(images) != sorted(expected):
            fail(f"{path.name} Hermes library set changed. Repeat the native audit.")
        for name in images:
            if sha256_bytes(archive.read(name)) != expected[name]:
                fail(f"{path.name} {name} differs from the audited Hermes image.")


def gradle_user_home() -> Path:
    override = os.environ.get("GRADLE_USER_HOME")
    if override:
        return Path(override)
    return Path.home() / ".gradle"


def load_expected_artifacts() -> list[dict[str, str]]:
    rows = []
    seen = set()
    for line in (AUDIT / "expected-release-artifacts.sha256").read_text().splitlines()[1:]:
        if not line.strip():
            continue
        digest, coord, name, size = line.split()
        key = (coord, name)
        if key in seen:
            continue
        seen.add(key)
        rows.append({"sha256": digest, "coordinate": coord, "file": name, "bytes": size})
    return rows


def load_pom_licenses() -> dict[str, str]:
    licenses = {}
    for line in (AUDIT / "release-pom-licenses.tsv").read_text().splitlines()[1:]:
        if not line.strip():
            continue
        coord, license_name = line.split("\t", 1)
        licenses[coord] = license_name
    return licenses


def load_runtime_components() -> list[str]:
    return [
        line.strip()
        for line in (AUDIT / "release-runtime-classpath.txt").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]


def find_cached_artifact(coordinate: str, filename: str, expected_sha: str) -> Path:
    group, artifact, version = coordinate.split(":")
    root = gradle_user_home() / "caches" / "modules-2" / "files-2.1" / group / artifact / version
    if not root.is_dir():
        fail(f"Gradle cache is missing {coordinate}. Resolve the Android release classpath first.")
    matches = [path for path in root.rglob(filename) if path.is_file()]
    if not matches:
        fail(f"Gradle cache is missing {coordinate} file {filename}.")
    for path in matches:
        if sha256_file(path) == expected_sha:
            return path
    fail(f"{coordinate} {filename} hash drifted from the audit inventory.")
    raise AssertionError("unreachable")


def resolve_release_artifacts() -> dict[str, Path]:
    resolved = {}
    for row in load_expected_artifacts():
        resolved[row["coordinate"]] = find_cached_artifact(row["coordinate"], row["file"], row["sha256"])
    return resolved


def verify_vendored_texts() -> dict[str, Path]:
    manifest = read_json(NOTICES / "manifest.json")
    if manifest.get("grantsApproval") is not False:
        fail("notices/manifest.json must not grant approval.")
    verified = {}
    for item in manifest["texts"]:
        path = NOTICES / item["file"]
        if not path.is_file():
            fail(f"Vendored notice text is missing: {item['file']}")
        digest = sha256_file(path)
        if digest != item["sha256"]:
            fail(f"Vendored notice text hash drifted: {item['file']}")
        verified[item["file"]] = path
    return verified


def license_like(name: str) -> bool:
    lowered = name.lower()
    return any(marker in lowered for marker in LICENSE_MARKERS)


def extract_artifact_notices(artifacts: dict[str, Path]) -> list[tuple[str, str, str]]:
    extracted = []
    for coordinate, path in sorted(artifacts.items()):
        with zipfile.ZipFile(path) as archive:
            for name in sorted(archive.namelist()):
                if name.endswith("/"):
                    continue
                if not license_like(name):
                    continue
                data = archive.read(name)
                try:
                    text = data.decode("utf-8")
                except UnicodeDecodeError:
                    fail(f"{coordinate} {name} is not UTF-8 notice text.")
                extracted.append((coordinate, name, text.replace("\r\n", "\n")))
    return extracted


def load_js_packages(packages_file: Path | None) -> list[dict[str, str]]:
    if packages_file is None:
        return []
    if not packages_file.is_file():
        fail(f"JavaScript package list was not found: {packages_file}")
    payload = read_json(packages_file)
    packages = payload["packages"] if isinstance(payload, dict) else payload
    loaded = []
    lock = read_json(CLIENT_ROOT / "package-lock.json")["packages"]
    for key in packages:
        meta = lock.get(key)
        if meta is None:
            fail(f"JavaScript package {key} is not in client/package-lock.json.")
        license_name = meta.get("license")
        if not license_name:
            fail(f"JavaScript package {key} has no lockfile license.")
        package_dir = CLIENT_ROOT / key
        license_text = None
        license_path = None
        search_dirs = [package_dir]
        if "node_modules/" in key:
            search_dirs.append(CLIENT_ROOT / "node_modules" / "react-native")
            search_dirs.append(CLIENT_ROOT / "node_modules" / "metro")
        for directory in search_dirs:
            for candidate in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING"):
                path = directory / candidate
                if path.is_file():
                    license_text = path.read_text().replace("\r\n", "\n")
                    license_path = str(path.relative_to(CLIENT_ROOT))
                    break
            if license_text is not None:
                break
        if license_text is None and license_name == "MIT" and (
            "/@react-native/" in f"/{key}" or key.endswith("/metro-runtime") or "/metro-runtime" in key
        ):
            fallback = NOTICES / "texts" / "mit-react-native.txt"
            license_text = fallback.read_text().replace("\r\n", "\n")
            license_path = "client/android/notices/texts/mit-react-native.txt"
        if license_text is None:
            fail(f"JavaScript package {key} has no LICENSE file in {package_dir}.")
        loaded.append(
            {
                "key": key,
                "name": meta.get("name") or Path(key).name,
                "version": meta.get("version") or "",
                "license": license_name,
                "licensePath": license_path,
                "licenseText": license_text,
            }
        )
    loaded.sort(key=lambda item: item["key"])
    return loaded


def section(title: str, body: str) -> str:
    bar = "=" * 64
    return f"{bar}\n{title}\n{bar}\n\n{body.rstrip()}\n"


def render_notices(
    *,
    version_name: str,
    version_code: str,
    artifacts: dict[str, Path],
    js_packages: list[dict[str, str]],
) -> str:
    texts = verify_vendored_texts()
    pending = read_json(NOTICES / "pending-reviews.json")
    if pending.get("grantsApproval") is not False:
        fail("pending-reviews.json must not grant approval.")
    pom = load_pom_licenses()
    extracted = extract_artifact_notices(artifacts)

    parts = [
        "DroverHand Android React host — third-party notices",
        f"Application: {RELEASE_APPLICATION_ID}",
        f"Version: {version_name} ({version_code})",
        "These notices ship with the APK and Play bundle.",
        "This file grants no license approval and no permission to distribute.",
        "Pending maintainer reviews remain listed at the end.",
        "",
    ]

    artifact_lines = []
    for row in load_expected_artifacts():
        artifact_lines.append(
            f"{row['coordinate']}  {row['file']}  SHA-256 {row['sha256']}  POM {pom.get(row['coordinate'], '(missing)')}"
        )
    parts.append(section("1. Resolved release artifacts", "\n".join(artifact_lines)))

    extracted_blocks = []
    if not extracted:
        fail("No LICENSE or NOTICE files were extracted from the release artifacts.")
    for coordinate, name, text in extracted:
        extracted_blocks.append(f"----- {coordinate} :: {name} -----\n{text.rstrip()}\n")
    parts.append(section("2. License and notice files extracted from the resolved artifacts", "\n".join(extracted_blocks)))

    vendored_order = [
        ("React Native 0.88.2", "texts/mit-react-native.txt"),
        ("Hermes 260318099.0.5", "texts/mit-hermes.txt"),
        ("Fresco 3.7.0", "texts/mit-fresco.txt"),
        ("Bolts Tasks 1.4.0 LICENSE", "texts/bolts-1.4.0-LICENSE.txt"),
        ("Bolts Tasks 1.4.0 PATENTS", "texts/bolts-1.4.0-PATENTS.txt"),
        ("OkHttp 4.9.2", "texts/okhttp-LICENSE.txt"),
        ("OkHttp Public Suffix NOTICE", "texts/okhttp-publicsuffix-NOTICE.txt"),
        ("Mozilla Public License 2.0", "texts/mpl-2.0.txt"),
        ("Okio 2.9.0", "texts/okio-LICENSE.txt"),
        ("fbjni 0.7.0", "texts/fbjni-LICENSE.txt"),
        ("SoLoader 0.12.1", "texts/soloader-LICENSE.txt"),
        ("Yoga in React Native 0.88.2", "texts/mit-yoga.txt"),
        ("infer-annotation 0.18.0", "texts/mit-infer-annotation.txt"),
        ("Folly 2024.11.18.00", "texts/folly-LICENSE.txt"),
        ("glog 0.3.5", "texts/glog-COPYING.txt"),
        ("double-conversion 1.1.6", "texts/double-conversion-LICENSE.txt"),
        ("fmt 12.1.0", "texts/mit-fmt.txt"),
        ("Boost Software License 1.0", "texts/boost-BSL-1.0.txt"),
        ("LLVH / LLVM Support", "texts/llvh-LICENSE.txt"),
        ("Dragonbox", "texts/dragonbox-NOTICE.txt"),
        ("Lucent dtoa.c", "texts/dtoa-NOTICE.txt"),
        ("Lucent g_fmt.c", "texts/gfmt-NOTICE.txt"),
        ("ZIP / miniz Unlicense", "texts/zip-UNLICENSE.txt"),
        ("fast_float MIT option", "texts/fastfloat-LICENSE-MIT.txt"),
        ("fast_float Apache option", "texts/fastfloat-LICENSE-APACHE.txt"),
        ("fast_float Boost option", "texts/fastfloat-LICENSE-BOOST.txt"),
        ("libjpeg-turbo 2.1.5.1", "texts/libjpeg-turbo-LICENSE.md"),
        ("Independent JPEG Group README", "texts/ijg-README"),
        ("NDK libc++ and libc++abi", "texts/ndk-libcxx.txt"),
        ("Dragonbox Apache option", "texts/dragonbox-LLVM.txt"),
        ("LLVH ConvertUTF", "texts/llvh-unicode.txt"),
        ("LLVH regular expressions", "texts/llvh-regex.txt"),
        ("LLVH MD5 attribution", "texts/llvh-md5.txt"),
        ("libjpeg-turbo Arm NEON (Zlib)", "texts/jpeg-neon.txt"),
        ("Apache License 2.0", "texts/apache-2.0.txt"),
        ("AndroidX LICENSE.txt extracted from androidx.core:core:1.16.0", "texts/androidx-LICENSE.txt"),
    ]
    vendored_blocks = []
    for title, key in vendored_order:
        vendored_blocks.append(f"----- {title} -----\n{texts[key].read_text().replace(chr(13)+chr(10), chr(10)).rstrip()}\n")
    parts.append(
        section(
            "3. Notices for components whose published artifacts omit LICENSE files",
            "The react-android, hermes-android, Fresco, and Bolts artifacts ship no LICENSE file. "
            "The texts below are the tagged upstream notices for the versions this release resolves. "
            "Boost appears as 1.86.0 Context in Hermes and 1.83.0 headers in React Native. "
            "fast_float is 8.0.0 in React Native and 8.1.0 in Hermes; both tags carry the same three license files.\n\n"
            + "\n".join(vendored_blocks),
        )
    )

    js_blocks = []
    if not js_packages:
        fail("The Android JavaScript package list is empty.")
    for package in js_packages:
        js_blocks.append(
            f"----- {package['name']} {package['version']} ({package['license']}) -----\n"
            f"{package['licenseText'].rstrip()}\n"
        )
    parts.append(section("4. JavaScript packages in the Android bundle", "\n".join(js_blocks)))

    pending_lines = [
        "Distribution stays blocked until maintainers record a decision for every item.",
        f"Tracking: {pending['issue']}",
        "",
    ]
    for item in pending["items"]:
        pending_lines.append(f"- {item['id']}: {item['component']}. {item['reason']}")
    parts.append(section("5. Pending maintainer reviews", "\n".join(pending_lines)))
    parts.append(npm_notices.render())
    return "\n".join(parts).rstrip() + "\n"


def maven_purl(coordinate: str) -> str:
    group, artifact, version = coordinate.split(":")
    return f"pkg:maven/{group}/{artifact}@{version}"


def render_sbom(
    *,
    version_name: str,
    version_code: str,
    artifacts: dict[str, Path],
    js_packages: list[dict[str, str]],
    notices_sha256: str,
) -> dict:
    pom = load_pom_licenses()
    pending = read_json(NOTICES / "pending-reviews.json")
    components = []
    for row in load_expected_artifacts():
        path = artifacts[row["coordinate"]]
        components.append(
            {
                "type": "library",
                "bom-ref": maven_purl(row["coordinate"]),
                "group": row["coordinate"].split(":")[0],
                "name": row["coordinate"].split(":")[1],
                "version": row["coordinate"].split(":")[2],
                "purl": maven_purl(row["coordinate"]),
                "hashes": [{"alg": "SHA-256", "content": row["sha256"]}],
                "licenses": [{"license": {"name": pom.get(row["coordinate"], "UNKNOWN")}}],
                "properties": [
                    {"name": "drover:artifactFile", "value": row["file"]},
                    {"name": "drover:resolvedBytes", "value": str(path.stat().st_size)},
                ],
            }
        )

    native = [
        ("boost-1.86.0-context", "Boost.Context", "1.86.0", "BSL-1.0"),
        ("boost-1.83.0-headers", "Boost headers", "1.83.0", "BSL-1.0"),
        ("llvh", "LLVH Support", "hermes-v260318099.0.5", "(Apache-2.0 WITH LLVM-exception) AND NCSA"),
        ("llvh-convertutf", "LLVH ConvertUTF", "hermes-v260318099.0.5", "Unicode 2001-2004"),
        ("llvh-regex", "LLVH regular expressions", "hermes-v260318099.0.5", "BSD-3-Clause"),
        ("llvh-md5", "LLVH MD5", "hermes-v260318099.0.5", "Solar Designer public domain dedication and fallback"),
        ("dragonbox", "Dragonbox", "beeeef91cf6fef89a4d4ba5e95d47ca64ccb3a44", "Apache-2.0 WITH LLVM-exception OR BSL-1.0"),
        ("lucent-dtoa", "Lucent dtoa", "hermes-v260318099.0.5", "Lucent"),
        ("zip-miniz", "ZIP/miniz", "f72dce22bd25d10f8575ec54cf51bf5a5fdcb5ba", "Unlicense"),
        ("folly", "Folly", "2024.11.18.00", "Apache-2.0"),
        ("glog", "glog", "0.3.5", "BSD-3-Clause"),
        ("double-conversion", "double-conversion", "1.1.6", "BSD-3-Clause"),
        ("yoga", "Yoga", "react-native-0.88.2", "MIT"),
        ("fmt", "fmt", "12.1.0", "MIT"),
        ("fast_float-rn", "fast_float", "8.0.0", "Apache-2.0 OR MIT OR BSL-1.0"),
        ("fast_float-hermes", "fast_float", "8.1.0", "Apache-2.0 OR MIT OR BSL-1.0"),
        ("libjpeg-turbo", "libjpeg-turbo", "2.1.5.1", "IJG AND BSD-3-Clause AND Zlib"),
        ("android-libcxx", "Android LLVM libc++", "ndk-27.1.12297006", "Apache-2.0 WITH LLVM-exception"),
        ("okhttp-public-suffix", "Public Suffix List data in OkHttp", "okhttp-4.9.2", "MPL-2.0"),
        ("bolts-patents", "Bolts PATENTS grant", "1.4.0", "Facebook PATENTS v2"),
    ]
    for ref, name, version, license_name in native:
        components.append(
            {
                "type": "library",
                "bom-ref": f"pkg:generic/{ref}@{version}",
                "name": name,
                "version": version,
                "licenses": [{"license": {"name": license_name}}],
                "properties": [{"name": "drover:embeddedNative", "value": "true"}],
            }
        )

    for package in js_packages:
        components.append(
            {
                "type": "library",
                "bom-ref": f"pkg:npm/{package['name']}@{package['version']}",
                "name": package["name"],
                "version": package["version"],
                "purl": f"pkg:npm/{package['name']}@{package['version']}",
                "licenses": [{"license": {"id": package["license"]} if package["license"] in {"MIT", "Apache-2.0", "ISC", "BSD-2-Clause", "BSD-3-Clause"} else {"name": package["license"]}}],
            }
        )

    components.sort(key=lambda item: item["bom-ref"])
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "bom-ref": f"pkg:android/{RELEASE_APPLICATION_ID}@{version_name}",
                "name": RELEASE_APPLICATION_ID,
                "version": version_name,
            },
            "properties": [
                {"name": "drover:versionCode", "value": str(version_code)},
                {"name": "drover:noticesSha256", "value": notices_sha256},
                {"name": "drover:distributionApproved", "value": "false"},
                {"name": "drover:pendingReviews", "value": str(len(pending["items"]))},
            ],
        },
        "components": components,
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")


def notices_required_markers() -> list[str]:
    return [
        "Additional Grant of Patent Rights Version 2",
        "Mozilla Public License, v. 2.0",
        "Boost Software License 1.0",
        "libjpeg-turbo 2.1.5.1",
        "This software is based in part on the work of the Independent JPEG",
        "Permission to use, copy, modify, and distribute this software for any",
        "LLVM Exceptions",
        "fast_float",
        "NDK libc++ and libc++abi",
        "Dragonbox Apache option",
        "LLVH ConvertUTF",
        "LLVH regular expressions",
        "LLVH MD5 attribution",
        "libjpeg-turbo Arm NEON (Zlib)",

    ]
