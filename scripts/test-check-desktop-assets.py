import hashlib
import importlib.util
import struct
import tempfile
import unittest
from pathlib import Path


spec = importlib.util.spec_from_file_location("assets", Path(__file__).with_name("check-desktop-assets.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

VERSION = "1.2.3-preview.4"


def pe(machine):
    header = bytearray(0x40)
    header[:2] = b"MZ"
    struct.pack_into("<I", header, 0x3C, 0x40)
    return bytes(header) + b"PE\0\0" + struct.pack("<H", machine) + b"\0" * 32


def write(root, name, data):
    (root / name).write_bytes(data)
    (root / (name + ".sha256")).write_text(f"{hashlib.sha256(data).hexdigest()}  {name}\n")


def populate(root):
    write(root, f"drover-windows-x64-{VERSION}-unsigned.exe", pe(0x14C))
    write(root, f"drover-windows-arm64-{VERSION}-unsigned.exe", pe(0x14C))
    write(root, f"drover-macos-arm64-{VERSION}-unsigned.dmg", b"dmg")
    write(root, f"drover-linux-x64-{VERSION}-unsigned.AppImage", b"appimage")


class DesktopAssetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.addCleanup(self.temporary.cleanup)

    def test_happy_path(self):
        populate(self.root)
        rows = module.check_assets(self.root, VERSION)
        self.assertEqual(len(rows), 4)
        self.assertEqual(module.main(["x", str(self.root), VERSION]), 0)

    def test_missing_file(self):
        populate(self.root)
        (self.root / f"drover-macos-arm64-{VERSION}-unsigned.dmg").unlink()
        with self.assertRaisesRegex(ValueError, "Missing"):
            module.check_assets(self.root, VERSION)
        self.assertEqual(module.main(["x", str(self.root), VERSION]), 1)

    def test_empty_file(self):
        populate(self.root)
        write(self.root, f"drover-linux-x64-{VERSION}-unsigned.AppImage", b"")
        with self.assertRaisesRegex(ValueError, "empty"):
            module.check_assets(self.root, VERSION)

    def test_bad_checksum(self):
        populate(self.root)
        (self.root / f"drover-macos-arm64-{VERSION}-unsigned.dmg.sha256").write_text("0" * 64 + "  x.dmg\n")
        with self.assertRaisesRegex(ValueError, "sha256"):
            module.check_assets(self.root, VERSION)

    def test_extra_file(self):
        populate(self.root)
        (self.root / "notes.txt").write_text("x")
        with self.assertRaisesRegex(ValueError, "Unexpected"):
            module.check_assets(self.root, VERSION)

    def test_non_pe_exe(self):
        populate(self.root)
        write(self.root, f"drover-windows-x64-{VERSION}-unsigned.exe", b"not a pe file at all" * 8)
        with self.assertRaisesRegex(ValueError, "not a PE"):
            module.check_assets(self.root, VERSION)

    def test_partial_allows_a_missing_package(self):
        populate(self.root)
        dmg = f"drover-macos-arm64-{VERSION}-unsigned.dmg"
        (self.root / dmg).unlink()
        (self.root / (dmg + ".sha256")).unlink()
        self.assertEqual(len(module.check_assets(self.root, VERSION, partial=True)), 3)
        self.assertEqual(module.main(["x", "--partial", str(self.root), VERSION]), 0)
        self.assertEqual(module.main(["x", str(self.root), VERSION]), 1)

    def test_partial_rejects_empty_and_unpaired(self):
        with self.assertRaisesRegex(ValueError, "No desktop packages"):
            module.check_assets(self.root, VERSION, partial=True)
        populate(self.root)
        (self.root / f"drover-linux-x64-{VERSION}-unsigned.AppImage.sha256").unlink()
        with self.assertRaisesRegex(ValueError, "pair"):
            module.check_assets(self.root, VERSION, partial=True)

    def test_partial_still_checks_checksums(self):
        populate(self.root)
        (self.root / f"drover-macos-arm64-{VERSION}-unsigned.dmg").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "does not match"):
            module.check_assets(self.root, VERSION, partial=True)

    def test_publish_machine(self):
        (self.root / "Drover.Native.exe").write_bytes(pe(0x8664))
        self.assertEqual(module.check_publish_machine(self.root, "x64"), 0x8664)
        with self.assertRaisesRegex(ValueError, "arm64 was required"):
            module.check_publish_machine(self.root, "arm64")
        self.assertEqual(module.main(["x", "--publish-machine", str(self.root), "arm64"]), 1)
        (self.root / "Drover.Native.exe").write_bytes(pe(0xAA64))
        self.assertEqual(module.main(["x", "--publish-machine", str(self.root), "arm64"]), 0)

    def test_publish_machine_non_pe(self):
        (self.root / "Drover.Native.exe").write_bytes(b"MZ" + b"\0" * 100)
        with self.assertRaises(ValueError):
            module.check_publish_machine(self.root, "x64")


if __name__ == "__main__":
    unittest.main()
