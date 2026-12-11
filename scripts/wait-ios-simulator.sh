#!/usr/bin/env bash
# simctl bootstatus can finish while first-boot services still saturate the runner (#1606).
# Load averages can also stay high after that burst. Accept 30 seconds of spare CPU then.
set -euo pipefail
export LC_ALL=C
cores=$(sysctl -n hw.ncpu)
quiet=0
start=$SECONDS
while (( SECONDS - start < 600 )); do
    load=$(sysctl -n vm.loadavg | awk '{print $2}')
    if awk -v load="$load" -v cores="$cores" 'BEGIN { exit !(load < cores) }'; then
        break
    fi
    # The first sample covers time since boot. Only the second covers the last ten seconds.
    sample=$SECONDS
    if top -l 2 -s 10 -n 0 | awk '
        /^CPU usage:/ { count++; idle = $(NF-1) }
        END { exit !(count == 2 && idle ~ /^[0-9]+([.][0-9]+)?%$/ && idle+0 >= 50) }
    '; then
        quiet=$((quiet + 1))
        if (( quiet == 3 )); then
            break
        fi
    else
        quiet=0
        # A failed probe must not busy-loop on a starved runner.
        if (( SECONDS == sample )); then sleep 10; fi
    fi
done
echo "Waited $((SECONDS - start)) s for the machine to settle: load $load on $cores cores, $quiet quiet samples"
