#!/bin/sh
# Pushes an XDS export from the host to a dev FDP, into the catalog seeded for it.
# Usage: dev-setup/xds/run_xds-fdp_identifier.sh v203|v210 [extra arguments for the fdp command]
# Override the export and configuration with XDS_INPUT and XDS_CONFIG.
# Writes a report of the pushed datasets (title, source_identifier, identifier, status, fdp_uri, error) with --report
# to dev-setup/.state/report-<version>-<date and time>-<process id>.csv; override the path with XDS_REPORT (it must
# not exist yet). Relative paths in XDS_INPUT, XDS_CONFIG and XDS_REPORT are relative to the current directory.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
VERSION="${1:-}"

case "$VERSION" in
    v203) FDP_URL=http://localhost:8081; SPARQL_URL=http://localhost:7201/repositories/fdp ;;
    v210) FDP_URL=http://localhost:8082; SPARQL_URL=http://localhost:7202/repositories/fdp ;;
    *) echo "Usage: $0 v203|v210 [extra arguments for the fdp command]" >&2; exit 1 ;;
esac
shift

# Relative paths are made absolute before changing to the repository
absolute() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *) printf '%s\n' "$PWD/$1" ;;
    esac
}

CONFIG="$(absolute "${XDS_CONFIG:-$REPO/examples/xds/example_config.toml}")"
INPUT="$(absolute "${XDS_INPUT:-$REPO/examples/xds/input_example.csv}")"
REPORT="$(absolute "${XDS_REPORT:-$REPO/dev-setup/.state/report-$VERSION-$(date +%Y%m%d-%H%M%S)-$$.csv}")"
# img2catalog refuses an existing report as well, but only after the catalogs are seeded
if [ -e "$REPORT" ]; then
    echo "The report file $REPORT already exists; set XDS_REPORT to another path, or remove it" >&2
    exit 1
fi

cd "$REPO"
uv run python dev-setup/fdp/seed/seed_catalogs.py "$VERSION"
CATALOG="$(cat "dev-setup/.state/catalog-$VERSION.uri")"
echo "Writing the report of the push to $REPORT"

exec uv run img2catalog -c "$CONFIG" xds --input "$INPUT" map-xds fdp --identifier-from-fdp \
    -f "$FDP_URL" -u albert.einstein@example.com -p password -s "$SPARQL_URL" -c "$CATALOG" --report "$REPORT" "$@"
