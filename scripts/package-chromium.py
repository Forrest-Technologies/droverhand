"""Build the unpacked Chromium distribution. Only extension runtime files enter the ZIP."""

from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo
import json
import sys


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src/Drover.Chromium"
FILES = (
    "manifest.json", "icon16.png", "icon48.png", "icon128.png",
    "service-worker.js", "connector-client.js", "storage.js", "consent.js", "control.js", "mobile.js",
    "popup.html", "popup.css", "popup.js",
)


def package(destination):
    manifest = json.loads((SOURCE / "manifest.json").read_text(encoding="utf-8"))
    package_json = json.loads((SOURCE / "package.json").read_text(encoding="utf-8"))
    if manifest["manifest_version"] != 3 or "update_url" in manifest:
        raise ValueError("Expected an unpacked Manifest V3 extension.")
    if manifest.get("version") != package_json.get("version"):
        raise ValueError("manifest.json and package.json versions differ.")
    if manifest["background"]["service_worker"] not in FILES or manifest["action"]["default_popup"] not in FILES:
        raise ValueError("The ZIP must contain both extension entry points.")
    if any(icon not in FILES for icon in manifest["icons"].values()):
        raise ValueError("The ZIP must contain every manifest icon.")
    if manifest["action"]["default_icon"] != manifest["icons"]:
        raise ValueError("The toolbar and extension icons must match.")
    destination.mkdir(parents=True, exist_ok=True)
    archive = destination / "droverhand-chromium.zip"
    with ZipFile(archive, "w") as output:
        for name in sorted(FILES):
            source = SOURCE / name
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"Missing or invalid extension file {name}")
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            output.writestr(info, source.read_bytes(), compress_type=ZIP_DEFLATED)
    checksum = sha256(archive.read_bytes()).hexdigest()
    archive.with_suffix(".zip.sha256").write_text(
        f"{checksum}  {archive.name}\n", encoding="ascii", newline="\n"
    )
    print(f"{archive}  {checksum}")


if __name__ == "__main__":
    package(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "artifacts/browser")
