# XNAT

The `xnat` source reads the projects of an XNAT server. The `map-xnat-hriv2` mapping turns the XNAT server into a
Catalog and each project into a Dataset.

## Quick start

```sh
img2catalog --config examples/xnat/example-config.toml xnat --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```

To read a single project, use `xnat-project` with the project ID:

```sh
img2catalog xnat-project MY_PROJECT --server https://xnat.health-ri.nl map-xnat-hriv2 rdf
```

Replace `rdf` with `fdp` to push to a FAIR Data Point; see [FAIR Data Point](fdp.md).

## Log in

| Option | Environment variable | Description |
|---|---|---|
| `-s`, `--server` | `XNAT_HOST` or `XNATPY_HOST` | URL of the XNAT server, including `http://` or `https://` |
| `-u`, `--username` | `XNAT_USER` | Username. Leave out to use a `.netrc` entry or log in anonymously |
| `-p`, `--password` | `XNAT_PASS` | Password. If you give a username without a password, you are asked for it |

`img2catalog` looks for credentials in this order:

1. Command-line options
2. Environment variables
3. A `.netrc` file

See the [XNATpy documentation](https://xnat.readthedocs.io/en/latest/static/tutorial.html#credentials) for `.netrc`.

## Add metadata with a custom form

A regular XNAT project does not hold all the metadata of the Health-RI v2 model. Store the rest in an XNAT Custom Form:

1. Import the form definition [`ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json`](../ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json)
   in XNAT and attach it to your projects.
2. Set the ID of the form in the configuration:

   ```toml
   [xnat]
   dataset_form_id = "<ID of your custom form in XNAT>"
   ```

   The configured ID must match the ID of your custom form in XNAT, which XNAT assigns when you import the form. If it
   does not, the custom form metadata is not found and the harvested datasets do not have it.

Values that are missing in XNAT can be filled with fallback values in the `[dataset]` section of the configuration. See
[`examples/xnat/example-config.toml`](../examples/xnat/example-config.toml).

## Include and exclude projects

By default, all public and protected projects are included. Private projects are not shown by XNAT, so they are not
harvested. Which projects are public, protected or private is set per project; see
[Setting Project Accessibility](https://wiki.xnat.org/documentation/creating-and-managing-projects#CreatingandManagingProjects-SettingProjectAccessibility)
in the XNAT documentation.

To choose projects, add a keyword to them in XNAT and set it as opt-in or opt-out keyword:

- Opt-in: only projects with the keyword are included.
- Opt-out: all projects except those with the keyword are included.

Set the keyword in the `[img2catalog]` section of the configuration:

```toml
[img2catalog]
optin = "healthdata_catalog"
# optout = "exclude_catalog"
```

Or give it on the command line, before the source, with `--optin` or `--optout`. You can give only one of the two on the
command line. If both keywords are set (e.g. in the configuration), both are checked: a project is included only if it
has the opt-in keyword and does not have the opt-out keyword, so a project with both keywords is excluded.

## What is mapped

| XNAT | Health-RI model |
|---|---|
| The server, with the `[catalog]` configuration | One Catalog |
| Each project | One Dataset |

No Distributions are created from XNAT. Links entered in the custom form are kept on the Dataset.
