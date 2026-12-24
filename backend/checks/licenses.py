"""Check locked, installed wheel metadata and enrich the uv runtime CycloneDX inventory.

Wheel metadata names the license of the Python package only. A wheel can also carry compiled
third-party libraries, as files beside it or linked into its extension modules, each under its own
license. Every installed wheel that holds a compiled file therefore needs an entry in NATIVE for
its exact version, written from the wheel's contents, and every library file it carries must be
named there.
"""

import argparse
import json
import re
import sys
import tomllib
from importlib.metadata import distribution, metadata
from pathlib import Path

ALLOWED = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC", "PostgreSQL", "MS-PL"}
EXCEPTIONS = {
    ("aiohappyeyeballs", "2.7.1", "PSF-2.0"),
    ("typing-extensions", "4.16.0", "PSF-2.0"),
    ("regex", "2026.12.10", "Apache-2.0 AND CNRI-Python"),
    ("pillow", "13.0.0", "MIT-CMU"),
    ("cffi", "2.1.1", "MIT-0"),
}
# Approved for the development environment only. verify() refuses them in a serving image.
DEVELOPMENT_EXCEPTIONS = {
    ("certifi", "2026.11.20", "MPL-2.0"),
    ("pathspec", "1.1.1", "MPL-2.0"),
}
DEVELOPMENT_ONLY = {name for name, _, _ in DEVELOPMENT_EXCEPTIONS}
# Approved third-party parts of a wheel whose license is not in ALLOWED, by exact wheel version:
# (package, version, part, license). The owner approved licenses that put no copyleft or
# reciprocal terms on this project and can be named exactly here. A GPL, AGPL, source-available
# or linked-in LGPL part is not covered by that approval and must be reported instead.
NATIVE_EXCEPTIONS = {
    ("pillow", "13.0.0", "libfreetype", "FTL"),
    ("pillow", "13.0.0", "bzip2, linked in", "bzip2-1.0.6"),
    ("pillow", "13.0.0", "libharfbuzz", "MIT-Modern-Variant"),
    ("pillow", "13.0.0", "libjpeg", "IJG AND BSD-3-Clause AND Zlib"),
    ("pillow", "13.0.0", "liblzma", "0BSD"),
    ("pillow", "13.0.0", "libpng16", "libpng-2.0"),
    ("pillow", "13.0.0", "libtiff", "libtiff"),
    ("pillow", "13.0.0", "libXau", "MIT-open-group"),
    ("pillow", "13.0.0", "libXdmcp, linked in", "MIT-open-group"),
    ("pillow", "13.0.0", "libxcb", "X11"),
    ("pillow", "13.0.0", "zlib-ng, linked in", "Zlib"),
    ("pydantic-core", "2.50.5", "icu_normalizer, linked in", "Unicode-3.0"),
}
# Approved for the development environment only, as DEVELOPMENT_EXCEPTIONS are.
NATIVE_DEVELOPMENT_EXCEPTIONS = {
    ("librt", "0.17.0", "cpython argument parsing, linked in", "PSF-2.0"),
    ("mypy", "1.20.2", "cpython argument parsing, linked in", "PSF-2.0"),
}

# What each wheel with compiled files carries besides its own code, found by reading the files
# installed from the Linux x86-64 wheels (file lists, `ldd`, embedded version strings and the
# license texts the wheel ships). A part is a separate file in the wheel's `.libs` directory
# unless it says it is linked in, which means into the wheel's own modules or those files. Where a part offers
# a choice of licenses, the one taken is recorded. An empty entry means the compiled files hold
# the project's own code only. Wheels for other platforms can differ and are not installed here.
NATIVE: dict[tuple[str, str], dict[str, str]] = {
    # llhttp 9, vendored HTTP parser.
    ("aiohttp", "3.14.5"): {"llhttp, linked in": "MIT"},
    ("asyncpg", "0.32.0"): {},
    # libffi is linked into _cffi_backend.
    ("cffi", "2.1.1"): {"libffi, linked in": "MIT"},
    # OpenSSL 4.1.1 and the Rust crates asn1, base64, itoa, once_cell, openssl, openssl-sys, pem,
    # pyo3 and pyo3-ffi are linked into _rust.abi3.so.
    ("cryptography", "51.0.1"): {
        "openssl, linked in": "Apache-2.0",
        "rust crates, linked in": "Apache-2.0 AND MIT AND BSD-3-Clause",
    },
    ("frozenlist", "1.8.0"): {},
    # http-parser and llhttp, both vendored, parse URLs and messages. Their license texts are in
    # the wheel.
    ("httptools", "0.9.0"): {"http-parser, linked in": "MIT", "llhttp, linked in": "MIT"},
    # Development only. The mypyc runtime with libbase64; three files of it are from CPython.
    ("librt", "0.17.0"): {
        "libbase64, linked in": "BSD-2-Clause",
        "cpython argument parsing, linked in": "PSF-2.0",
    },
    ("msgspec", "0.22.0"): {},
    ("multidict", "7.3.0"): {},
    # Development only. Compiled with mypyc; typeshed stubs are data, not compiled code.
    ("mypy", "1.20.2"): {"cpython argument parsing, linked in": "PSF-2.0"},
    # FreeType is offered under FTL or GPL-2.0-or-later and Zstandard under BSD-3-Clause or
    # GPL-2.0-only; the first of each is taken. libaom also carries the Alliance for Open Media
    # Patent License 1.0. FriBiDi (LGPL-2.1-or-later) is not in the wheel: text layout looks for
    # a system copy when asked for and works without one. libimagequant (GPL-3.0) is absent.
    ("pillow", "13.0.0"): {
        "libavif": "BSD-2-Clause",
        "aom, linked in": "BSD-2-Clause",
        "dav1d, linked in": "BSD-2-Clause",
        "libyuv, linked in": "BSD-3-Clause",
        "libbrotlicommon": "MIT",
        "libbrotlidec": "MIT",
        "libfreetype": "FTL",
        "bzip2, linked in": "bzip2-1.0.6",
        "libharfbuzz": "MIT-Modern-Variant",
        "raqm, linked in": "MIT",
        "libjpeg": "IJG AND BSD-3-Clause AND Zlib",
        "liblcms2": "MIT",
        "liblzma": "0BSD",
        "libopenjp2": "BSD-2-Clause",
        "libpng16": "libpng-2.0",
        "libsharpyuv": "BSD-3-Clause",
        "libtiff": "libtiff",
        "libwebp": "BSD-3-Clause",
        "libwebpdemux": "BSD-3-Clause",
        "libwebpmux": "BSD-3-Clause",
        "libXau": "MIT-open-group",
        "libxcb": "X11",
        "libXdmcp, linked in": "MIT-open-group",
        "zlib-ng, linked in": "Zlib",
        "libzstd": "BSD-3-Clause",
    },
    ("propcache", "0.5.4"): {},
    # Rust crates linked into _pydantic_core. Those that leave their names in the file are ahash,
    # aho-corasick, base64, getrandom, hashbrown, hex, icu_normalizer, idna, indexmap, jiter,
    # lexical-parse-float, lru, memchr, num-bigint, num-integer, once_cell, percent-encoding, pyo3,
    # pyo3-ffi, regex, regex-automata, regex-syntax, serde_json, smallvec, speedate, url and uuid:
    # all MIT or Apache-2.0 by choice, except icu_normalizer.
    ("pydantic-core", "2.50.5"): {
        "rust crates, linked in": "MIT AND Apache-2.0",
        "icu_normalizer, linked in": "Unicode-3.0",
    },
    # libsrtp 2.8.2 and OpenSSL 3.5.9 are linked into _binding.abi3.so.
    ("pylibsrtp", "1.1.0"): {
        "libsrtp2, linked in": "BSD-3-Clause",
        "openssl, linked in": "Apache-2.0",
    },
    ("pyyaml", "6.0.5"): {"libyaml, linked in": "MIT"},
    ("regex", "2026.12.10"): {},
    # Development only. One executable built from Rust crates; its license file lists them.
    ("ruff", "0.17.8"): {},
    # libuv 1.53.0 is linked into loop.so. The wheel ships no libuv license text; libuv is MIT
    # with BSD-2-Clause and ISC parts.
    ("uvloop", "0.24.0"): {"libuv, linked in": "MIT AND BSD-2-Clause AND ISC"},
    ("websockets", "17.4"): {},
    ("yarl", "1.25.1"): {},
}
_MAGIC = (b"\x7fELF", b"MZ", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe")
_LIBRARY_DIRECTORY = re.compile(r"(^|/)[^/]+\.(libs|dylibs)/([^/]+)$")

CLASSIFIERS = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}


def license_expression(name: str, version: str) -> str:
    info = metadata(name)
    if info["Version"] != version:
        raise ValueError(f"Installed version mismatch for {name}")
    value = info.get("License-Expression") or info.get("License")
    if value:
        return {"Apache 2.0": "Apache-2.0", "MIT License": "MIT"}.get(value, value)
    matches = [CLASSIFIERS[item] for item in info.get_all("Classifier", []) if item in CLASSIFIERS]
    if len(matches) != 1:
        raise ValueError(f"Missing or ambiguous license for {name}")
    return matches[0]


def approved(name: str, version: str, expression: str, runtime: bool) -> bool:
    if (name, version, expression) in EXCEPTIONS:
        return True
    if not runtime and (name, version, expression) in DEVELOPMENT_EXCEPTIONS:
        return True
    return all(part in ALLOWED for part in re.split(" AND | OR ", expression))


def native_parts(name: str) -> tuple[bool, set[str]]:
    """Whether the installed wheel holds compiled files, and the library files beside it."""
    compiled = False
    libraries: set[str] = set()
    for item in distribution(name).files or []:
        try:
            with open(str(item.locate()), "rb") as file:
                magic = file.read(4)
        except OSError:
            continue
        if not magic.startswith(_MAGIC):
            continue
        compiled = True
        found = _LIBRARY_DIRECTORY.search(item.as_posix())
        if found:
            # libjpeg-6dc8d115.so.62.4.0 is libjpeg: the tag and the version are the build's.
            libraries.add(re.split(r"[-.]", found.group(3), maxsplit=1)[0])
    return compiled, libraries


def native_failures(name: str, version: str, runtime: bool) -> list[str]:
    compiled, libraries = native_parts(name)
    parts = NATIVE.get((name, version))
    if parts is None:
        return [f"{name} {version} holds compiled files that were not reviewed"] if compiled else []
    failures = [
        f"{name} {version} carries {library}, which its review does not name"
        for library in sorted(libraries - parts.keys())
    ]
    failures += [
        f"{name} {version} no longer carries {part}: review the wheel again"
        for part in sorted(parts)
        if not part.endswith(", linked in") and part not in libraries
    ]
    if parts and not compiled:
        failures.append(f"{name} {version} holds no compiled files: review the wheel again")
    failures += [
        f"{name} {version} carries {part} ({expression}), which requires review"
        for part, expression in sorted(parts.items())
        if (name, version, part, expression) not in NATIVE_EXCEPTIONS
        and (runtime or (name, version, part, expression) not in NATIVE_DEVELOPMENT_EXCEPTIONS)
        and not all(item in ALLOWED for item in expression.split(" AND "))
    ]
    return failures


def verify(path: Path) -> list[str]:
    lock = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))
    sbom = json.loads(path.read_bytes())
    runtime = {c["name"]: c for c in sbom["components"]}
    if not runtime or sbom["bomFormat"] != "CycloneDX":
        raise ValueError("No runtime inventory")
    if DEVELOPMENT_ONLY & runtime.keys():
        raise ValueError("Development-only dependencies in serving image")
    failures = []
    seen = set()
    for package in lock["package"]:
        name = package["name"]
        version = package["version"]
        if name == "drover-backend":
            continue
        if package["source"] != {"registry": "https://pypi.org/simple"} or not package["wheels"]:
            raise ValueError(f"Expected wheel artifacts from PyPI for {name}")
        for artifact in package["wheels"]:
            if not re.fullmatch("sha256:[a-f0-9]{64}", artifact["hash"]):
                raise ValueError(f"Missing wheel digest for {name}")
        if name == "colorama" and sys.platform != "win32" and name not in runtime:
            continue
        expression = license_expression(name, version)
        if name in runtime:
            if runtime[name]["version"] != version:
                raise ValueError(f"Runtime version mismatch for {name}")
            runtime[name]["licenses"] = [{"expression": expression}]
            seen.add(name)
        if not approved(name, version, expression, name in runtime):
            failures.append(f"{name} {version} requires review ({expression})")
        failures += native_failures(name, version, name in runtime)
    if seen != runtime.keys():
        raise ValueError("Unexpected runtime package")
    path.write_text(json.dumps(sbom, indent=2) + "\n", encoding="utf-8")
    print(f"Checked {len(seen)} runtime packages and the locked development environment")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("sbom", type=Path)
    problems = verify(parser.parse_args().sbom)
    if problems:
        sys.exit("\n".join(problems))
