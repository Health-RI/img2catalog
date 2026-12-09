# Development setup

Local FAIR Data Points (FDPs 1.19.1, MongoDB 8.0) to test img2catalog against. img2catalog runs on the host; use
Python 3.11 or higher there to test with fairclient v2.0.0.

| FDP | Health-RI model | UI | GraphDB |
|---|---|---|---|
| `fdp-v203` | v2.0.3 | http://localhost:8081 | http://localhost:7201 |
| `fdp-v210` | v2.1.0 | http://localhost:8082 | http://localhost:7202 |

Login: `albert.einstein@example.com` / `password`.

- `fdp/`: the FDPs, shared by the setups of the inputs. They mint URIs on `http://localhost:8081` and `:8082`, so
  img2catalog runs on the host. The schema tool loads the shapes from GitHub (`inputDir` in `properties-*.yaml`), so the
  first start needs internet. The v2.0.3 FDP shows schema version 2.0.0, as set in its upstream Properties.yaml.
  `seed/seed_catalogs.py` creates a catalog per FDP when needed and records its URI in `dev-setup/.state/`.
- `xds/`: `run_xds.sh` pushes an XDS export from the host with `uv run img2catalog`, into the seeded catalog.

A setup for another input (e.g. `xnat/`) adds its own services in its own folder; the FDPs stay in `fdp/`.

## XDS

```sh
docker compose -f dev-setup/fdp/compose.yml up -d   # FDPs and schemas
dev-setup/xds/run_xds.sh v203                       # push to the v2.0.3 FDP
dev-setup/xds/run_xds.sh v210                       # push to the v2.1.0 FDP
docker compose -f dev-setup/fdp/compose.yml down -v # stop and remove all data
```

By default this pushes `examples/xds/input_example.csv` with `examples/xds/example_config.toml`; set `XDS_INPUT` and
`XDS_CONFIG` to use others. Arguments after the version go to the `fdp` command. Reruns update the datasets.

Each run writes a report of the pushed datasets with `--report`, with their title, source identifier, identifier in the
FDP, status, URL and error, to `dev-setup/.state/report-<version>-<date and time>-<process id>.csv`. Set `XDS_REPORT`
to write it elsewhere; the file must not exist yet. Relative paths in `XDS_INPUT`, `XDS_CONFIG` and `XDS_REPORT` are
relative to the directory you run the script from. See the README of the repository for the columns.

The schema tool exits 0 even when it fails; if the FDP has no Health-RI schemas, check
`docker compose -f dev-setup/fdp/compose.yml logs schema-tool-v203`.
