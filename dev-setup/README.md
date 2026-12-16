# Development setup

Local FAIR Data Points (FDPs 1.19.1, MongoDB 8.0) to test img2catalog against, and a local XNAT 1.9.3.9 to harvest.
img2catalog runs on the host.

| FDP | Health-RI model | UI | GraphDB |
|---|---|---|---|
| `fdp-v203` | v2.0.3 | http://localhost:8081 | http://localhost:7201 |
| `fdp-v210` | v2.1.0 | http://localhost:8082 | http://localhost:7202 |

Login: `albert.einstein@example.com` / `password`.

- `fdp/`: the FDPs, shared by the setups of the inputs. They mint URIs on `http://localhost:8081` and `:8082`, so
  img2catalog has to reach them there. The schema tool loads the shapes from GitHub (`inputDir` in `properties-*.yaml`), so the
  first start needs internet. The v2.0.3 FDP shows schema version 2.0.0, as set in its upstream Properties.yaml.
  `seed/seed_catalogs.py` creates a catalog per FDP when needed and records its URI in `dev-setup/.state/`.
- `xds/`: `run_xds.sh` pushes an XDS export from the host with `uv run img2catalog`, into the seeded catalog.
- `xnat/`: an XNAT with test projects. Its `compose.yml` includes `fdp/compose.yml`, so XNAT and the FDPs start together.

A setup for another input adds its own services in its own folder; the FDPs stay in `fdp/`.
These setups are for manual runs on a developer machine; CI does not run them.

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

## XNAT

XNAT 1.9.3.9 at http://localhost:8080 (login `admin` / `admin`), with test projects that hold metadata only, no imaging
data. Requires Docker.

```sh
docker compose -f dev-setup/xnat/compose.yml up -d --build      # XNAT, test projects, FDPs and schemas
docker compose -f dev-setup/xnat/compose.yml wait xnat-populate # exits 0 once the test projects are in XNAT
docker compose -f dev-setup/xnat/compose.yml down -v            # when done: stop and remove all data
```

The first start takes several minutes and needs internet (images, and the shapes for the schema tool). If
`wait xnat-populate` does not exit 0, see `docker compose -f dev-setup/xnat/compose.yml logs xnat-populate`.

`xnat-setup` finishes the first-run setup of XNAT (admin password, data paths). `xnat-populate` registers the Health-RI
custom form (`ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json`) site-wide for projects, creates the users and
projects of `setup/fixtures.yaml` and fills in the form for some of them. Both exit when done. To use the form in
img2catalog, set `dataset_form_id` in `[xnat]` of your configuration to the UUID XNAT gave it (Administer > Custom
Forms).

The setup is based on the
[test environment of XNAT-Maintenance-Monitoring-scripts](https://github.com/Health-RI/XNAT-Maintenance-Monitoring-scripts/tree/main/test-environment):
`setup/bootstrap.py`, `setup/wait_for_api.py` and `nginx.conf` are copied unchanged, and its users and projects are in
`setup/fixtures.yaml`. All users share the password `TestPassword123!`.

### Test projects

With `optin = "healthdata_catalog"`, img2catalog harvests:

| Project | Accessibility | Opt-in keyword | Form | Harvested |
|---|---|---|---|---|
| `TESTPROJ01`–`04` | public | yes | no | yes; non-ASCII characters and a multi-part surname in `04` |
| `TESTPROJ05` | public | yes | no | no: it has no PI, which img2catalog rejects |
| `PUB_KW_FORM` | public | yes | yes | yes, with the form values |
| `PUB_KW_NOFORM` | public | yes | no | yes, with the fallback values |
| `PROT_KW_FORM` | protected | yes | yes | yes, with the form values |
| `PROT_KW_NOFORM` | protected | yes | no | yes, with the fallback values |
| `PUB_NOKW_*`, `PROT_NOKW_*` | public, protected | no | yes, no | no |
| `PRIV_*` | private | yes, no | yes, no | no |

Changes to `setup/fixtures.yaml` other than accessibility or form values need a fresh XNAT: `down -v`, then `up -d`.
