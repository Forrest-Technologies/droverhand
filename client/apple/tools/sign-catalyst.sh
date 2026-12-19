#!/bin/bash
# Later macos-finalize signer for the Catalyst candidate. This change never runs it.
# Signs inside out with hardened runtime. Does not notarize, staple, or upload.
set -euo pipefail
apple_root=$(cd "$(dirname "$0")/.." && pwd)

app=${1:-}
entitlements=${2:-}
identity=${3:-}
if [[ -z $app || -z $entitlements || -z $identity ]]; then
  echo "Usage: sign-catalyst.sh <DroverHand.app> <Catalyst.entitlements> <identity>" >&2
  exit 1
fi
if [[ $identity == "-" ]]; then
  echo "Catalyst distribution signing requires a Developer ID identity." >&2
  exit 1
fi
if [[ ! -d $app || ! -f $entitlements ]]; then
  echo "Missing Catalyst app or entitlements." >&2
  exit 1
fi

prefix=${DROVER_MAC_APP_ID_PREFIX:?Set the verified Mac App ID prefix before signing}
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
python3 -c '
import plistlib
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from catalyst_release import FORBIDDEN_ENTITLEMENTS, MAC_IDENTITY, inspect_layout, load_plist, planned_entitlements, signing_entitlements
app = Path(sys.argv[2])
entitlements = Path(sys.argv[3])
info = load_plist(inspect_layout(app)["info"])
if info.get("CFBundleIdentifier") != MAC_IDENTITY:
    raise SystemExit(f"Catalyst signer requires {MAC_IDENTITY}")
planned = load_plist(entitlements)
if planned != planned_entitlements():
    raise SystemExit("Catalyst signer requires the planned Catalyst.entitlements")
for key in FORBIDDEN_ENTITLEMENTS:
    if key in planned:
        raise SystemExit(f"Catalyst signer refuses {key}")
Path(sys.argv[5]).write_bytes(plistlib.dumps(signing_entitlements(sys.argv[4])))
' "$apple_root/tools" "$app" "$entitlements" "$prefix" "$scratch/resolved.plist"
entitlements="$scratch/resolved.plist"

sign=(--force --options runtime --timestamp --sign "$identity")
frameworks="$app/Contents/Frameworks"
executable="$app/Contents/MacOS/DroverHand"

# Nested Mach-O files first, deepest path first. Then each framework bundle.
while IFS= read -r macho; do
  codesign "${sign[@]}" "$macho"
done < <(python3 -c '
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from catalyst_release import nested_macho_files
for path in nested_macho_files(Path(sys.argv[2])):
    print(path)
' "$apple_root/tools" "$frameworks")

for framework in "$frameworks"/*.framework; do
  codesign "${sign[@]}" "$framework"
done

codesign "${sign[@]}" --entitlements "$entitlements" "$executable"
codesign "${sign[@]}" --entitlements "$entitlements" "$app"
codesign --verify --deep --strict --verbose=2 "$app"

python3 -c '
import plistlib, subprocess, sys
from pathlib import Path
app = Path(sys.argv[1])
result = subprocess.run(["codesign", "-d", "--entitlements", ":-", str(app)], capture_output=True, check=False)
if result.returncode != 0 or not result.stdout.strip():
    raise SystemExit("Signed Catalyst app is missing entitlements")
signed = plistlib.loads(result.stdout)
expected = plistlib.loads(Path(sys.argv[2]).read_bytes())
if signed.get("keychain-access-groups") != expected["keychain-access-groups"]:
    raise SystemExit("Signed Catalyst Keychain group mismatch")
if signed.get("com.apple.security.device.audio-input") is not True:
    raise SystemExit("Signed Catalyst app must keep microphone input")
if "com.apple.security.cs.allow-jit" in signed:
    raise SystemExit("Signed Catalyst app must not carry allow-jit")
' "$app" "$entitlements"
