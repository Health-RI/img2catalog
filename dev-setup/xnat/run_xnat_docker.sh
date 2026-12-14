#!/usr/bin/env bash
# Runs the Docker image of img2catalog, built from this repository, as the img2catalog service of compose.yml: harvests
# the test XNAT and pushes to a dev FDP, into the catalog seeded for it, and checks the result.
# Usage: dev-setup/xnat/run_xnat_docker.sh v203|v210|all [extra arguments for the fdp command]
# Start the environment first: docker compose -f dev-setup/xnat/compose.yml up -d
set -euo pipefail

# shellcheck source=dev-setup/xnat/common.sh
source "$(dirname "$0")/common.sh"

# Git Bash would otherwise turn the container paths below into Windows paths
export MSYS_NO_PATHCONV=1
COMPOSE=(docker compose -f dev-setup/xnat/compose.yml --profile img2catalog)

run_docker() {
    local version="$1" fdp_url="$2" sparql_url="$3" catalog="$4"
    shift 4
    # dev-setup/.state/ is mounted on /state
    "${COMPOSE[@]}" run --rm img2catalog -c "/state/$(basename "$CONFIG")" \
        xnat --server "$XNAT_URL" -u "$XNAT_USER" -p "$XNAT_PASS" map-xnat-hriv2 \
        fdp -f "$fdp_url" -u "$FDP_USER" -p "$FDP_PASS" -s "$sparql_url" -c "$catalog" "$@"
}

cd "$REPO"
"${COMPOSE[@]}" build img2catalog || fail "could not build the img2catalog image"
run_versions run_docker "$@"
