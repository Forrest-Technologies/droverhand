#!/usr/bin/env python3
"""Read-only evidence verifier for Android native permissive-license review (#1836).

Inspects the pinned cached release AARs in memory, checks vendored notice hashes,
verifies multi-ABI native library hashes and markers, and checks local NDK
Build IDs when NDK 27.1.12297006 is installed.

This script is strictly read-only. It grants no license approval, no waiver,
no policy change, and modifies no repository or preflight state.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS_DIR))

from android_release import (  # noqa: E402
    AUDIT,
    NOTICES,
    REPO_ROOT,
    fail,
    read_json,
    resolve_release_artifacts,
    sha256_bytes,
    sha256_file,
    verify_vendored_texts,
)

ABIS = ("arm64-v8a", "armeabi-v7a", "x86", "x86_64")
ABI_TO_NDK_TRIPLE = {
    "arm64-v8a": "aarch64-linux-android",
    "armeabi-v7a": "arm-linux-androideabi",
    "x86": "i686-linux-android",
    "x86_64": "x86_64-linux-android",
}

EXPECTED_AAR_SHA256 = {
    "com.facebook.react:react-android:0.88.2": "4713ca60c27a9c80dc0c6205074983c33fc167a28636733b88aca1fa6b47a08e",
    "com.facebook.hermes:hermes-android:260318099.0.5": "1c171d2ace4057127a91ee543c3fd17206fce5053c2ea85aa9376473f1e200eb",
    "com.facebook.fresco:nativeimagetranscoder:3.7.0": "18413e990db85ee7446082bdc6ed94c4d00deb8150a77d62386ebabcff9a41a0",
}

EXPECTED_SO_SHA256 = {
    ("com.facebook.react:react-android:0.88.2", "jni/arm64-v8a/libc++_shared.so"): "3e852764502d06e0cf1080d532ae7c608b7649d946a3a9d7e84e3d4b7d683214",
    ("com.facebook.react:react-android:0.88.2", "jni/armeabi-v7a/libc++_shared.so"): "84e7d99b7b6df960b37c28e43808cc5c2c62d1bb9449e27683fc53309dea5b6c",
    ("com.facebook.react:react-android:0.88.2", "jni/x86/libc++_shared.so"): "3bd6a3c5d1baa1fac3bdd8452ccc403fd1b464b3f80eb9fa207df5ec2d565129",
    ("com.facebook.react:react-android:0.88.2", "jni/x86_64/libc++_shared.so"): "0a2c7afa35b183fdd5a3cb20e2080ad54cbea06c2a4f0bc8f122cb7d1e9e0b9f",
    ("com.facebook.react:react-android:0.88.2", "jni/arm64-v8a/libreactnative.so"): "a9713a254fad7c00a1925d33daf76bbb1676cae69f997b4144a257696c498f77",
    ("com.facebook.react:react-android:0.88.2", "jni/armeabi-v7a/libreactnative.so"): "4094c78d49bf6ccabdc906317a8e467bb54684cb831f980f0d0a76bd5dfdf032",
    ("com.facebook.react:react-android:0.88.2", "jni/x86/libreactnative.so"): "ac7c281bead9493f82c2cbce40390a40365a37efcd42e74f0b146c44ecc22ed6",
    ("com.facebook.react:react-android:0.88.2", "jni/x86_64/libreactnative.so"): "5af6459f3fe1c95e589dbfeb2a3d5a66e4769bf264f34f3d8cf7b9a35a61fd19",
    ("com.facebook.hermes:hermes-android:260318099.0.5", "jni/arm64-v8a/libhermesvm.so"): "692e6644a32faead01e1a06b8b95d49b1c77c0b7e687e8cf09c26f46ff8bf55d",
    ("com.facebook.hermes:hermes-android:260318099.0.5", "jni/armeabi-v7a/libhermesvm.so"): "1ef05e2badecc3a6bf9aeba0febe201a5f916a7d8a6b1cd0ac20bdc2cb4be50b",
    ("com.facebook.hermes:hermes-android:260318099.0.5", "jni/x86/libhermesvm.so"): "ecc613baa55e9d954eefc63aa9a4cb2579daa4fb1fbd2eea5dda416e9fe723d6",
    ("com.facebook.hermes:hermes-android:260318099.0.5", "jni/x86_64/libhermesvm.so"): "aaff59d9a36ed9aeb933186c24ae1bfd0db65cdf7a63c26c53709485662b643f",
    ("com.facebook.fresco:nativeimagetranscoder:3.7.0", "jni/arm64-v8a/libnative-imagetranscoder.so"): "2aed28298a25afd52ac670cf9682398c6c7ba42a57195c01efd565e7ddfe17ca",
    ("com.facebook.fresco:nativeimagetranscoder:3.7.0", "jni/armeabi-v7a/libnative-imagetranscoder.so"): "40905f1c50315f66362a8e10e2ac19d1df62c3f1800bc2ee639047d09c9f1bd9",
    ("com.facebook.fresco:nativeimagetranscoder:3.7.0", "jni/x86/libnative-imagetranscoder.so"): "943c8757e57f59556027d460c0e86738d5969794db905febbe4926fd1d3fa663",
    ("com.facebook.fresco:nativeimagetranscoder:3.7.0", "jni/x86_64/libnative-imagetranscoder.so"): "f6b92ad7f1c30973f40704c46987504757c3d079c7f4ace6efc8b318dd9c22f3",
}

EXPECTED_LIBCXX_BUILD_IDS = {
    "arm64-v8a": "6783a7f3a0d9c67c55a74cadc441ed55aaa493da",
    "armeabi-v7a": "b173eb5eb81feab46ad25ecced0664b7da0ada0b",
    "x86": "7aea7e5e26c88ba854ff9e8e2a73b2ef125b18d0",
    "x86_64": "734ab2eaa203afbb89147d313e46146617bd1a2c",
}

EXPECTED_NOTICE_TEXTS = {
    "texts/fastfloat-LICENSE-MIT.txt": "e562f3f974ced7e69dd1db77b820b36bcf8f30377f1aa105723fba449c53c4e6",
    "texts/fastfloat-LICENSE-APACHE.txt": "097a889aa954d04e088b790b10a4014d6189561d0a6013935a73ce3d4ddaaf06",
    "texts/fastfloat-LICENSE-BOOST.txt": "8d8291caf1cee26d23acf3eb67c9f9a2d58f1c681b16a4fbe8cbfb9e3c0b5a9b",
    "texts/llvh-LICENSE.txt": "8d85c1057d742e597985c7d4e6320b015a9139385cff4cbae06ffc0ebe89afee",
    "texts/dragonbox-NOTICE.txt": "e8e65ed24ea27ce2b6740f1c2f83c17486a823f662afa0a6a2ad52946418c9ff",
    "texts/boost-BSL-1.0.txt": "c9bff75738922193e67fa726fa225535870d2aa1059f91452c411736284ad566",
    "texts/dtoa-NOTICE.txt": "d04360743ae3338bb08ab2106b51e24309e3ca4b1c6b1186139531ade351b7e3",
    "texts/gfmt-NOTICE.txt": "e2cc16ec0bf4b3529332893608c3e347d3defb958e9f30d14cd3d815519b524b",
    "texts/libjpeg-turbo-LICENSE.md": "60c756742db3ad1913304e8b13f0e86e22e51adb50cc0b3333c163f7e45ceec1",
    "texts/ijg-README": "4b7b9f8c03bb8d60270dfd12684e70ab21e4abfd27e73905cd1a7c4cae6f5cdb",
    "texts/ndk-libcxx.txt": "84cf80ffc3e22a785267726dcc8acdaa8d59e2706ef842969ca0ff571477b731",
    "texts/dragonbox-LLVM.txt": "9e45e856bedccee9f67254082ca11851d954de2fed7448c4bed19ad9aab99a91",
    "texts/llvh-unicode.txt": "ccaff25f6d669360508b45746123c453da9046ff1e15ae7e5652b6b89faa90f4",
    "texts/llvh-regex.txt": "44988ade80a58015fbc236273afe55e6b67335b60cea16221f039611bc415889",
    "texts/llvh-md5.txt": "59a0d2fd71bea59e37b3284f962d2a5a7a0cb63290df174801a18212695b2130",
    "texts/jpeg-neon.txt": "3a3f1c938c919ef38a07b84db1ca903e84d214f51688f0d48f4357600cf0eb2a",
}

EXPECTED_PENDING_IDS = [
    "bolts-patents-v2",
    "hermes-boost-context",
    "hermes-llvh",
    "hermes-dragonbox",
    "hermes-lucent-dtoa",
    "hermes-zip-unproven",
    "reactnative-boost-headers",
    "okhttp-public-suffix-mpl",
    "fresco-libjpeg-turbo-ijg",
    "ndk-libcxx-llvm-exception",
    "fast-float-boost-option",
    "fresco-libjpeg-turbo-simd-zlib",
]


def find_ndk_27() -> Path | None:
    candidates = [
        os.environ.get("ANDROID_HOME"),
        os.environ.get("ANDROID_SDK_ROOT"),
        "/opt/homebrew/share/android-commandlinetools",
        str(Path.home() / "Library/Android/sdk"),
    ]
    for root in candidates:
        if not root:
            continue
        ndk = Path(root) / "ndk" / "27.1.12297006"
        if ndk.is_dir():
            return ndk
    return None


def find_llvm_readelf(ndk: Path | None) -> Path | None:
    if ndk is None:
        return None
    matches = sorted(ndk.glob("toolchains/llvm/prebuilt/*/bin/llvm-readelf"))
    return matches[0] if matches else None


def read_build_id(readelf: Path, data: bytes) -> str:
    with tempfile.NamedTemporaryFile(suffix=".so") as handle:
        handle.write(data)
        handle.flush()
        output = subprocess.check_output(
            [str(readelf), "-n", handle.name],
            text=True,
            stderr=subprocess.STDOUT,
        )
    match = re.search(r"Build ID:\s*([0-9a-f]+)", output)
    return match.group(1) if match else "(none)"


def verify_all() -> dict[str, object]:
    artifacts = resolve_release_artifacts()
    verified_texts = verify_vendored_texts()

    # 1. Policy and fail-closed state must remain untouched.
    allowed = read_json(REPO_ROOT / "licenses" / "allowed.json")
    # Match the permissive policy merged in #1860 without granting native release approval.
    expected_allowed = [
        "Apache-2.0",
        "MIT",
        "MIT-0",
        "MIT-CMU",
        "MIT-Modern-Variant",
        "MIT-open-group",
        "X11",
        "ISC",
        "curl",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "0BSD",
        "PostgreSQL",
        "NCSA",
        "HPND",
        "Zlib",
        "libpng-2.0",
        "IJG",
        "libtiff",
        "FTL",
        "bzip2-1.0.6",
        "PSF-2.0",
        "Python-2.0",
        "CNRI-Python",
        "Unicode-3.0",
        "Unicode-DFS-2016",
        "ICU",
        "dtoa",
        "BSL-1.0",
        "MS-PL",
        "UPL-1.0",
        "BlueOak-1.0.0",
        "Unlicense",
        "CC0-1.0"
    ]
    if allowed != expected_allowed:
        fail(f"licenses/allowed.json drifted: {allowed}")

    pending = read_json(NOTICES / "pending-reviews.json")
    if pending.get("grantsApproval") is not False:
        fail("pending-reviews.json must keep grantsApproval=false.")
    actual_pending_ids = [item["id"] for item in pending["items"]]
    if actual_pending_ids != EXPECTED_PENDING_IDS:
        fail(f"pending-reviews.json IDs drifted: {actual_pending_ids}")

    # 2. Verify vendored notice text hashes and known notice defects.
    for rel, expected_sha in EXPECTED_NOTICE_TEXTS.items():
        actual_sha = sha256_file(verified_texts[rel])
        if actual_sha != expected_sha:
            fail(f"Notice text {rel} hash mismatch: expected {expected_sha}, got {actual_sha}")

    ndk_text = verified_texts["texts/ndk-libcxx.txt"].read_text()
    for term in ("LLVM Exceptions", "The libc++ library", "The libc++abi library"):
        if term not in ndk_text:
            fail(f"NDK toolchain notice missing {term}")

    def normalize_comment_text(raw: str) -> str:
        cleaned = re.sub(r"^\s*\*\s*", "", raw, flags=re.MULTILINE)
        return re.sub(r"\s+", " ", cleaned)

    dtoa_text = normalize_comment_text(verified_texts["texts/dtoa-NOTICE.txt"].read_text())
    gfmt_text = normalize_comment_text(verified_texts["texts/gfmt-NOTICE.txt"].read_text())
    if "supporting documentation" not in dtoa_text or "supporting documentation" not in gfmt_text:
        fail("dtoa/g_fmt notices missing expected supporting-documentation clause.")

    ijg_text = re.sub(r"\s+", " ", verified_texts["texts/ijg-README"].read_text())
    if "based in part on the work of the Independent JPEG Group" not in ijg_text:
        fail("ijg-README missing expected IJG binary attribution clause.")

    # 3. Verify parent AAR hashes and all 4 ABI .so hashes.
    for coord, expected_sha in EXPECTED_AAR_SHA256.items():
        actual_sha = sha256_file(artifacts[coord])
        if actual_sha != expected_sha:
            fail(f"{coord} AAR SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")

    so_bytes: dict[tuple[str, str], bytes] = {}
    for (coord, entry), expected_sha in EXPECTED_SO_SHA256.items():
        with zipfile.ZipFile(artifacts[coord]) as archive:
            data = archive.read(entry)
        actual_sha = sha256_bytes(data)
        if actual_sha != expected_sha:
            fail(f"{coord} :: {entry} SHA-256 mismatch: expected {expected_sha}, got {actual_sha}")
        so_bytes[(coord, entry)] = data

    # 4. Inspect ReactAndroid AAR (fast_float 8.0.0, Boost 1.83.0, libc++_shared.so).
    rn_coord = "com.facebook.react:react-android:0.88.2"
    with zipfile.ZipFile(artifacts[rn_coord]) as z:
        names = z.namelist()
        boost_prefab_files = [
            n for n in names
            if n.startswith("prefab/modules/reactnative/include/boost/") and not n.endswith("/")
        ]
        if len(boost_prefab_files) != 2142:
            fail(f"Expected 2142 prefab Boost headers in react-android, found {len(boost_prefab_files)}")
        version_hpp = z.read("prefab/modules/reactnative/include/boost/version.hpp").decode("utf-8", "replace")
        if "#define BOOST_VERSION 108300" not in version_hpp:
            fail("react-android prefab boost/version.hpp is not Boost 1.83.0.")
        non_bsl_boost = [
            n for n in boost_prefab_files
            if "www.boost.org/LICENSE_1_0.txt" not in z.read(n).decode("utf-8", "replace")
            and "Boost Software License" not in z.read(n).decode("utf-8", "replace")
        ]
        if non_bsl_boost:
            fail(f"Unexpected non-BSL Boost prefab headers: {non_bsl_boost[:5]}")

        ff_prefab_files = [
            n for n in names
            if n.startswith("prefab/modules/reactnative/include/fast_float/") and not n.endswith("/")
        ]
        if len(ff_prefab_files) != 9:
            fail(f"Expected 9 prefab fast_float headers in react-android, found {len(ff_prefab_files)}")

        rn_arm64_prefab = z.read("prefab/modules/reactnative/libs/android.arm64-v8a/libreactnative.so")
        boost_compiled_arm64 = sorted(
            set(m.decode("utf-8", "replace") for m in re.findall(rb"boost_1_83_0/(boost/[A-Za-z0-9_./-]+\.hpp)", rn_arm64_prefab))
        )
        if len(boost_compiled_arm64) != 60:
            fail(f"Expected 60 compiled boost_1_83_0 headers in unstripped arm64 libreactnative.so, found {len(boost_compiled_arm64)}")

        for abi in ABIS:
            stripped = so_bytes[(rn_coord, f"jni/{abi}/libreactnative.so")]
            if b"fast_float" not in stripped:
                fail(f"react-android {abi} stripped libreactnative.so missing fast_float symbol/string")
            unstripped = z.read(f"prefab/modules/reactnative/libs/android.{abi}/libreactnative.so")
            for needle in (b"fast_float/include/fast_float", b"boost_1_83_0"):
                if needle not in unstripped:
                    fail(f"react-android {abi} unstripped libreactnative.so missing {needle.decode()}")
            libcxx = so_bytes[(rn_coord, f"jni/{abi}/libc++_shared.so")]
            if b"d8003a456d14a3deb8054cdaa529ffbf02d9b262" not in libcxx:
                fail(f"react-android {abi} libc++_shared.so missing expected NDK r27b clang commit string")

    # 5. Inspect Hermes AAR (fast_float 8.1.0, Dragonbox, Boost 1.86.0 hoost, dtoa, LLVH + embedded sub-components).
    hermes_coord = "com.facebook.hermes:hermes-android:260318099.0.5"
    with zipfile.ZipFile(artifacts[hermes_coord]) as z:
        for abi in ABIS:
            stripped = so_bytes[(hermes_coord, f"jni/{abi}/libhermesvm.so")]
            for sym in (b"hoost_make_fcontext", b"hoost_jump_fcontext", b"hoost_ontop_fcontext", b"LLVM ERROR"):
                if sym not in stripped:
                    fail(f"hermes {abi} stripped libhermesvm.so missing {sym.decode()}")
            unstripped = z.read(f"prefab/modules/hermesvm/libs/android.{abi}/libhermesvm.so")
            for needle in (
                b"fast_float/fast_float/fast_float.h",
                b"dragonbox/dragonbox/dragonbox.h",
                b"boost_1_86_0",
                b"external/dtoa/dtoa.c",
                b"external/dtoa/dtoa.inc",
                b"g_fmt",
                b"external/llvh/lib/Support/SmallVector.cpp",
                b"external/llvh/lib/Support/JSON.cpp",
                b"external/llvh/lib/Support/ConvertUTF.cpp",
                b"external/llvh/lib/Support/regcomp.c",
                b"external/llvh/lib/Support/MD5.cpp",
                b"external/llvh/lib/Support/SHA1.cpp",
            ):
                if needle not in unstripped:
                    fail(f"hermes {abi} unstripped libhermesvm.so missing {needle.decode()}")

    # 6. Inspect Fresco native-imagetranscoder AAR (libjpeg-turbo 2.1.5.1, IJG, ARM NEON SIMD Zlib, static libc++).
    fresco_coord = "com.facebook.fresco:nativeimagetranscoder:3.7.0"
    for abi in ABIS:
        data = so_bytes[(fresco_coord, f"jni/{abi}/libnative-imagetranscoder.so")]
        for needle in (
            b"libjpeg-turbo version 2.1.5.1 (build 20240418)",
            b"Copyright (C) @COPYRIGHT_YEAR@ The libjpeg-turbo Project and many others",
            b"_ZNSt6__ndk122__libcpp_verbose_abortEPKcz",
        ):
            if needle not in data:
                fail(f"fresco {abi} libnative-imagetranscoder.so missing {needle.decode()}")
        has_neon = b"JSIMD_FORCENEON" in data
        if abi in ("arm64-v8a", "armeabi-v7a") and not has_neon:
            fail(f"fresco {abi} expected NEON SIMD marker JSIMD_FORCENEON")
        if abi in ("x86", "x86_64") and has_neon:
            fail(f"fresco {abi} unexpectedly contained NEON SIMD marker JSIMD_FORCENEON")

    # 7. Optional local NDK 27.1.12297006 Build ID check for libc++_shared.so (all 4 ABIs).
    ndk = find_ndk_27()
    readelf = find_llvm_readelf(ndk)
    ndk_build_id_matches: dict[str, bool] = {}
    if ndk is not None and readelf is not None:
        for abi, triple in ABI_TO_NDK_TRIPLE.items():
            aar_id = read_build_id(readelf, so_bytes[(rn_coord, f"jni/{abi}/libc++_shared.so")])
            ndk_so = ndk / f"toolchains/llvm/prebuilt/darwin-x86_64/sysroot/usr/lib/{triple}/libc++_shared.so"
            if not ndk_so.is_file():
                matches = list(ndk.glob(f"toolchains/llvm/prebuilt/*/sysroot/usr/lib/{triple}/libc++_shared.so"))
                ndk_so = matches[0] if matches else ndk_so
            ndk_id = read_build_id(readelf, ndk_so.read_bytes()) if ndk_so.is_file() else "(missing)"
            if aar_id != EXPECTED_LIBCXX_BUILD_IDS[abi]:
                fail(f"libc++_shared.so {abi} Build ID drifted: expected {EXPECTED_LIBCXX_BUILD_IDS[abi]}, got {aar_id}")
            if ndk_so.is_file() and aar_id != ndk_id:
                fail(f"libc++_shared.so {abi} Build ID mismatch vs NDK 27.1.12297006: AAR={aar_id}, NDK={ndk_id}")
            ndk_build_id_matches[abi] = (aar_id == ndk_id)

    return {
        "grantsApproval": False,
        "aarVerified": len(EXPECTED_AAR_SHA256),
        "jniLibrariesVerified": len(EXPECTED_SO_SHA256),
        "noticeTextsVerified": len(EXPECTED_NOTICE_TEXTS),
        "pendingReviewCount": len(actual_pending_ids),
        "reactAndroidBoostPrefabHeaders": 2142,
        "reactAndroidBoostCompiledHeadersArm64": 60,
        "reactAndroidFastFloatPrefabHeaders": 9,
        "ndk27BuildIdVerified": ndk_build_id_matches if ndk_build_id_matches else "skipped (NDK 27.1.12297006 not found)",
        "reviewNotes": ["Check supporting documentation for Lucent and IJG notices."],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Emit machine-readable verification summary.")
    args = parser.parse_args(argv)
    summary = verify_all()
    if args.json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print(
            f"Verified {summary['aarVerified']} parent AARs, {summary['jniLibrariesVerified']} multi-ABI JNI libraries, "
            f"and {summary['noticeTextsVerified']} vendored notice texts."
        )
        print(f"NDK 27.1.12297006 libc++_shared.so Build IDs: {summary['ndk27BuildIdVerified']}")
        print(f"Pending reviews remain intact ({summary['pendingReviewCount']} items, grantsApproval=false).")
        print(f"Review notes: {json.dumps(summary['reviewNotes'])}")
        print("Read-only verification complete. This check grants no license approval or waiver.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
