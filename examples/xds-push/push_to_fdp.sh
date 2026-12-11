#!/bin/sh
# Pushes an XDS export to an FDP with an API key, and writes a report of the identifiers the FDP gave the datasets.
#
# Usage: IMG2CATALOG_FDP_API_KEY=<key> XDS_FDP=<FDP URL> XDS_CATALOG=<catalog URI> XDS_INPUT=<export.csv> \
#            examples/xds-push/push_to_fdp.sh [extra arguments for the fdp command]
#
# IMG2CATALOG_FDP_API_KEY  API key of the FDP (required)
# XDS_FDP                  URL of the FDP to push to (required)
# XDS_CATALOG              URI of the catalog in the FDP to push the datasets into (required)
# XDS_INPUT                the XDS export (required)
# XDS_SPARQL               SPARQL endpoint of the FDP, to find datasets again on a rerun (optional)
# XDS_CONFIG               default examples/xds-push/config.toml
# XDS_REPORT               default report-<date and time>.csv next to the export; it must not exist yet
# XDS_DRY_RUN=1            only print the command, without the API key
#
# To update the datasets on a rerun instead of creating them again: add the identifiers of the report to the export as
# a column, map that column to 'identifier' in the configuration, and run again with XDS_SPARQL set.
set -eu

REPO="$(cd "$(dirname "$0")/../.." && pwd)"
: "${IMG2CATALOG_FDP_API_KEY:?Set IMG2CATALOG_FDP_API_KEY to the API key of the FDP}"
: "${XDS_FDP:?Set XDS_FDP to the URL of the FDP}"
: "${XDS_CATALOG:?Set XDS_CATALOG to the URI of the catalog in the FDP}"
: "${XDS_INPUT:?Set XDS_INPUT to the XDS export}"
export IMG2CATALOG_FDP_API_KEY

absolute() {
    case "$1" in
        /*) printf '%s\n' "$1" ;;
        *) printf '%s\n' "$PWD/$1" ;;
    esac
}

INPUT="$(absolute "$XDS_INPUT")"
CONFIG="$(absolute "${XDS_CONFIG:-$REPO/examples/xds-push/config.toml}")"
REPORT="$(absolute "${XDS_REPORT:-$(dirname "$INPUT")/report-$(date +%Y%m%d-%H%M%S).csv}")"

if [ -e "$REPORT" ]; then
    echo "The report file $REPORT already exists; set XDS_REPORT to another path, or remove it" >&2
    exit 1
fi

set -- "$@" --identifier-from-fdp
if [ -n "${XDS_SPARQL:-}" ]; then
    set -- "$@" -s "$XDS_SPARQL"
fi

cd "$REPO"
if [ "${XDS_DRY_RUN:-}" = 1 ]; then
    echo uv run img2catalog -c "$CONFIG" xds --input "$INPUT" map-xds fdp -f "$XDS_FDP" -c "$XDS_CATALOG" --report "$REPORT" "$@"
    exit 0
fi
echo "Pushing to $XDS_FDP; writing the report to $REPORT"
exec uv run img2catalog -c "$CONFIG" xds --input "$INPUT" map-xds fdp \
    -f "$XDS_FDP" -c "$XDS_CATALOG" --report "$REPORT" "$@"
