# Development setup

Local FAIR Data Points (FDPs) to test img2catalog against.

| FDP | Health-RI model | UI | GraphDB |
|---|---|---|---|
| `fdp-v203.test` | v2.0.3 | http://localhost:8081 | http://localhost:7201 |
| `fdp-v210.test` | v2.1.0 | http://localhost:8082 | http://localhost:7202 |

Login: `albert.einstein@example.com` / `password`.

- `fdp/`: the FDPs, shared by the setups of the inputs. The schema tool loads the shapes from GitHub (`inputDir` in
  `properties-*.yaml`), so the first start needs internet. `seed-catalogs` creates one catalog per FDP and stores its URI
  in the `fdp-seed` volume. The v2.0.3 FDP shows schema version 2.0.0, as set in its upstream Properties.yaml.
- `xds/`: pushes `examples/xds/input_example.csv` with `examples/xds/example_config.toml`, using the checked-out code.

A setup for another input (e.g. `xnat/`) gets its own `compose.yml` that includes `../fdp/compose.yml`.

## XDS

```sh
docker compose -f dev-setup/xds/compose.yml up -d --build    # FDPs, schemas, seeded catalogs
docker compose -f dev-setup/xds/compose.yml run --rm xds-v203 # push to the v2.0.3 FDP
docker compose -f dev-setup/xds/compose.yml run --rm xds-v210 # push to the v2.1.0 FDP
docker compose -f dev-setup/xds/compose.yml down -v           # stop and remove all data
```

Rebuild after code changes with `docker compose -f dev-setup/xds/compose.yml build`. Use another export or
configuration by mounting it into the container and setting `XDS_INPUT` / `XDS_CONFIG`.

The schema tool exits 0 even when it fails; if the FDP has no Health-RI schemas, check
`docker compose -f dev-setup/xds/compose.yml logs schema-tool-v203`.
