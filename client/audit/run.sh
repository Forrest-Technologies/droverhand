#!/bin/bash
# Reproduce the PR 1858 npm license-blocker audit.
# Does not install packages, rebuild Metro, change policy, or grant a license approval.
set -euo pipefail
audit_root=$(cd "$(dirname "$0")" && pwd)
python3 "$audit_root/check.py" "$@"
python3 "$audit_root/test_check.py"
