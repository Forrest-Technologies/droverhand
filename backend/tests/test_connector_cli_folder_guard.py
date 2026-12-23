"""FolderGuard: the path checks the connector applies on the person's own computer."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from drover.connector_cli.errors import ConnectorRefusedError
from drover.connector_cli.folder_guard import (
    CONFIG_SENTENCE,
    OUTSIDE_SENTENCE,
    FolderGuard,
)
from drover.connector_cli.models import ConnectorFolder

WINDOWS_ONLY = pytest.mark.skipif(os.name != "nt", reason="Windows file system forms.")
NOT_WINDOWS = pytest.mark.skipif(os.name == "nt", reason="A backslash separates names there.")


def _guard(folder: Path, config: Path | None = None) -> FolderGuard:
    name = folder.name
    return FolderGuard(
        [ConnectorFolder(name, str(folder))], str(config or folder.parent / "config")
    )


def test_a_path_inside_is_allowed(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    index = site / "index.html"
    index.write_text("hi", encoding="utf-8")

    guard = _guard(site)

    assert guard.resolve("index.html") == str(index.resolve())
    assert guard.resolve(str(index)) == str(index.resolve())


def test_a_path_outside_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    outside = tmp_path / "secret.txt"
    outside.write_text("no", encoding="utf-8")

    with pytest.raises(ConnectorRefusedError) as error:
        _guard(site).resolve(str(outside))

    assert str(error.value) == OUTSIDE_SENTENCE


def test_dot_dot_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    (site / "sub").mkdir(parents=True)
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")

    guard = _guard(site)

    with pytest.raises(ConnectorRefusedError) as error:
        guard.resolve("sub/../../secret.txt")

    assert str(error.value) == OUTSIDE_SENTENCE
    assert guard.resolve("sub/../inside.txt") == str((site / "inside.txt").resolve())


def test_a_link_out_of_the_folder_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("no", encoding="utf-8")
    os.symlink(outside, site / "door", target_is_directory=True)

    with pytest.raises(ConnectorRefusedError) as error:
        _guard(site).resolve("door/secret.txt")

    assert str(error.value) == OUTSIDE_SENTENCE


def test_a_link_that_stays_inside_is_followed(tmp_path: Path) -> None:
    site = tmp_path / "site"
    docs = site / "docs"
    docs.mkdir(parents=True)
    (docs / "a.md").write_text("a", encoding="utf-8")
    os.symlink(docs, site / "alias", target_is_directory=True)

    assert _guard(site).resolve("alias/a.md") == str((docs / "a.md").resolve())


@pytest.mark.parametrize(
    "name", ["site-old", pytest.param("site\\old", marks=NOT_WINDOWS, id="backslash")]
)
def test_a_sibling_with_the_same_prefix_is_refused(tmp_path: Path, name: str) -> None:
    site = tmp_path / "site"
    site.mkdir()
    sibling = tmp_path / name
    sibling.mkdir()
    file = sibling / "index.html"
    file.write_text("old", encoding="utf-8")

    with pytest.raises(ConnectorRefusedError) as error:
        _guard(site).resolve(str(file))

    assert str(error.value) == OUTSIDE_SENTENCE


def test_a_write_through_a_final_link_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    target = site / "real.txt"
    target.write_text("real", encoding="utf-8")
    os.symlink(target, site / "link.txt")

    guard = _guard(site)

    with pytest.raises(ConnectorRefusedError) as error:
        guard.resolve("link.txt", write=True)
    assert "link" in str(error.value)
    assert guard.resolve("link.txt") == str(target.resolve())


def test_the_connectors_own_config_is_refused(tmp_path: Path) -> None:
    home = tmp_path / "home"
    config = home / ".config" / "drover-connector"
    config.mkdir(parents=True)
    (config / "credential.json").write_text("{}", encoding="utf-8")

    guard = FolderGuard([ConnectorFolder("home", str(home))], str(config))

    with pytest.raises(ConnectorRefusedError) as error:
        guard.resolve(".config/drover-connector/credential.json")
    assert str(error.value) == CONFIG_SENTENCE
    with pytest.raises(ConnectorRefusedError):
        FolderGuard([ConnectorFolder("config", str(config))], str(config))


def test_another_spelling_does_not_reach_the_connectors_own_config(tmp_path: Path) -> None:
    config = tmp_path / "Home" / "D\u00e9j\u00e0" / "Config"
    config.mkdir(parents=True)
    (config / "pairing.json").write_text("{}", encoding="utf-8")
    guard = FolderGuard([ConnectorFolder("home", str(tmp_path / "Home"))], str(config))

    for path in ("D\u00e9j\u00e0/CONFIG/pairing.json", "De\u0301ja\u0300/Config/pairing.json"):
        if (tmp_path / "Home" / path).exists():
            with pytest.raises(ConnectorRefusedError) as error:
                guard.resolve(path)
            assert str(error.value) == CONFIG_SENTENCE


def test_the_filesystem_root_cannot_be_offered(tmp_path: Path) -> None:
    root = tmp_path.anchor

    with pytest.raises(ConnectorRefusedError) as error:
        FolderGuard([ConnectorFolder("root", root)], None)

    assert "root" in str(error.value)


def test_case_follows_the_file_system(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    (tmp_path / "Other").mkdir()
    different_case = str(tmp_path / "SITE" / "x.txt")
    ignores_case = (tmp_path / "SITE").exists()
    guard = _guard(site)

    if ignores_case:
        assert guard.resolve(different_case) == str((site / "x.txt").resolve())
    else:
        with pytest.raises(ConnectorRefusedError):
            guard.resolve(different_case)


def test_a_folder_is_chosen_by_its_name_or_a_path_inside(tmp_path: Path) -> None:
    site = tmp_path / "site"
    sub = site / "sub"
    sub.mkdir(parents=True)
    guard = FolderGuard([ConnectorFolder("site", str(site))], str(tmp_path / "config"))

    assert guard.resolve_folder("site") == str(site.resolve())
    assert guard.resolve_folder(None) == str(site.resolve())
    assert guard.resolve_folder("sub") == str(sub.resolve())


def test_a_folder_that_does_not_exist_cannot_be_offered(tmp_path: Path) -> None:
    with pytest.raises(ConnectorRefusedError) as error:
        FolderGuard([ConnectorFolder("missing", str(tmp_path / "missing"))], None)

    assert "does not exist" in str(error.value)


def test_blank_control_and_long_paths_are_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    guard = _guard(site)

    with pytest.raises(ConnectorRefusedError) as blank:
        guard.resolve("   ")
    assert str(blank.value) == "A path is needed."
    with pytest.raises(ConnectorRefusedError):
        guard.resolve("a\x00b")
    with pytest.raises(ConnectorRefusedError):
        guard.resolve("a" * 1025)


@WINDOWS_ONLY
def test_unc_device_and_long_prefix_paths_are_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    guard = _guard(site)

    for path in (r"\\server\share\file.txt", r"\\?\C:\temp\file.txt", r"\\.\C:\temp\file.txt"):
        with pytest.raises(ConnectorRefusedError) as error:
            guard.resolve(path)
        assert "Network, device and long-prefix" in str(error.value)


@WINDOWS_ONLY
def test_drive_relative_paths_are_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    guard = _guard(site)

    for path in ("C:file.txt", "C:"):
        with pytest.raises(ConnectorRefusedError) as error:
            guard.resolve(path)
        assert "names a drive" in str(error.value)


@WINDOWS_ONLY
def test_a_stream_suffix_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    guard = _guard(site)

    for path in ("notes.txt:secret", str(site / "notes.txt:secret")):
        with pytest.raises(ConnectorRefusedError) as error:
            guard.resolve(path)
        assert "stream" in str(error.value)


@WINDOWS_ONLY
def test_reserved_names_are_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    guard = _guard(site)

    for path in ("CON", "sub/NUL.txt", "COM1", "lpt9.log", "sub/AUX "):
        with pytest.raises(ConnectorRefusedError) as error:
            guard.resolve(path)
        assert "name Windows keeps for a device" in str(error.value)


@WINDOWS_ONLY
def test_a_junction_out_is_refused(tmp_path: Path) -> None:
    site = tmp_path / "site"
    site.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("no", encoding="utf-8")
    junction = site / "junction"
    command = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe")
    created = subprocess.run(  # noqa: S603 - fixed Windows tool and test-owned paths
        [command, "/c", "mklink", "/J", str(junction), str(outside)],
        check=False,
        capture_output=True,
    )
    assert created.returncode == 0

    with pytest.raises(ConnectorRefusedError) as error:
        _guard(site).resolve("junction/secret.txt")

    assert str(error.value) == OUTSIDE_SENTENCE
