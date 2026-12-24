"""Reading a skill out of an archive that somebody outside the space packed."""

import io
import tarfile
import zipfile

import pytest
from skill_packages import (
    COMMIT,
    DOCUMENT,
    FILES,
    tarred,
    tarred_header,
    tarred_kind,
    zipped,
    zipped_link,
)

from drover.policy import UNLIMITED
from drover.skills.document import SkillProblem
from drover.skills.folders import ImportLimits, Packed

ROOMY = ImportLimits(1 << 20, UNLIMITED)


@pytest.mark.parametrize(
    "content",
    [
        zipped(FILES),
        zipped(FILES, top="export-report/"),
        tarred(FILES),
        tarred(FILES, top="./export-report/"),
    ],
)
def test_a_folder_is_read_whole_however_it_was_packed(content: bytes) -> None:
    packed = Packed(content, ROOMY)
    assert packed.folders() == [""]
    folder = packed.folder("")
    assert folder.document == DOCUMENT
    assert folder.others == {path: FILES[path] for path in FILES if path != "SKILL.md"}


_UNSAFE = ["/etc/passwd", "../SKILL.md", "a/../../b", "a//b", "a\\b", "C:/a", "a\nb", "a\u202eb"]


@pytest.mark.parametrize("path", _UNSAFE)
@pytest.mark.parametrize("pack", [zipped, tarred])
def test_unsafe_paths_links_and_case_collisions_are_refused(pack, path: str) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(SkillProblem, match="file path that is not safe"):
        Packed(pack({**FILES, path: b"x"}), ROOMY)


@pytest.mark.parametrize(
    "content",
    [
        zipped_link("scripts/run.sh", "/etc/passwd"),
        tarred_kind("scripts/run.sh", tarfile.SYMTYPE, "/etc/passwd"),
        tarred_kind("scripts/run.sh", tarfile.LNKTYPE, "SKILL.md"),
        tarred_kind("scripts/run.sh", tarfile.CHRTYPE),
        tarred_kind("scripts/run.sh", tarfile.FIFOTYPE),
    ],
)
def test_links_and_devices_are_refused(content: bytes) -> None:
    with pytest.raises(SkillProblem, match="scripts/run.sh is a link or a device"):
        Packed(content, ROOMY).folder("")


@pytest.mark.parametrize(
    "others",
    [("scripts/Run.sh", "scripts/run.sh"), ("Scripts/a", "scripts/a"), ("notes", "Notes/a")],
)
@pytest.mark.parametrize("pack", [zipped, tarred])
def test_paths_that_differ_only_by_case_are_refused(pack, others: tuple[str, str]) -> None:  # type: ignore[no-untyped-def]
    files = {"SKILL.md": DOCUMENT.encode(), **dict.fromkeys(others, b"x")}
    with pytest.raises(SkillProblem, match="two files with the same name"):
        Packed(pack(files), ROOMY).folder("")


def test_unpacking_stops_at_each_limit() -> None:
    big = {**FILES, "assets/big": bytes(5000)}
    limits = ImportLimits(2000, UNLIMITED)
    for content in (zipped(big), tarred(big)):
        assert len(content) < limits.bytes
        with pytest.raises(SkillProblem, match=r"larger once unpacked .* \(2,000 bytes\)"):
            Packed(content, limits).folder("")
    with pytest.raises(SkillProblem, match="This is larger than this server lets"):
        Packed(zipped(big), ImportLimits(100, UNLIMITED))
    with pytest.raises(SkillProblem, match=r"has 3 files\. .* at most 2\."):
        Packed(zipped(FILES), ImportLimits(1 << 20, 2)).folder("")


def test_a_stream_that_never_becomes_a_file_still_stops() -> None:
    content = tarred_header(64 << 20)
    assert len(content) < 1 << 20
    with pytest.raises(SkillProblem, match="This archive is larger once unpacked"):
        Packed(content, ROOMY)


@pytest.mark.parametrize(
    "content", [b"PK\x03\x04 not a zip", b"\x1f\x8b not a gzip", zipped(FILES)[:200]]
)
def test_a_damaged_archive_is_refused_with_a_sentence(content: bytes) -> None:
    with pytest.raises(SkillProblem, match="damaged or uses a format"):
        Packed(content, ROOMY)


def test_a_repository_offers_each_skill_and_names_its_commit() -> None:
    files = {
        "README.md": b"x",
        **{f"skills/a/{path}": content for path, content in FILES.items()},
        "skills/a/examples/SKILL.md": b"inside another skill",
        "skills/b/SKILL.md": DOCUMENT.encode(),
    }
    packed = Packed(zipped(files, top="repo-main/", commit=COMMIT), ROOMY)
    assert packed.commit == COMMIT
    assert packed.folders() == ["skills/a", "skills/b"]
    assert packed.folders("skills/b") == ["skills/b"]
    assert packed.folders("skills/c") == []
    assert set(packed.folder("skills/a").others) == {
        "scripts/export.py",
        "assets/logo.bin",
        "examples/SKILL.md",
    }
    assert packed.folder("skills/b").others == {}


def test_a_password_and_an_unusual_packing_are_refused() -> None:
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_LZMA) as folder:
        folder.writestr("SKILL.md", DOCUMENT)
    with pytest.raises(SkillProblem, match="packed in a way that cannot be read"):
        Packed(packed.getvalue(), ROOMY).folder("")
    locked = bytearray(zipped({"SKILL.md": DOCUMENT.encode()}))
    # Bit 0 of the flags marks a locked file, in the list and before the file itself.
    locked[6] |= 1
    locked[locked.index(b"PK\x01\x02") + 8] |= 1
    with pytest.raises(SkillProblem, match="locked with a password"):
        Packed(bytes(locked), ROOMY).folder("")
