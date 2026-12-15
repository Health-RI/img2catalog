# img2catalog

![Python Version from PEP 621 TOML](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2FHealth-RI%2Fimg2catalog%2Fmain%2Fpyproject.toml)
![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/Health-RI/img2catalog/python-test-package.yml)
![Codecov](https://img.shields.io/codecov/c/github/Health-RI/img2catalog)

`img2catalog` harvests metadata from research data repositories, maps it to the
[Health-RI Core v2 metadata model](https://github.com/Health-RI/health-ri-metadata/tree/v2.0.0) (based on DCAT-AP v3
and Health-DCAT AP), and writes it to an RDF file or pushes it to a [FAIR Data Point (FDP)](https://www.fairdatapoint.org/).

| Source | What it reads                                         | Guide |
|---|-------------------------------------------------------|---|
| XNAT | The projects on an XNAT server                        | [docs/xnat.md](docs/xnat.md) |
| XDS | A CSV export, one dataset per row                     | [docs/xds.md](docs/xds.md) |
| EGA | Datasets from the European Genome-phenome Archive API | [docs/ega.md](docs/ega.md) |

| Output | What it does | Guide |
|---|---|---|
| `rdf` | Writes RDF to the terminal or a file | [docs/rdf.md](docs/rdf.md) |
| `fdp` | Pushes Catalogs, Datasets and Distributions to an FDP, and updates them on a rerun (given a SPARQL endpoint) | [docs/fdp.md](docs/fdp.md) |

## Installation

Install with pip (Python 3.8.1 or higher):

```sh
pip install img2catalog
```

Or pull the Docker image:

```sh
docker pull ghcr.io/health-ri/img2catalog:{VERSION}
```

## Quick start

A command has three parts: a source, a mapping and an output. This command reads the public and protected projects of an
XNAT server (see [Include and exclude projects](docs/xnat.md#include-and-exclude-projects) to choose which), maps them
to the Health-RI model and prints the result as RDF (Turtle):

```sh
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```

To push the result to an FDP instead, replace `rdf` with the `fdp` output:

```sh
img2catalog --config config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 \
  fdp --fdp https://fdp.example.com -u "<username>" -p "<password>" \
  -s https://sparql.example.com/repositories/fdp
```

This is an example: replace the values between `<>` and the URLs with your own, and `config.toml` with your own
configuration file (for XNAT, based on [`examples/xnat/example-config.toml`](examples/xnat/example-config.toml)). To keep
credentials out of the command line, use [environment variables](docs/configuration.md#environment-variables) or an
[API key](docs/fdp.md#log-in).

Run `img2catalog --help`, or `--help` after any part of the command (e.g. `img2catalog xnat --help`), to see all
options.

## Documentation

Start with the guide for your source, then the guide for your output.

- Sources: [XNAT](docs/xnat.md), [XDS](docs/xds.md), [EGA](docs/ega.md)
- Outputs: [RDF](docs/rdf.md), [FAIR Data Point](docs/fdp.md)
- [Configuration](docs/configuration.md): the configuration file, environment variables and logging
- [Deployment](docs/deployment.md): running `img2catalog` in Docker and on a schedule

Example configuration files for each source are in [`examples/`](examples/).

## Get help

Report a bug or ask a question in [GitHub Issues](https://github.com/Health-RI/img2catalog/issues). `img2catalog` is
maintained by [Health-RI](https://www.health-ri.nl/).

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) to set up a development environment and run the
tests. Changes are listed in the [CHANGELOG](CHANGELOG.md).

## License

MIT. See [LICENSE.md](LICENSE.md).

## Funding

![Emblem co-funded by the European Union](/ext/EN_Co-fundedbytheEU_RGB_POS.png)

This project is co-funded by the European Union under Grant Agreement 101100633. Views and opinions
expressed are however those of the author(s) only and do not necessarily reflect those of the
European Union or the European Commission. Neither the European Union nor the granting authority can
be held responsible for them.
