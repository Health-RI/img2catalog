#!/bin/sh
# Pushes an XDS export from the host to a dev FDP, into the catalog seeded for it.
# Usage: dev-setup/xds/run_xds.sh v203|v210 [extra arguments for the fdp command]
# Override the export and configuration with XDS_INPUT and XDS_CONFIG.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
VERSION="${1:-}"

case "$VERSION" in
    v203) FDP_URL=http://localhost:8081; SPARQL_URL=http://localhost:7201/repositories/fdp ;;
    v210) FDP_URL=http://localhost:8082; SPARQL_URL=http://localhost:7202/repositories/fdp ;;
    *) echo "Usage: $0 v203|v210 [extra arguments for the fdp command]" >&2; exit 1 ;;
esac
shift

CONFIG="${XDS_CONFIG:-$REPO/examples/xds/example_config.toml}"
INPUT="${XDS_INPUT:-$REPO/examples/xds/input_example.csv}"

cd "$REPO"
uv run python dev-setup/fdp/seed/seed_catalogs.py "$VERSION"
CATALOG="$(cat "dev-setup/.state/catalog-$VERSION.uri")"

IMG2CATALOG_FDP_PASS=password exec uv run img2catalog -c "$CONFIG" xds --input "$INPUT" map-xds fdp --identifier-from-fdp \
    -f "$FDP_URL" -u albert.einstein@example.com -s "$SPARQL_URL" -c "$CATALOG" "$@"
