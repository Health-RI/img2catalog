# Contributing

Pull requests are welcome. As long as the output stays at least DCAT-AP v3 compliant, we are open to any additions.

## Set up

This project uses [uv](https://docs.astral.sh/uv/). After cloning the repository, run the development version with:

```sh
uv run img2catalog
```

uv installs the dependencies. The project supports Python 3.8.1 and higher.

## Run the tests

```sh
uv run --group test pytest tests
```

Run the integration tests with XNAT, using `xnat4tests`, with:

```sh
uv run --group test pytest tests --runint
```

They also run on every pull request.

To open a shell in the Python environment, run `uv run --group test bash` (or your shell of choice).

## Test against a local FAIR Data Point

[`dev-setup/`](dev-setup/README.md) has local FDPs with the Health-RI v2.0.3 and v2.1.0 models to push to.
