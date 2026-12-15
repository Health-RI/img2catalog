# Deployment

This guide is for running `img2catalog` for the long term, e.g. to keep an FDP up to date with an XNAT server. For a
one-time run, [installing with pip](../README.md#installation) is enough.

## Docker

A pre-built image is available on GitHub Container Registry:

```sh
docker pull ghcr.io/health-ri/img2catalog:{VERSION}
```

Pass the `img2catalog` arguments after the image name. Mount your configuration file into the container, and give
credentials as [environment variables](configuration.md#environment-variables):

```sh
docker run \
  -v "/path/to/config.toml:/config.toml:ro" \
  -e IMG2CATALOG_FDP_USER="<username>" \
  -e IMG2CATALOG_FDP_PASS="<password>" \
  ghcr.io/health-ri/img2catalog:{VERSION} \
  --config /config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 \
  fdp --fdp https://fdp.example.com -c https://fdp.example.com/catalog/my-catalog
```

## Run on a schedule

Set `CRON_SCHEDULE` to a [cron expression](https://en.wikipedia.org/wiki/Cron). The container then keeps running and
runs `img2catalog` with the same arguments on that schedule. This example runs every night at 02:00:

```sh
docker run -d \
  -e CRON_SCHEDULE="0 2 * * *" \
  -v "/path/to/config.toml:/config.toml:ro" \
  -e IMG2CATALOG_FDP_USER="<username>" \
  -e IMG2CATALOG_FDP_PASS="<password>" \
  -e IMG2CATALOG_SPARQL_ENDPOINT="https://sparql.example.com/repositories/fdp" \
  ghcr.io/health-ri/img2catalog:{VERSION} \
  --config /config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 \
  fdp --fdp https://fdp.example.com -c https://fdp.example.com/catalog/my-catalog
```

For scheduled pushes to an FDP:

- Give the SPARQL endpoint, so that each run updates the records in the FDP instead of adding them again. See
  [Update the FDP by rerunning](fdp.md#update-the-fdp-by-rerunning) for input specific considerations.
- Give the same catalog with `-c` on every run.
- Check the container log (`docker logs`). A run that could not push all records ends with an error that lists them and
  exits with code 1; see [Errors](fdp.md#errors). In scheduled mode the container keeps running after a failed run.
