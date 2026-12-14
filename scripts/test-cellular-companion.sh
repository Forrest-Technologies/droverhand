#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
classes=$(mktemp -d)
trap 'rm -rf "$classes"' EXIT
javac --release 11 -d "$classes" src/Drover.Companion/Cellular/{AccountSelection,CallbackSetup,CallOwnership,CallRedirect,ShellIdentity,Uplink,VoiceSim}.java tests/CompanionCellular/CellularChecks.java
java -cp "$classes" com.forresttechnologies.drover.companion.cellular.CellularChecks
