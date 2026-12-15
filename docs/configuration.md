# Configuration

`img2catalog` is configured with command-line options, environment variables and a configuration file.

## Configuration file

The configuration file is a TOML file. It holds the values that `img2catalog` cannot read from the source, such as the
publisher, contact point and access rights of the datasets, and settings for the source and the output.

Give the file with `--config` (or `-c`) before the source:

```sh
img2catalog --config config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```

Without `--config`, `img2catalog` uses `~/.img2catalog/config.toml` if it exists, and a default configuration if it does
not.

Start from the example for your source:

| Source | Example |
|---|---|
| XNAT | [`examples/xnat/example-config.toml`](../examples/xnat/example-config.toml) |
| XDS | [`examples/xds/example_config.toml`](../examples/xds/example_config.toml) |
| EGA | [`examples/ega/example_config.toml`](../examples/ega/example_config.toml) |

The main sections are:

| Section | Holds |
|---|---|
| `[img2catalog]` | General settings, e.g. the opt-in and opt-out keywords of [XNAT](xnat.md#include-and-exclude-projects) |
| `[xnat]`, `[xds]` | Settings of that source |
| `[catalog]` | Metadata of the Catalog |
| `[dataset]`, `[dataset.publisher]`, `[dataset.contact_point]`, ... | Metadata of every Dataset |
| `[distribution]` | Metadata of every Distribution (EGA) |
| `[fdp]` | Settings of the FDP output, e.g. `catalog` |

## Environment variables

Use environment variables to keep credentials out of the command line, for example in [Docker](deployment.md).

| Variable | Option it replaces |
|---|---|
| `XNAT_HOST` or `XNATPY_HOST` | `xnat --server` |
| `XNAT_USER` | `xnat --username` |
| `XNAT_PASS` | `xnat --password` |
| `IMG2CATALOG_EGA_API_URL` | `ega --api-url` |
| `IMG2CATALOG_FDP` | `fdp --fdp` |
| `IMG2CATALOG_FDP_USER` | `fdp --username` |
| `IMG2CATALOG_FDP_PASS` | `fdp --password` |
| `IMG2CATALOG_FDP_API_KEY` | `fdp --api-key` |
| `IMG2CATALOG_SPARQL_ENDPOINT` | `fdp --sparql` |
| `IMG2CATALOG_SPARQL_USER` | `fdp --sparql-username` |
| `IMG2CATALOG_SPARQL_PASS` | `fdp --sparql-password` |

Command-line options take precedence over environment variables. Environment variables take precedence over a `.netrc`
login.

## Logging

`img2catalog` writes its log to `img2catalog.log` in the current directory. Set another file with `--logfile` (or `-l`),
and log debugging messages with `--verbose` (or `-v`). Both go before the source:

```sh
img2catalog --verbose --logfile /var/log/img2catalog.log xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```
