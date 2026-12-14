#!/usr/bin/env bash
# Runs the Python version of img2catalog from the host: harvests the test XNAT and pushes to a dev FDP, into the catalog
# seeded for it, and checks the result.
# Usage: dev-setup/xnat/run_xnat.sh v203|v210|all [extra arguments for the fdp command]
# Start the environment first: docker compose -f dev-setup/xnat/compose.yml up -d
set -euo pipefail

# shellcheck source=dev-setup/xnat/common.sh
source "$(dirname "$0")/common.sh"

run_python() {
    local version="$1" fdp_url="$2" sparql_url="$3" catalog="$4"
    shift 4
    uv run img2catalog -c "$CONFIG" xnat --server "$XNAT_URL" -u "$XNAT_USER" -p "$XNAT_PASS" map-xnat-hriv2 \
        fdp -f "$fdp_url" -u "$FDP_USER" -p "$FDP_PASS" -s "$sparql_url" -c "$catalog" "$@"
}

run_versions run_python "$@"
