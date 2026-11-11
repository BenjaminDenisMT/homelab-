#!/usr/bin/env bash
# rtl_watchdog.sh – restart rtl_tcp when the RTL-SDR dongle is wedged.
# rtl_tcp never exits on USB errors, so systemd's Restart=always can't help.
# Triggers (restarting rtl_tcp also restarts rtlamr via Requires=):
#   1. rtl_tcp logged "failed with -4" (dead USB handle) in the last 3 min
#   2. no "Consumption:" line from rtlamr for STALE_MIN minutes
# Skips if rtl_tcp (re)started less than GRACE_SEC ago, to avoid restart loops.
# Run as root by rtl-watchdog.timer (needs systemctl restart).

set -u
STALE_MIN="${STALE_MIN:-45}"
GRACE_SEC="${GRACE_SEC:-300}"

started="$(systemctl show rtl_tcp -p ActiveEnterTimestampMonotonic --value)"
uptime_us="$(awk '{printf "%d", $1*1000000}' /proc/uptime)"
if [ -n "${started}" ] && [ "${started}" -gt 0 ] && \
   [ $(( (uptime_us - started) / 1000000 )) -lt "${GRACE_SEC}" ]; then
    exit 0
fi

reason=""
if journalctl -u rtl_tcp --since "-3min" --no-pager 2>/dev/null | grep -q "failed with -4"; then
    reason="rtl_tcp reporting USB errors (-4)"
elif ! journalctl -u rtlamr --since "-${STALE_MIN}min" --no-pager 2>/dev/null | grep -q "Consumption:"; then
    reason="no gas reading for ${STALE_MIN} min"
fi

if [ -n "${reason}" ]; then
    echo "rtl_watchdog: ${reason} – restarting rtl_tcp"
    systemctl restart rtl_tcp
fi
