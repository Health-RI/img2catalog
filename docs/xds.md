# XDS

The `xds` source reads a CSV export from XDS (Cross-enterprise Document Sharing). The `map-xds` mapping turns each row
into a Dataset. XDS has no Catalog, so to push to an FDP you give an existing catalog with `-c`.

## Quick start

Try your export and configuration by writing them as RDF:

```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds rdf
```

Push them to a FAIR Data Point:

```sh
img2catalog -c examples/xds/example_config.toml xds --input examples/xds/input_example.csv map-xds \
  fdp --fdp https://fdp.example.com -u "<username>" -p "<password>" \
  -c https://fdp.example.com/catalog/my-catalog
```

The first `-c` is the configuration file; the `-c` after `fdp` is the catalog. See [FAIR Data Point](fdp.md).

## Input

You need two files:

- The CSV file, with one row per dataset. See [`examples/xds/input_example.csv`](../examples/xds/input_example.csv) for
  the expected columns.
- The configuration file, with the metadata that applies to all datasets, such as publisher, contact point and access
  rights. Base yours on [`examples/xds/example_config.toml`](../examples/xds/example_config.toml).

Each row becomes one Dataset:

- `temporalCoverage` (`DD-MM-YYYY to DD-MM-YYYY`) is set as the temporal coverage, in ISO 8601 dates.
- `numberOfUniqueIndividuals`, `numberOfRecords`, `minTypicalAge` and `maxTypicalAge` are read for the Dataset, unless
  you [map another column](#map-columns-to-properties) to the property.
- The description and keywords come from the configuration, unless you map columns to them.

## Map columns to properties

Map any column of the CSV file to a property of the Health-RI Dataset in the `[xds.column_mapping]` section, as
`"column header" = "property"`. For example, to give each dataset its own description, keywords, landing page and a
stable identifier:

```toml
[xds.column_mapping]
"description" = "description"
"keywords" = "keyword"
"Dataset page" = "landing_page"
"datasetId" = "identifier"
```

Properties:

- Use a property of the Health-RI Dataset: `description`, `keyword`, `landing_page`, `version`, `language`, and so on.
- Properties that consist of other properties, such as `contact_point` or `publisher`, can only be filled with a URL.
  Set them in full with `[dataset.publisher]` and `[dataset.contact_point]` in the configuration.
- A property with a fixed set of values (a vocabulary, like `theme`) takes the URI of a value.

Values:

- A mapped value replaces the value that `img2catalog` would otherwise use, e.g. the `description` from `[dataset]`.
- An empty cell, or a mapped column that is not in the CSV file (which gives a warning), leaves the configured value as
  it is. Mapped columns are not mandatory.
- A list property (like `keyword`) is filled from a cell with the items separated by `;`. Set another separator with
  `list_separator = "|"` in the `[xds]` section.
- Give dates as `YYYY-MM-DD`. Other notations may be read in another order than you expect.
- The CSV file is read as text: cells such as `007` or `NA` reach the mapping as they are written. Only empty cells count
  as empty.

Errors:

- A mapping to an unknown property, two columns mapped to one property, or a setting of the wrong type stops the run
  before anything is pushed.
- A value that does not fit the property (e.g. text for `number_of_records`) stops the run with the line number in the
  CSV file. The header is line 1.

## Identifiers

By default, the identifier of each Dataset is the `identifier` of the `[dataset]` configuration (a prefix, optional)
followed by a new UUID, e.g. `https://www.example.com/img-123/5b4f7c0e-0f0e-4f4a-9a53-0d7f6f3d2b1c`.

Because the UUID is new on every run, a rerun cannot find the datasets in the FDP and adds them all again, also when you
give the SPARQL endpoint. Remove the earlier datasets from the FDP before you rerun with the same export.

For a stable identifier, map a column to `identifier`:

- The identifier is the prefix followed by the value of the cell.
- Every row needs a value: an empty cell stops the run with its line number, so given and generated identifiers never mix.
- Rows with the same identifier are refused, as one would overwrite the other.
- A cell that is a full URI (with a scheme and a host, like `https://fdp.example.com/dataset/<uuid>`) is used as the
  identifier as it is, without the prefix. So the `identifier` column of the [report](fdp.md#report-of-the-pushed-datasets)
  can be added to the export as it is.
- With the SPARQL endpoint, a rerun then updates the datasets in the FDP. See
  [Update the FDP by rerunning](fdp.md#update-the-fdp-by-rerunning).

To use the URL that the FDP gives each dataset as its identifier, see
[Set the identifier to the URL in the FDP](fdp.md#set-the-identifier-to-the-url-in-the-fdp). To write these identifiers
back to your export, so that a rerun updates the datasets, use the
[report](fdp.md#report-of-the-pushed-datasets). [`examples/xds-push/`](../examples/xds-push/) has a configuration and a
script that do this with an API key.

Datasets pushed by an earlier version of `img2catalog`, which got an identifier from the title of the dataset, are not
matched.

## Filter small datasets

Leave out datasets with few unique individuals, which are not useful for reuse, with a minimum in the `[xds]` section:

```toml
[xds]
minimum_unique_individuals = 10
```

If not set, no datasets are left out. When you map another column to `number_of_unique_individuals`, the filter uses
that column.
