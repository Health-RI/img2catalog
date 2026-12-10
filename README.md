# `img2catalog`: From the shelves to the spotlight

![Python Version from PEP 621 TOML](https://img.shields.io/python/required-version-toml?tomlFilePath=https%3A%2F%2Fraw.githubusercontent.com%2FHealth-RI%2Fimg2catalog%2Fmain%2Fpyproject.toml)
![GitHub Actions Workflow Status](https://img.shields.io/github/actions/workflow/status/Health-RI/img2catalog/python-test-package.yml)
![Codecov](https://img.shields.io/codecov/c/github/Health-RI/img2catalog)

This tool `img2catalog` is built to extract metadata from imaging data repositories, map it to a model class,
and export it to a catalog. The tool is set up to be modular, but it currently supports extracting metadata from 
an XNAT server, converting it to the [Health-RI Core v2 metadata model](https://github.com/Health-RI/health-ri-metadata/tree/v2.0.0),
based on DCAT-AP v3 and Health-DCAT AP,
as defined in Pydantic classes using [SeMPyRO](https://github.com/Health-RI/SeMPyRO), and either writing it 
to an RDF file, or pushing it to a [FAIR Data Point (FDP)](https://www.fairdatapoint.org/).

## Installation

`img2catalog` requires an installation of Python 3.8 or higher. It can be installed by running

```shell
pip install img2catalog
```

## Docker

A pre-built Docker image is available on GitHub Container Registry:

```sh
docker pull ghcr.io/health-ri/img2catalog:{VERSION}
```

### Run

Pass `img2catalog` arguments directly after the image name. Authentication can be supplied via environment variables (see [Environment Variables](#environment-variables)):

```sh
docker run ghcr.io/health-ri/img2catalog:{VERSION} --config {CONFIG_FILE_PATH} xnat --server {XNAT_URL} map-xnat-hriv2 fdp --fdp "{FDP_URL}" -u "albert.einstein@example.com" -p "password" -c "{CATALOG_URL}"
```

### Run on a schedule

Set `CRON_SCHEDULE` to a standard [cron expression](https://en.wikipedia.org/wiki/Cron). The container will stay running and execute `img2catalog` on that schedule:

```sh
docker run \
  -e CRON_SCHEDULE="0 2 * * *" \
  -v "/path/to/examples:/examples:ro" \
  ghcr.io/health-ri/img2catalog:latest \
  --config /examples/xds/example_config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 fdp --fdp "https://fdp.example.com" -u "user" -p "password" -c "https://fdp.example.com/catalog/my-catalog"
```

## Usage

`img2catalog` consists of:
- an input,
- a mapping,
- and an output.

A basic example:
```shell 
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```
In this example we use the input `xnat`, that connects to the server `https://xnat.health-ri.nl`,
uses the mapping `map-xnat-hriv2` that maps the extracted metadata to the Health-RI Core v2 metadata model, 
and serializes that to RDF and outputs it to the terminal using the output `rdf`. 

In this mapping the XNAT itself will be converted to a Catalog object, and the projects to Datasets.

### Pushing to a FAIR Data Point (FDP)
The output `fdp` pushes the mapped metadata to an FDP, from XNAT, an XDS export and EGA:

| Input | Catalog | Datasets | Distributions |
|-------|---------|----------|---------------|
| XNAT  | from the `[catalog]` configuration | one per project | none; links entered in the custom form are kept on the Dataset |
| XDS   | none; give an existing catalog with `-c` | one per row of the export | none |
| EGA   | from the `[catalog]` configuration, if present | one per EGA dataset | one per file format |

The Catalog is pushed first, then the Datasets into it, then the Distributions into their Dataset. The contact points
(`vcard:Kind`) of the Catalog and the Datasets are pushed as part of them.

```sh
img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 fdp --fdp "https://fdp-acc.healthdata.nl" -u "albert.einstein@example.com" -p "password" -s "https://sparql-acc.healthdata.nl/repositories/fdp"
```

Instead of a username and password, an API key of the FDP can be used, which is sent as Bearer token. Give it with the
environment variable `IMG2CATALOG_FDP_API_KEY` (preferred, as arguments are visible to other users of the machine) or
`--api-key`, and not together with `-u` or `-p`. The key is only sent to an HTTPS FDP (or one on this machine):

```sh
IMG2CATALOG_FDP_API_KEY="<key>" img2catalog xnat --server https://xnat.health-ri.nl map-xnat-hriv2 fdp --fdp "https://fdp-test.healthdata.nl" -c "https://fdp-test.healthdata.nl/catalog/my-catalog"
```

Which catalog in the FDP is used:
- With `-c` (or `catalog` in the `[fdp]` configuration), the Datasets are pushed into that existing catalog. Its
  metadata is left as it is, unless `--update-catalog` is given: then it is replaced by the Catalog of the mapping
  (XNAT, EGA).
- Without `-c`, the Catalog of the mapping is looked up in the FDP by its title (this needs `-s`). When it is there,
  the Datasets are pushed into it and its metadata is left as it is, unless `--update-catalog` is given; when it is
  not, it is created. If more than one catalog in the FDP has that title, or the catalog cannot be
  pushed, or the URI of the FDP itself cannot be read, nothing is pushed and `img2catalog` exits with an error; in the
  first case, give the catalog to use with `-c`.
- XDS has no Catalog, and neither has EGA without a `[catalog]` configuration, so these need `-c`.

If you pushed datasets into a catalog with `-c` before, keep giving that catalog with `-c`: datasets are matched within
their catalog, so pushing without it would add all datasets again to a new catalog.

#### Updating the FDP by rerunning
To update the records on the FAIR Data Point when rerunning `img2catalog`, supply the SPARQL endpoint of the triple store
(e.g. GraphDB) that holds the metadata of your FDP with `-s`. Rerunning the same command then updates the records
already in the FDP instead of adding them again, so the FDP stays up to date:
- a Catalog is found by its title, or given with `-c`; use the same one on every run
- a Dataset is found by its identifier within the Catalog: the EGA archive URL (e.g.
  `https://ega-archive.org/datasets/EGAD00001005083`) or the XNAT project URL. XDS datasets get a new UUID as identifier
  on every run, so they are not found again and a rerun adds them again; see [Configuration XDS](#configuration-xds)
- a Distribution is found by its format within its Dataset

An updated record keeps the links to its children in the FDP, also to children that are not pushed again, and is
published if it was still a draft.

When the SPARQL endpoint needs a login (e.g. a secured GraphDB repository answers `Unauthorized`), give its own
credentials with `--sparql-username` and `--sparql-password`. These are sent with HTTP Basic auth and are separate from
the FDP login (`-u`/`-p`). Only accepted for an `https://` SPARQL URL.

#### Example: pushing EGA datasets to the FDP

```sh
img2catalog -c ./examples/ega/example_config.toml ega -a EGAD00000000001 -a EGAD00000000002 \
  map-ega-hriv2 fdp -f https://fdp-test.healthdata.nl/ -u albert.einstein@example.com -p password \
  -s https://sparql-test.healthdata.nl/repositories/fdp --sparql-username admin --sparql-password password
```

EGA:
- `-a`: EGA dataset ID to harvest. Repeat it to push more than one dataset (e.g. `-a EGAD00000000001 -a EGAD00000000002`).

FDP:
- `-f`: URL of the FAIR Data Point (e.g. `https://fdp-test.healthdata.nl/`).
- `-u`: FDP username (e.g. `albert.einstein@example.com`).
- `-p`: FDP password.
- `-c` (optional): URI of an existing catalog in the FDP to push the datasets into
  (e.g. `https://fdp-test.healthdata.nl/catalog/7835043f-3369-4212-8fd0-8bd3b4c48e32`). Without it, the catalog is
  found by its title or created. This `-c` comes after `fdp`. The `-c` before `ega` is the configuration file.

SPARQL (optional; needed to update records instead of adding them again):
- `-s`: SPARQL endpoint of the triple store behind the FDP (e.g. `https://sparql-test.healthdata.nl/repositories/fdp`).
- `--sparql-username`: username of the SPARQL repository, if it requires a login.
- `--sparql-password`: password of the SPARQL repository.

Records pushed by an earlier version of `img2catalog`, with another identifier, are not matched; remove those from the
FDP once. If the FDP holds more than one dataset or distribution that matches, that one is skipped with a warning until
the duplicates are removed, and the push is reported as failed (see below). A record that cannot be read from the FDP is not updated, as the update would remove its
links to its children. An EGA dataset of which the metadata cannot be fetched completely is skipped, so that it does
not replace the dataset in the FDP with incomplete metadata. When EGA answers Not Found for the DACs, files or studies
of a dataset, the dataset has none of them; this is logged as a warning, as it would also be the result of EGA no
longer serving them.

When one or more records (Catalog, Datasets or Distributions) cannot be pushed to the FDP, the other records are still
pushed, after which `img2catalog` exits with an error (exit code 1) that lists the records that failed. This also
applies to pushes from XNAT and XDS. The exceptions are the errors above where no catalog is known to push into: then
nothing is pushed, and the error is reported with exit code 1 as well. Check the exit code in scripts and schedulers to
notice that the FDP is not up to date.

#### Setting the identifier to the URL of the dataset in the FDP

The FDP gives a dataset its own URI, with a UUID, when it creates it. A dataset that is pushed without an identifier gets
a generated one (a prefix and another UUID), so the identifier that is the URL of the dataset in the FDP can only be set
after the FDP has created it. Use `--identifier-from-fdp` with the output `fdp` for that: it sets the identifier of every
dataset that is created in that run to its URL, right after it is created:
```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds fdp --fdp "https://fdp.example.com" -u "user" -p "password" -c "https://fdp.example.com/catalog/my-catalog" -s "https://sparql.example.com/repositories/fdp" --identifier-from-fdp
```
- Datasets that are already in the FDP and are updated by the run are left as they are.
- With a column that is mapped to `identifier`, the identifiers you gave are replaced as well, for the datasets that are
  created; a warning says so. A rerun then does not find those datasets by their given identifier.

#### Report of the identifiers

Add `--report PATH` to the output `fdp` to write a CSV file to `PATH` with one row per dataset of the push. Use it to see
where each dataset can be found in the FDP, and to write the identifiers back to the source, so that a later run updates
the datasets instead of adding them again:
```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds fdp --fdp "https://fdp.example.com" -u "user" -p "password" -c "https://fdp.example.com/catalog/my-catalog" -s "https://sparql.example.com/repositories/fdp" --identifier-from-fdp --report report.csv
```

| Column              | Content                                                                                                 |
|---------------------|---------------------------------------------------------------------------------------------------------|
| `title`             | Title of the dataset (the English one, if it has titles in more languages).                            |
| `source_identifier` | The identifier (`dct:identifier`) the dataset was pushed with: given in the source, or generated.      |
| `identifier`        | The identifier the dataset has in the FDP after the push. With `--identifier-from-fdp`, its URL in the FDP for datasets that were created; otherwise the same as `source_identifier`. Datasets that were updated keep `source_identifier`, also with `--identifier-from-fdp`, as they are found and updated by it. Empty when the FDP is not known to hold the dataset. |
| `status`            | `created`, `updated`, `failed` (not pushed, or the push did not go through; when the FDP holds the dataset after all, e.g. the FDP created it but its answer was lost, `fdp_uri` gives it and a rerun updates it), or `identifier-not-set`: created, but its identifier could not be set to its URL (it kept `source_identifier`). |
| `fdp_uri`           | URL of the dataset in the FDP. Empty when the FDP is not known to hold the dataset.                     |
| `error`             | What went wrong for the dataset; empty when nothing did. A dataset can be `created` or `updated` and still have an error, e.g. when it could not be published (it is a draft in the FDP, which a rerun publishes), one of its distributions could not be pushed, the push was stopped after the FDP had it, or its catalog could not be updated or published (a catalog that is not published is not shown, nor are its datasets). |

- The file is UTF-8 with a BOM, so Excel shows accented characters correctly. A `title` or `error` that starts with
  `=`, `+`, `-`, `@`, a tab or a carriage return gets a `'` in front, so Excel does not read it as a formula.
  Identifiers and URLs are written exactly as they are, so they can be written back to the source: check the
  identifiers in the source when you do not trust it.
- `PATH` is required and must be the path of a new file in an existing folder: `--report` without a path, or followed
  by another option (e.g. `--report --identifier-from-fdp`), a folder or a folder that does not exist, stops the run
  with an error before the FDP is contacted.
- If the file already exists, `img2catalog` stops with an error before anything is pushed, and the file is left as it
  is. A report that still has to be written back is never overwritten. When the report cannot be written after the
  push, the partly written file is removed and `img2catalog` exits with an error.
- Every dataset gets a row, also when the push fails: the report is written, after which `img2catalog` exits with an
  error (see above). Datasets that were not pushed, e.g. because no catalog is known to push into or the run was
  stopped (Ctrl-C, or SIGTERM from e.g. a scheduler), are listed as `failed`, with the reason in `error`. A run that is
  killed (SIGKILL) leaves an empty report file; remove it before running again with the same path.
- Writing the identifiers back to the source is not done by `img2catalog`.

### Configuration XNAT

A number of configuration options are available through the command line interface (CLI). To get an overview of these
options, run `img2catalog xnat --help` and on any subsequent submodules, e.g., `img2catalog xnat`.

An example configuration file `config.toml` is supplied with this project. By default, `img2catalog`
will use the configuration file `~/.img2catalog/config.toml`, if it exists.
If the file does not exist, a default configuration will be used.

Currently, it is not possible to gather all the information for the Health-RI v2 model from a regular XNAT project.
Additional properties can be stored in XNAT using XNAT Custom Forms. A JSON definition for the form for the Health-RI v2.0.0 model
can be found in `./ext/xnat_custom_forms/health-ri-v2-dataset.json`. This form can be attached to a project and the information can be 
retrieved by supplying the form ID in the configuration, like so:
```toml
[xnat]
dataset_form_id = "48660455-b964-4aef-b293-fbc1fab96bc0"
```
The metadata can be supplemented by defining fallback values in the configuration file. 

### Configuration XDS

The XDS (Cross-enterprise Document Sharing) module allows you to ingest metadata directly from structured CSV files. This requires two primary configuration components:
- CSV file: contains the dataset metadata rows. See `/examples/xds/input_example.csv` for the expected format.
- Config file (.toml):  defines metadata fields that apply to all datasets (e.g. publisher, contact point, access rights). Base yours on `/examples/xds/example_config.toml`.

Each CSV row becomes one dataset. Its `temporalCoverage` (`DD-MM-YYYY to DD-MM-YYYY`) is set as the temporal coverage of
the dataset, in ISO 8601 dates. The description and keywords of the datasets come from the configuration.

#### Mapping columns to properties

Any column of the CSV file can be mapped to a property of the Health-RI dataset, by listing it in the `[xds.column_mapping]`
section of the configuration as `"column header" = "property"`. For example, to give each dataset its own description,
keywords and landing page, and a stable identifier:
```toml
[xds.column_mapping]
"description" = "description"
"keywords" = "keyword"
"Dataset page" = "landing_page"
"datasetId" = "identifier"
```
- The property is one of the properties of the Health-RI dataset (`description`, `keyword`, `landing_page`, `version`,
  `language`, ...). Properties that consist of other properties, such as `contact_point` or `publisher`, can only be
  filled with a URL; `[dataset.publisher]` and `[dataset.contact_point]` in the configuration remain the way to set those
  in full.
- What is mapped replaces the value that `img2catalog` would otherwise use, e.g. the `description` from the `[dataset]`
  configuration. Empty cells, and mapped columns that are not in the CSV file (which gives a warning), leave the
  configured value as it is. The columns are not mandatory.
- A property that is a list (like `keyword`) is filled from a cell with the items separated by `;`. Set another
  separator with `list_separator = "|"` in the `[xds]` section.
- A property with a fixed set of values (a vocabulary, like `theme`) takes the URI of a value.
- Dates are best given as `YYYY-MM-DD`; other notations may be read in another order than you expect.
- The CSV file is read as text: cells such as `007` or `NA` reach the mapping as they are written, and only empty cells
  count as empty.
- A mapping to an unknown property, two columns to one property, or a setting of the wrong type stops the run before
  anything is pushed. A value that does not fit the property (e.g. text for `number_of_records`) stops it with the line
  number in the CSV file (the header is line 1).
- The columns of `numberOfUniqueIndividuals`, `numberOfRecords`, `minTypicalAge` and `maxTypicalAge` are read for the
  dataset, unless you map another column to the property. The filter on `minimum_unique_individuals` then uses the mapped
  column.
- With `identifier` mapped, the identifier of a dataset is the `identifier` of the `[dataset]` configuration (the prefix,
  optional), followed by the value of the cell. When the column is in the file, every row needs a value: an empty cell
  stops the run with the line number, so given and generated identifiers never mix. A stable identifier lets
  a rerun with the SPARQL endpoint update the dataset in the FDP, instead of adding it again. Rows with the same
  identifier are refused with an error, as one would overwrite the other.
- A cell that is a full URI (with a scheme and a host, like `https://fdp.example.com/dataset/<uuid>`) is used as the
  identifier as it is, without the prefix. So the `identifier` column of the report of a push can be added to the input
  as it is: a rerun with the SPARQL endpoint then updates the datasets instead of creating them again.

The XDS input can be serialized to RDF or pushed to an FDP, for example to try out your input and configuration:
```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds rdf
```

Datasets can be filtered by minimum number of unique individuals, so that small, real-world datasets that are
not useful for reuse are not submitted to the FDP. Configure the minimum in the `[xds]` section:
```toml
[xds]
minimum_unique_individuals = 10
```
If not set, no datasets are filtered out.

Each row of the CSV file is a separate dataset. Its identifier is the `identifier` of the `[dataset]` configuration (the
prefix, optional) followed by a UUID, e.g. `https://www.example.com/img-123/5b4f7c0e-0f0e-4f4a-9a53-0d7f6f3d2b1c`,
unless the CSV file has a column that is [mapped to `identifier`](#mapping-columns-to-properties). A UUID is new on
every run, so:
- Rerunning the push adds all datasets again, also when the SPARQL endpoint is supplied: the datasets in the FDP
  cannot be found by their identifier, so they are not updated. Remove the earlier datasets from the FDP first when
  rerunning with the same export.
- Datasets pushed by an earlier version of `img2catalog`, which got an identifier from the title of the dataset, are
  not matched either.



### Environment Variables

The tool can also be configured using environment variables. Here are the environment variables that can be used:
* XNAT_HOST: The XNAT server host.
* XNATPY_HOST: Alternative environment variable for the XNAT server host.
* XNAT_USER: The XNAT username.
* XNAT_PASS: The XNAT password.
* IMG2CATALOG_FDP: The FDP server.
* IMG2CATALOG_FDP_USER: The FDP username.
* IMG2CATALOG_FDP_PASS: The FDP password.
* IMG2CATALOG_FDP_API_KEY: The FDP API key, instead of the FDP username and password.
* IMG2CATALOG_SPARQL_ENDPOINT: The SPARQL endpoint.
* IMG2CATALOG_SPARQL_USER: The SPARQL endpoint username.
* IMG2CATALOG_SPARQL_PASS: The SPARQL endpoint password.

Commandline arguments take precedence over environment variables. Environment variables take
precedence over `.netrc` login.

### Authentication

Authentication for XNAT can be done using, in order of precedence:
- Command line arguments
- Environment variables
- `.netrc` file.

For more information regarding this, see the [XNATpy documentation](https://xnat.readthedocs.io/en/latest/static/tutorial.html#credentials).

## Inclusion and exclusion of projects

By default, all public and protected projects are indexed. 
Since private projects are not shown on XNAT, they will also not be harvested to be represented in a public 
catalogue.

By specifying either opt-in or opt-out keywords, projects can be included and excluded.
If an opt-in keyword is given, only projects with that keyword are included; if an opt-out keyword is given
all projects except those with that keyword are included. If none are supplied, all projects will be included;
if both opt-in and opt-out keywords are given, then only the opt-in keyword is applied.

## Development

This project uses [uv](https://docs.astral.sh/uv/) as a project manager. After cloning the
repository, the development version can be run by `uv run img2catalog`. uv will take care of
dependencies and all of that.

You can run unit tests by running `uv run --group test pytest tests`, or get in a shell in the python environment by
running `uv run --group test bash` (or your shell of choice). This project is compatible with Python 3.8.1 and up.

Integration tests with XNAT can be run with `xnat4tests` by executing
`uv run --group test pytest tests --runint`. They also will be triggered on a pull request.

Pull requests are very much welcomed! As long the output remains at least DCAT-AP v3 compliant,
we are open to any additions.

## Limitations

Currently, title, description, keywords, PI and Investigators are set as well as title, description
and publisher of the catalogue. There is no Distribution, Dataset Series or anything else.
The language of the fields also is not set.

## Disclaimer

![Emblem co-funded by the European Union](/ext/EN_Co-fundedbytheEU_RGB_POS.png)
This project is co-funded by the European Union under Grant Agreement 101100633. Views and opinions
expressed are however those of the author(s) only and do not necessarily reflect those of the
European Union or the European Commission. Neither the European Union nor the granting authority can
be held responsible for them.
