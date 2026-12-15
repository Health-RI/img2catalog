# FAIR Data Point

The `fdp` output pushes the mapped metadata to a [FAIR Data Point (FDP)](https://www.fairdatapoint.org/). It comes after
the mapping, e.g.:

```sh
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 \
  fdp --fdp https://fdp-acc.healthdata.nl -u "<username>" -p "<password>" \
  -s https://sparql-acc.healthdata.nl/repositories/fdp
```

## Options

| Option | Environment variable | Description |
|---|---|---|
| `-f`, `--fdp` | `IMG2CATALOG_FDP` | URL of the FDP |
| `-u`, `--username` | `IMG2CATALOG_FDP_USER` | FDP username |
| `-p`, `--password` | `IMG2CATALOG_FDP_PASS` | FDP password |
| `--api-key` | `IMG2CATALOG_FDP_API_KEY` | FDP API key, instead of a username and password. See [Log in](#log-in) |
| `--report` | | Write a CSV report of the pushed datasets to this path. See [Report](#report-of-the-pushed-datasets) |
| `-c`, `--catalog` | | URI of an existing catalog in the FDP to push the datasets into. Can also be set as `catalog` in the `[fdp]` configuration |
| `--update-catalog` | | Replace the metadata of the existing catalog with the Catalog of the mapping (XNAT, EGA) |
| `-s`, `--sparql` | `IMG2CATALOG_SPARQL_ENDPOINT` | SPARQL endpoint of the triple store behind the FDP. Needed to update records on a rerun |
| `--sparql-username` | `IMG2CATALOG_SPARQL_USER` | Username of the SPARQL endpoint, if it needs a login |
| `--sparql-password` | `IMG2CATALOG_SPARQL_PASS` | Password of the SPARQL endpoint |
| `--identifier-from-fdp` | | Set the identifier of each created dataset to its URL in the FDP |

The `-c` after `fdp` is the catalog. The `-c` before the source is the configuration file.

## Log in

Give either a username and password (`-u`, `-p`) or an API key, not both. Command-line arguments are visible to other
users of the machine and are kept in your shell history, so prefer the
[environment variables](configuration.md#environment-variables), for example:

```sh
IMG2CATALOG_FDP_API_KEY="<api-key>" img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 \
  fdp --fdp https://fdp.example.com -c https://fdp.example.com/catalog/my-catalog
```

The API key is sent as a Bearer token, and only to an HTTPS FDP (or one on this machine).

## What is pushed

| Source | Catalog | Datasets | Distributions |
|---|---|---|---|
| XNAT | From the `[catalog]` configuration | One per project | None; links entered in the custom form are kept on the Dataset |
| XDS | None; give an existing catalog with `-c` | One per row of the export | None |
| EGA | From the `[catalog]` configuration, if present | One per EGA dataset | One per file type and compression |

The Catalog is pushed first, then the Datasets into it, then the Distributions into their Dataset. The contact points
(`vcard:Kind`) of the Catalog and the Datasets are pushed as part of them.

## Choose the catalog

- With `-c`, the Datasets are pushed into that existing catalog. Its metadata is left as it is, unless you give
  `--update-catalog`: then it is replaced by the Catalog of the mapping (XNAT, EGA).
- Without `-c`, the Catalog of the mapping is looked up in the FDP by its title (this needs `-s`). If it is found, the
  Datasets are pushed into it and its metadata is left as it is, unless you give `--update-catalog`. If it is not found,
  it is created.
- XDS has no Catalog, and neither has EGA without a `[catalog]` configuration, so these need `-c`.

If you pushed datasets into a catalog with `-c` before, keep giving that catalog with `-c`. Datasets are matched within
their catalog, so pushing without it would add all datasets again to a new catalog.

## Update the FDP by rerunning

Give the SPARQL endpoint of the triple store (e.g. GraphDB) that holds the metadata of your FDP with `-s`. Rerunning the
same command then updates the records already in the FDP instead of adding them again:

- A Catalog is found by its title, or given with `-c`. Use the same one on every run.
- A Dataset is found by its identifier within the Catalog: the XNAT project URL or the EGA archive URL (e.g.
  `https://ega-archive.org/datasets/EGAD00001005083`). XDS datasets need a [stable identifier](xds.md#identifiers).
- A Distribution is found by its file type and compression within its Dataset: `TXT` and `TXT` compressed with gzip are
  separate Distributions.

An updated record keeps the links to its children in the FDP, also to children that are not pushed again, and is
published if it was still a draft.

When the SPARQL endpoint needs a login (e.g. a secured GraphDB repository answers `Unauthorized`), give its credentials
with `--sparql-username` and `--sparql-password`. They are sent with HTTP Basic auth, are separate from the FDP login
(`-u`/`-p`), and are only accepted for an `https://` SPARQL URL.

Records pushed by an earlier version of `img2catalog`, with another identifier, are not matched. Remove those from the
FDP once.

## Set the identifier to the URL in the FDP

The FDP gives each dataset its own URL, with a UUID, when it creates it. So the identifier can only be set to that URL
after the dataset is created. Use `--identifier-from-fdp` to do so for every dataset created in that run:

```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds \
  fdp --fdp https://fdp.example.com -u "<username>" -p "<password>" -c https://fdp.example.com/catalog/my-catalog \
  -s https://sparql.example.com/repositories/fdp --identifier-from-fdp
```

- Datasets that are already in the FDP and are updated by the run are left as they are.
- With a column mapped to `identifier` (XDS), the identifiers you gave are replaced as well for the created datasets, and
  a warning says so. A rerun then does not find those datasets by their given identifier.

## Report of the pushed datasets

Add `--report PATH` to write a CSV file with one row per dataset of the push. Use it to see where each dataset is in the
FDP, and to write the identifiers back to the source (e.g. an [XDS export](xds.md#identifiers)), so that a later run
updates the datasets instead of adding them again.

| Column | Content |
|---|---|
| `title` | Title of the dataset (the English one, if there are more languages) |
| `source_identifier` | The identifier the dataset was pushed with: given in the source, or generated |
| `identifier` | The identifier the dataset has in the FDP after the push. With `--identifier-from-fdp`, its URL for created datasets; otherwise `source_identifier`. Updated datasets keep `source_identifier`. Empty when the FDP is not known to hold the dataset |
| `status` | `created`, `updated`, `failed`, or `identifier-not-set` (created, but its identifier could not be set to its URL) |
| `fdp_uri` | URL of the dataset in the FDP. Empty when the FDP is not known to hold the dataset |
| `error` | What went wrong for the dataset; empty when nothing did. A `created` or `updated` dataset can still have an error, e.g. when it could not be published or a distribution could not be pushed |

- `PATH` is required and must be a new file in an existing folder. Otherwise the run stops with an error before the FDP
  is contacted, and an existing file is never overwritten.
- Every dataset gets a row, also when the push fails: the report is written, after which `img2catalog` exits with an
  error. Datasets that were not pushed are `failed`, with the reason in `error`. This includes a run that is stopped with
  Ctrl-C or SIGTERM. A run that is killed (SIGKILL) leaves an empty file; remove it before running again.
- The file is UTF-8 with a BOM, so Excel shows accented characters correctly. A `title` or `error` that starts with `=`,
  `+`, `-`, `@`, a tab or a carriage return gets a `'` in front, so Excel does not read it as a formula. Identifiers and
  URLs are written as they are: check them in the source before you trust it.
- `img2catalog` does not write the identifiers back to the source.

## Errors

When one or more records (Catalog, Datasets or Distributions) cannot be pushed, the other records are still pushed. Then
`img2catalog` exits with code 1 and lists the records that failed. Check the exit code in scripts and schedulers to
notice that the FDP is not up to date.

Nothing is pushed, and `img2catalog` exits with code 1, when there is no catalog to push into:

- More than one catalog in the FDP has the title of the Catalog. Give the catalog to use with `-c`.
- The Catalog cannot be pushed.
- The URI of the FDP itself cannot be read.

Records that are skipped with a warning, and reported as failed:

- More than one dataset or distribution in the FDP matches. It is skipped until the duplicates are removed.
- A record cannot be read from the FDP. It is not updated, as the update would remove its links to its children.
