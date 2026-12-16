# EGA

The `ega` source reads datasets from the metadata API of the [European Genome-phenome Archive (EGA)](https://ega-archive.org/).
The `map-ega-hriv2` mapping turns each EGA dataset into a Dataset, with one Distribution per file type and
compression (e.g. `TXT`, or `TXT` compressed with gzip).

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

Instead of dataset IDs, take every dataset of one or more Data Access Committees (DACs):

```sh
img2catalog -c examples/ega/example_config.toml ega --dac EGAC00001001143 map-ega-hriv2 rdf
```

Or take every dataset of the DACs that have a contact with an email in a domain, e.g. all Radboudumc DACs, or all DACs
with a Dutch email address:

```sh
img2catalog -c examples/ega/example_config.toml ega --dac-email radboudumc.nl map-ega-hriv2 rdf
img2catalog -c examples/ega/example_config.toml ega --dac-email .nl map-ega-hriv2 rdf
```

## Options

Choose the datasets with exactly one of `-a`, `--dac` or `--dac-email`. Each of them can be repeated.

| Option | Environment variable | Description |
|---|---|---|
| `-a`, `--dataset-id` | | EGA dataset ID, e.g. `EGAD00001005083` |
| `--dac` | | EGA DAC ID, e.g. `EGAC00001001143`: import every dataset of the DAC. An unknown DAC ID, which EGA cannot tell apart from a DAC without datasets, gives a warning |
| `--dac-email` | | Email domain, e.g. `radboudumc.nl` or `.nl`: import every dataset of the DACs that have any contact with an email in this domain or one of its subdomains (case is ignored). `radboudumc.nl` matches `lab.radboudumc.nl`, not `notradboudumc.nl`. Looking through all DACs in EGA takes about a minute |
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
| Each combination of file type and compression of a dataset's files | One Distribution. A `.vcf` and a `.vcf.gz` file are in separate Distributions |

## Skipped datasets

`img2catalog` does not write incomplete metadata over a dataset that is already in the FDP:

- A dataset that cannot be fetched completely (the dataset, or its DACs, files or studies) is skipped, and this is
  logged as an error. A dataset that cannot be mapped because of its own metadata (e.g. a missing accession ID or
  description, or a value that is not valid) is skipped with a warning. The other datasets are still written or pushed,
  after which the run exits with an error that lists the skipped datasets.
- When EGA answers Not Found for the DACs, files or studies of a dataset, the dataset gets none of them. This is logged
  as a warning, as it would also be the result of EGA no longer serving them.

The run stops, with nothing written or pushed, when:

- None of the datasets can be fetched, or none can be mapped.
- The configuration is invalid or incomplete, e.g. a dataset has files but the configuration has no `[distribution]`
  section. The configuration applies to every dataset, so no dataset is skipped for it.
