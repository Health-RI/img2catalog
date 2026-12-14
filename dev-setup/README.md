# Development setup

Local FAIR Data Points (FDPs 1.19.1, MongoDB 8.0) to test img2catalog against, and a local XNAT 1.9.3.9 to harvest.
img2catalog runs on the host, or as its Docker image in the XNAT setup.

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

The schema tool exits 0 even when it fails; if the FDP has no Health-RI schemas, check
`docker compose -f dev-setup/fdp/compose.yml logs schema-tool-v203`.

## XNAT

XNAT 1.9.3.9 at http://localhost:8080 (login `admin` / `admin`), with test projects that hold metadata only, no imaging
data. Requires Docker, [uv](https://docs.astral.sh/uv/) and bash (Git Bash on Windows).

```sh
docker compose -f dev-setup/xnat/compose.yml up -d --build  # XNAT, test projects, FDPs and schemas
docker compose -f dev-setup/xnat/compose.yml wait xnat-populate  # exits 0 once the test projects are in XNAT
dev-setup/xnat/run_xnat.sh all         # Python version of img2catalog: push to both FDPs and check
dev-setup/xnat/run_xnat_docker.sh all  # Docker image of img2catalog: the same
docker compose -f dev-setup/xnat/compose.yml down -v  # when done: stop and remove all data
```

The first start takes several minutes and needs internet (images, and the shapes for the schema tool). If
`wait xnat-populate` does not exit 0, see `docker compose -f dev-setup/xnat/compose.yml logs xnat-populate`. `v203` or
`v210` instead of `all` pushes to one FDP. Arguments after it go to the `fdp` command. Reruns update the datasets.

### What it does

- `xnat-setup` finishes the first-run setup of XNAT (admin password, data paths); `xnat-populate` registers the Health-RI
  custom form (`ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json`) site-wide for projects, creates the projects of
  `fixtures.yaml` and fills in the form for some of them. Both exit when done.
- The run scripts write `dev-setup/.state/xnat-config.toml` from `img2catalog-test-config.toml`, with the UUID XNAT gave
  the form as `dataset_form_id` (`render_config.py`). Then, for each FDP, they seed its catalog, run img2catalog and
  check the result in its GraphDB (`check_fdp.py`).
- `run_xnat_docker.sh` builds the image from the repository and runs it as the `img2catalog` service of `compose.yml`.
  That container shares the network of `localhost-proxy`, which forwards `localhost:8080`, `:8081`, `:8082`, `:7201` and
  `:7202` to XNAT, the FDPs and GraphDB, so the URLs are the same as on the host.
- A script stops with a `FAILED: ...` message and a non-zero exit code when XNAT or an FDP is not ready, when img2catalog
  fails (e.g. a push to the FDP fails), or when a check fails. It never stops the environment, so you can look at the
  result afterwards.

### Test projects

One project per combination of accessibility, the opt-in keyword `healthdata_catalog`, and the custom form:

| Project | Accessibility | Opt-in keyword | Form | In the FDP |
|---|---|---|---|---|
| `PUB_KW_FORM` | public | yes | yes | yes, with the form values |
| `PUB_KW_NOFORM` | public | yes | no | yes, with the fallback values |
| `PROT_KW_FORM` | protected | yes | yes | yes, with the form values |
| `PROT_KW_NOFORM` | protected | yes | no | yes, with the fallback values |
| `PUB_NOKW_*`, `PROT_NOKW_*` | public, protected | no | yes, no | no |
| `PRIV_*` | private | yes, no | yes, no | no |

`check_fdp.py` checks that the four projects are in the seeded catalog once each and the other eight are not, that the
opt-in keyword was removed (the fallback keyword `img2catalog-fallback` is used when no keyword is left), and that the
identifier, access rights and contact point come from the form (`form-<project>`, `PUBLIC`, `Form contact <project>`)
or from XNAT and the fallbacks of the configuration (the XNAT project URL, `NON_PUBLIC`, `Fallback contact`).

To check by hand: the datasets are in the catalog `img2catalog dev catalog (...)` of each FDP UI, and the projects and their
`Health-RI v2` form in XNAT.

Changes to `fixtures.yaml` other than accessibility or form values need a fresh XNAT: `down -v`, then `up -d`.

If `localhost:8081` or `:8082` is already used by another program (e.g. a container in WSL), the scripts reach that
program instead of the FDP and fail; stop it first.
