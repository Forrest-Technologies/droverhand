#!/usr/bin/env bash
# Exercise the macOS readiness probe without booting a simulator.
set -euo pipefail
cd "$(dirname "$0")"

sysctl() {
    if [[ $2 == hw.ncpu ]]; then echo 3; else echo "{ $load_average 12 9 }"; fi
}

top() {
    echo 'CPU usage: 1% user, 1% sys, 98% idle'
    read -r idle || exit 1
    echo "CPU usage: 20% user, 10% sys, $idle idle"
}

sleep() { SECONDS=$((SECONDS + $1)); }

probe() (
    load_average=$1
    source ./wait-ios-simulator.sh
    # A premature exit leaves unread samples.
    if read -r leftover; then exit 1; fi
    [[ $quiet == "$2" ]]
)

probe 2 0 </dev/null
probe 25 3 <<'SAMPLES'
80%
90%
49.9%
70%
unknown
50.0%
65%
80%
SAMPLES
# A broken probe still reaches the original deadline and lets the actual checks run.
probe 25 0 </dev/null
