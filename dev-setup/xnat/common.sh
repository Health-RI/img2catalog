# Shared by run_xnat.sh and run_xnat_docker.sh; not meant to be run by itself.
#
# run_versions RUNNER v203|v210|all [extra arguments for the fdp command]
#   writes the img2catalog configuration, then for each FDP: seeds its catalog, runs `RUNNER VERSION FDP_URL
#   SPARQL_URL CATALOG [extra arguments]` and checks the result with check_fdp.py. Stops with a FAILED message and a
#   non-zero exit code at the first step that fails. Leaves the environment running.

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
XNAT_URL=http://localhost:8080
XNAT_USER=admin
XNAT_PASS=admin
FDP_USER=albert.einstein@example.com
FDP_PASS=password
# Written by render_config.py, with the UUID of the custom form in XNAT
CONFIG=dev-setup/.state/xnat-config.toml

fail() {
    echo "FAILED: $*" >&2
    exit 1
}

run_versions() {
    local runner="$1" versions
    case "${2:-}" in
        v203 | v210) versions="$2" ;;
        all) versions="v203 v210" ;;
        *) fail "usage: $0 v203|v210|all [extra arguments for the fdp command]" ;;
    esac
    shift 2

    cd "$REPO"
    uv run python dev-setup/xnat/render_config.py ||
        fail "could not write the img2catalog configuration; are XNAT and xnat-populate done?"

    local version fdp_url sparql_url catalog status
    for version in $versions; do
        case "$version" in
            v203) fdp_url=http://localhost:8081 sparql_url=http://localhost:7201/repositories/fdp ;;
            v210) fdp_url=http://localhost:8082 sparql_url=http://localhost:7202/repositories/fdp ;;
        esac

        uv run python dev-setup/fdp/seed/seed_catalogs.py "$version" ||
            fail "could not seed the catalog of FDP $version; is it running?"
        catalog="$(cat "dev-setup/.state/catalog-$version.uri")"

        echo "== img2catalog: XNAT -> FDP $version ($fdp_url)"
        if "$runner" "$version" "$fdp_url" "$sparql_url" "$catalog" "$@"; then
            :
        else
            status=$?
            fail "img2catalog push to FDP $version failed (exit $status); see its output above"
        fi

        echo "== Checks: FDP $version"
        uv run --with pyyaml python dev-setup/xnat/check_fdp.py "$version" ||
            fail "img2catalog ran, but the checks of FDP $version failed"
    done

    echo "OK: pushed to and checked FDP(s): $versions. The environment is still running for a manual check."
}
