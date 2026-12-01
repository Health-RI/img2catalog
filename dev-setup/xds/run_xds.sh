#!/bin/sh
# Pushes the XDS export to the FDP in IMG2CATALOG_FDP, into the catalog seeded for it.
# Extra arguments are passed on to the fdp command, e.g. --help.
set -eu

CONFIG="${XDS_CONFIG:-/xds/example_config.toml}"
INPUT="${XDS_INPUT:-/xds/input_example.csv}"

if [ ! -s "$CATALOG_FILE" ]; then
    echo "ERROR: no seeded catalog in $CATALOG_FILE; run 'docker compose up' first" >&2
    exit 1
fi
CATALOG="$(cat "$CATALOG_FILE")"

exec img2catalog -l /tmp/img2catalog.log -c "$CONFIG" xds --input "$INPUT" map-xds fdp -c "$CATALOG" "$@"
