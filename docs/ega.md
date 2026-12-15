# EGA

The `ega` source reads datasets from the metadata API of the [European Genome-phenome Archive (EGA)](https://ega-archive.org/).
The `map-ega-hriv2` mapping turns each EGA dataset into a Dataset, with one Distribution per file format.

## Quick start

```sh
img2catalog -c examples/ega/example_config.toml ega -a EGAD00000000001 -a EGAD00000000002 map-ega-hriv2 rdf
```

Push to a FAIR Data Point, with the SPARQL endpoint so that a rerun updates the datasets:

```sh
img2catalog -c examples/ega/example_config.toml ega -a EGAD00000000001 -a EGAD00000000002 \
  map-ega-hriv2 fdp -f https://fdp-test.healthdata.nl/ -u "<username>" -p "<password>" \
  -s https://sparql-test.healthdata.nl/repositories/fdp --sparql-username "<sparql-username>" \
  --sparql-password "<sparql-password>"
```

See [FAIR Data Point](fdp.md) for the options after `fdp`.

## Options

| Option | Environment variable | Description |
|---|---|---|
| `-a`, `--dataset-id` | | EGA dataset ID, e.g. `EGAD00001005083`. Repeat it for more datasets |
| `--api-url` | `IMG2CATALOG_EGA_API_URL` | Base URL of the EGA metadata API. Default: `https://metadata.ega-archive.org` |

## Configuration

Base your configuration on [`examples/ega/example_config.toml`](../examples/ega/example_config.toml):

- `[dataset]`, `[dataset.publisher]`, `[dataset.contact_point]`: metadata of every Dataset. The contact point email is the
  fallback for datasets without a DAC main contact email in EGA.
- `[distribution]`: metadata of every Distribution, e.g. license and language.
- `[catalog]` (optional): the Catalog that groups the datasets. Without it, no Catalog is created, and to push to an FDP
  you give an existing catalog with `-c`.

## What is mapped

| EGA | Health-RI model |
|---|---|
| The `[catalog]` configuration, if present | One Catalog |
| Each EGA dataset | One Dataset, with the EGA archive URL as identifier (e.g. `https://ega-archive.org/datasets/EGAD00001005083`) |
| Each file format of a dataset | One Distribution |

## Skipped datasets

`img2catalog` does not write incomplete metadata over a dataset that is already in the FDP:

- A dataset that cannot be fetched completely, or cannot be mapped, is skipped with a warning. The other datasets are
  still written or pushed, after which the run exits with an error that lists the skipped datasets.
- When EGA answers Not Found for the DACs, files or studies of a dataset, the dataset gets none of them. This is logged
  as a warning, as it would also be the result of EGA no longer serving them.
