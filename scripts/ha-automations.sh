#!/usr/bin/env bash
# ha-automations.sh – keep Home Assistant automations in sync with this repo.
# The repo copy (config/homeassistant/automations.yaml) is the source of truth.
#
# Usage:  ./scripts/ha-automations.sh <diff|push|pull> [pi-host]
#   diff  show differences between the repo and the live file on the Pi
#   push  back up the live file, upload the repo copy, validate config, reload automations
#   pull  overwrite the repo copy with the live file (after editing in the HA UI)
#
# push needs HA_TOKEN (Long-Lived Access Token) in the env or in .env.

set -euo pipefail

CMD="${1:-}"
PI_HOST="${2:-ben@192.168.1.23}"
LOCAL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOCAL_FILE="${LOCAL_DIR}/config/homeassistant/automations.yaml"
REMOTE_FILE="/home/ben/homeassistant/automations.yaml"

if [ -z "${HA_TOKEN:-}" ] && [ -f "${LOCAL_DIR}/.env" ]; then
    HA_TOKEN="$(grep -E '^HA_TOKEN=' "${LOCAL_DIR}/.env" | cut -d= -f2- | tr -d '"'"'" || true)"
fi
if [ -z "${HA_URL:-}" ] && [ -f "${LOCAL_DIR}/.env" ]; then
    HA_URL="$(grep -E '^HA_BASE_URL=' "${LOCAL_DIR}/.env" | cut -d= -f2- | tr -d '"'"'" || true)"
fi
HA_URL="${HA_URL:-http://192.168.1.23:8123}"

remote_diff() {
    ssh "${PI_HOST}" "cat ${REMOTE_FILE}" | diff -u --label "pi:${REMOTE_FILE}" --label "repo" - "${LOCAL_FILE}"
}

ha_api() {  # ha_api <path> → POST, prints body
    curl -fsS -X POST -H "Authorization: Bearer ${HA_TOKEN}" \
         -H "Content-Type: application/json" "${HA_URL}/api/$1"
}

case "${CMD}" in
    diff)
        if remote_diff; then echo "✓ In sync"; fi
        ;;
    pull)
        scp -q "${PI_HOST}:${REMOTE_FILE}" "${LOCAL_FILE}"
        echo "✓ Pulled live automations into config/homeassistant/automations.yaml — review with git diff"
        ;;
    push)
        [ -n "${HA_TOKEN:-}" ] || { echo "✗ HA_TOKEN not set (env or .env)"; exit 1; }
        python3 -c "import sys,yaml; yaml.safe_load(open(sys.argv[1]))" "${LOCAL_FILE}" \
            || { echo "✗ ${LOCAL_FILE} is not valid YAML"; exit 1; }
        if remote_diff >/dev/null; then echo "✓ Already in sync, nothing to push"; exit 0; fi
        echo "▶ Changes to push:"; remote_diff || true

        ts="$(date +%Y%m%d-%H%M%S)"
        ssh "${PI_HOST}" "cp -p ${REMOTE_FILE} ${REMOTE_FILE}.bak-${ts}"
        scp -q "${LOCAL_FILE}" "${PI_HOST}:${REMOTE_FILE}"
        echo "✓ Uploaded (backup: ${REMOTE_FILE}.bak-${ts})"

        result="$(ha_api config/core/check_config)"
        if ! grep -q '"result": *"valid"' <<<"${result}"; then
            echo "✗ HA config check failed — restoring backup"; echo "${result}"
            ssh "${PI_HOST}" "cp -p ${REMOTE_FILE}.bak-${ts} ${REMOTE_FILE}"
            exit 1
        fi
        ha_api services/automation/reload >/dev/null
        echo "✓ Config valid, automations reloaded"
        ;;
    *)
        sed -n '2,10p' "$0"; exit 1
        ;;
esac
