"""The license gate fails on anything nobody reviewed. Every package here is made up for the test."""

from __future__ import annotations

import importlib.util
import json
from dataclasses import dataclass, field
from email.message import Message
from pathlib import Path
from types import ModuleType

import pytest

_ELF = b"\x7fELF" + bytes(12)


def _load() -> ModuleType:
    path = Path(__file__).resolve().parents[1] / "checks" / "licenses.py"
    spec = importlib.util.spec_from_file_location("license_gate_under_test", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


gate = _load()


@dataclass(frozen=True, slots=True)
class Wheel:
    name: str
    version: str
    expression: str
    runtime: bool = True
    # Installed files by path. A value that starts like a compiled file counts as one.
    files: dict[str, bytes] = field(default_factory=dict)
    installed: str | None = None


class _File:
    def __init__(self, root: Path, path: str) -> None:
        self._root, self._path = root, path

    def locate(self) -> Path:
        return self._root / self._path

    def as_posix(self) -> str:
        return self._path


class _Distribution:
    def __init__(self, files: list[_File]) -> None:
        self.files = files


def check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *wheels: Wheel) -> list[str]:
    """Runs the whole gate over a lock file, an inventory and installed wheels made from `wheels`."""
    by_name = {wheel.name: wheel for wheel in wheels}
    lock = ["version = 1"]
    for wheel in wheels:
        lock += [
            "[[package]]",
            f'name = "{wheel.name}"',
            f'version = "{wheel.version}"',
            'source = { registry = "https://pypi.org/simple" }',
            (
                f'wheels = [{{ url = "https://files.example.test/{wheel.name}.whl", '
                f'hash = "sha256:{"a" * 64}" }}]'
            ),
        ]
        for path, content in wheel.files.items():
            target = tmp_path / wheel.name / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    (tmp_path / "uv.lock").write_text("\n".join(lock) + "\n", encoding="utf-8")
    inventory = tmp_path / "runtime.cdx.json"
    inventory.write_text(
        json.dumps(
            {
                "bomFormat": "CycloneDX",
                "components": [
                    {"name": wheel.name, "version": wheel.version}
                    for wheel in wheels
                    if wheel.runtime
                ],
            }
        ),
        encoding="utf-8",
    )

    def metadata(name: str) -> Message:
        wheel = by_name[name]
        info = Message()
        info["Version"] = wheel.installed or wheel.version
        info["License-Expression"] = wheel.expression
        return info

    def distribution(name: str) -> _Distribution:
        root = tmp_path / name
        return _Distribution([_File(root, path) for path in by_name[name].files])

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(gate, "metadata", metadata)
    monkeypatch.setattr(gate, "distribution", distribution)
    failures: list[str] = gate.verify(inventory)
    return failures


# One package the gate has nothing against, so an inventory is never empty.
PLAIN = Wheel("plainpackage", "1.0.0", "MIT")


def _files(parts: dict[str, str], package: str) -> dict[str, bytes]:
    """The installed files of a wheel that carries `parts`, as its review names them."""
    files = {f"{package}/_module.so": _ELF}
    for part in parts:
        if not part.endswith(", linked in"):
            files[f"{package}.libs/{part}-0a1b2c3d.so.1.2.3"] = _ELF
    return files


def test_the_approved_inventory_passes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert check(tmp_path, monkeypatch, PLAIN) == []
    inventory = json.loads((tmp_path / "runtime.cdx.json").read_text(encoding="utf-8"))
    assert inventory["components"][0]["licenses"] == [{"expression": "MIT"}]


@pytest.mark.parametrize("entry", sorted(gate.EXCEPTIONS))
def test_each_approved_package_exception_passes(
    entry: tuple[str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version, expression = entry
    parts = gate.NATIVE.get((name, version))
    files = _files(parts, name) if parts is not None else {}
    assert check(tmp_path, monkeypatch, Wheel(name, version, expression, files=files)) == []


@pytest.mark.parametrize("entry", sorted(gate.DEVELOPMENT_EXCEPTIONS))
def test_each_development_exception_passes_outside_the_serving_image_only(
    entry: tuple[str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version, expression = entry
    assert check(tmp_path, monkeypatch, PLAIN, Wheel(name, version, expression, False)) == []
    with pytest.raises(ValueError, match="Development-only dependencies in serving image"):
        check(tmp_path, monkeypatch, PLAIN, Wheel(name, version, expression, True))


@pytest.mark.parametrize("key", sorted(gate.NATIVE))
def test_each_reviewed_wheel_passes_with_the_parts_its_review_names(
    key: tuple[str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version = key
    parts = gate.NATIVE[key]
    development = any(entry[:2] == key for entry in gate.NATIVE_DEVELOPMENT_EXCEPTIONS)
    wheel = Wheel(name, version, "MIT", not development, _files(parts, name))
    assert check(tmp_path, monkeypatch, PLAIN, wheel) == []


@pytest.mark.parametrize("entry", sorted(gate.NATIVE_DEVELOPMENT_EXCEPTIONS))
def test_a_development_only_part_fails_inside_the_serving_image(
    entry: tuple[str, str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version, part, expression = entry
    wheel = Wheel(name, version, "MIT", True, _files(gate.NATIVE[name, version], name))
    assert check(tmp_path, monkeypatch, wheel) == [
        f"{name} {version} carries {part} ({expression}), which requires review"
    ]


def test_a_wheel_with_compiled_files_nobody_reviewed_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = Wheel("unreviewed", "1.0.0", "MIT", files={"unreviewed/_speed.so": _ELF})
    assert check(tmp_path, monkeypatch, wheel) == [
        "unreviewed 1.0.0 holds compiled files that were not reviewed"
    ]
    # The same package without compiled files has nothing to review.
    pure = Wheel("unreviewed", "1.0.0", "MIT", files={"unreviewed/__init__.py": b"import os\n"})
    assert check(tmp_path, monkeypatch, pure) == []


def test_a_library_the_review_does_not_name_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version = "pylibsrtp", "1.1.0"
    files = _files(gate.NATIVE[name, version], name)
    files[f"{name}.libs/libsurprise-99887766.so.4"] = _ELF
    assert check(tmp_path, monkeypatch, Wheel(name, version, "BSD-3-Clause", files=files)) == [
        f"{name} {version} carries libsurprise, which its review does not name"
    ]


def test_a_reviewed_wheel_that_lost_a_library_or_its_compiled_files_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version = "pillow", "13.0.0"
    files = _files(gate.NATIVE[name, version], name)
    lost = next(path for path in files if "/libjpeg-" in path)
    del files[lost]
    assert check(tmp_path, monkeypatch, Wheel(name, version, "MIT-CMU", files=files)) == [
        f"{name} {version} no longer carries libjpeg: review the wheel again"
    ]
    assert f"{name} {version} holds no compiled files: review the wheel again" in check(
        tmp_path, monkeypatch, Wheel(name, version, "MIT-CMU")
    )


@pytest.mark.parametrize("entry", sorted(gate.EXCEPTIONS | gate.DEVELOPMENT_EXCEPTIONS))
def test_an_exception_does_not_cover_another_version_of_its_package(
    entry: tuple[str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version, expression = entry
    other = version + ".1"
    runtime = entry in gate.EXCEPTIONS
    wheels = (Wheel(name, other, expression, runtime),) + (() if runtime else (PLAIN,))
    assert f"{name} {other} requires review ({expression})" in check(tmp_path, monkeypatch, *wheels)


@pytest.mark.parametrize(
    "entry", sorted(gate.NATIVE_EXCEPTIONS | gate.NATIVE_DEVELOPMENT_EXCEPTIONS)
)
def test_a_part_exception_does_not_cover_another_version_of_its_wheel(
    entry: tuple[str, str, str, str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    name, version, _, _ = entry
    other = version + ".1"
    wheel = Wheel(name, other, "MIT", False, _files(gate.NATIVE[name, version], name))
    assert check(tmp_path, monkeypatch, PLAIN, wheel) == [
        f"{name} {other} holds compiled files that were not reviewed"
    ]


@pytest.mark.parametrize(
    "expression",
    [
        "GPL-3.0-only",
        "GPL-3.0-or-later",
        "AGPL-3.0-only",
        "LGPL-2.1-only",
        "LGPL-3.0-or-later",
        "MPL-2.0",
        "MIT AND GPL-3.0-only",
        "MIT OR LGPL-2.1-only",
        "SSPL-1.0",
        "BUSL-1.1",
    ],
)
@pytest.mark.parametrize("runtime", [True, False])
def test_a_copyleft_or_source_available_package_fails_wherever_it_is_installed(
    expression: str, runtime: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wheel = Wheel("reciprocal", "2.0.0", expression, runtime)
    wheels = (wheel,) if runtime else (PLAIN, wheel)
    assert check(tmp_path, monkeypatch, *wheels) == [
        f"reciprocal 2.0.0 requires review ({expression})"
    ]


@pytest.mark.parametrize("expression", ["GPL-3.0-only", "LGPL-2.1-only", "MPL-2.0"])
def test_a_copyleft_part_inside_a_reviewed_wheel_fails(
    expression: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(gate.NATIVE, ("carrier", "3.0.0"), {"libreciprocal": expression})
    wheel = Wheel("carrier", "3.0.0", "MIT", files=_files({"libreciprocal": expression}, "carrier"))
    assert check(tmp_path, monkeypatch, wheel) == [
        f"carrier 3.0.0 carries libreciprocal ({expression}), which requires review"
    ]


def test_no_exception_names_a_copyleft_or_source_available_license() -> None:
    refused = ("GPL", "AGPL", "LGPL", "MPL", "SSPL", "BUSL", "EUPL", "CDDL", "EPL", "OSL")
    runtime = [entry[-1] for entry in gate.EXCEPTIONS | gate.NATIVE_EXCEPTIONS]
    development = [entry[-1] for entry in gate.NATIVE_DEVELOPMENT_EXCEPTIONS]
    for expression in runtime + development:
        assert not any(part.startswith(refused) for part in expression.replace("(", " ").split())
    # The two weak-copyleft packages are tools that are never installed in a serving image.
    assert {entry[-1] for entry in gate.DEVELOPMENT_EXCEPTIONS} == {"MPL-2.0"}
    assert {name for name, _, _ in gate.DEVELOPMENT_EXCEPTIONS} == gate.DEVELOPMENT_ONLY


def test_an_installed_wheel_that_is_not_the_locked_version_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="Installed version mismatch for plainpackage"):
        check(tmp_path, monkeypatch, Wheel("plainpackage", "1.0.0", "MIT", installed="1.0.1"))


@pytest.mark.parametrize(
    ("spelling", "spdx"), [("MIT License", "MIT"), ("Apache License 2.0", "Apache-2.0")]
)
def test_license_spelling_is_read_as_spdx(
    monkeypatch: pytest.MonkeyPatch,
    spelling: str,
    spdx: str,
) -> None:
    info = Message()
    info["Version"] = "1.0.0"
    info["License"] = spelling
    monkeypatch.setattr(gate, "metadata", lambda name: info)
    assert gate.license_expression("spelled", "1.0.0") == spdx
