import ctypes
import logging
import os
import sys
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import click
import xnat
from click_option_group import MutuallyExclusiveOptionGroup, optgroup
from pydantic import ValidationError
from rdflib import URIRef
from sempyro.hri_dcat import HRICatalog
from xnat import XNATSession

from img2catalog import log
from img2catalog.__about__ import __version__
from img2catalog.configmanager import load_img2catalog_configuration
from img2catalog.const import (
    EGA_API_URL_ENV,
    EGA_API_URL_SHORT_ENV,
    EGA_DEFAULT_API_URL,
    FDP_PASS_ENV,
    FDP_PASS_SHORT_ENV,
    FDP_SERVER_ENV,
    FDP_SERVER_SHORT_ENV,
    FDP_USER_ENV,
    FDP_USER_SHORT_ENV,
    SPARQL_ENV,
    SPARQL_PASS_ENV,
    SPARQL_PASS_SHORT_ENV,
    SPARQL_SHORT_ENV,
    SPARQL_USER_ENV,
    SPARQL_USER_SHORT_ENV,
    XNAT_HOST_ENV,
    XNAT_PASS_ENV,
    XNAT_USER_ENV,
    XNATPY_HOST_ENV,
)
from img2catalog.inputs.config import ConfigInput
from img2catalog.inputs.csv_reader import filter_by_unique_individuals, read_csv
from img2catalog.inputs.ega import fetch_ega_datasets
from img2catalog.inputs.xnat import XNATInput
from img2catalog.mappings.ega import (
    EGAConfigError,
    InvalidEGAValueError,
    MissingEGAValueError,
    get_accession_id,
    get_distribution_code,
    map_ega_to_healthri_dcat_catalog,
    map_ega_to_healthri_dcat_dataset,
    map_ega_to_healthri_dcat_distributions,
)
from img2catalog.mappings.xds import (
    check_column_mapping,
    ensure_unique_identifiers,
    map_xds_to_healthri_dcat_dataset,
)
from img2catalog.mappings.xnat import map_xnat_to_healthriv2
from img2catalog.outputs.fdp import FDPError, FDPOutput
from img2catalog.outputs.rdf import RDFOutput

if sys.platform == "win32":
    import msvcrt

logger = logging.getLogger(__name__)


def __connect_xnat(server: str, username: Optional[str]) -> XNATSession:
    """This function collects credentials and connects to XNAT

    The password is read from the environment variable. When it is not set, xnatpy uses the .netrc login or, when a
    username is given, prompts for the password without showing it.

    Parameters
    ----------
    server : str
        XNAT server to connect (including https://)
    username: str
        Username of XNAT user

    Returns
    -------
    XNATSession
    """

    logger.debug("Connecting to server %s using username %s", server, username)

    try:
        return xnat.connect(server=server, user=username, password=os.environ.get(XNAT_PASS_ENV) or None)
    except EOFError as e:
        # getpass raises EOFError when there is no terminal to prompt for the password, e.g. a scheduled Docker run
        raise click.ClickException(
            f"No XNAT password for user '{username}': set {XNAT_PASS_ENV} or add a .netrc login"
        ) from e


# Password arguments that were removed, as a password on the command line is saved in the shell history
_REMOVED_PASSWORD_ARGUMENTS = {
    "-p": f"{FDP_PASS_SHORT_ENV} (FDP) or {XNAT_PASS_ENV} (XNAT)",
    "--password": f"{FDP_PASS_SHORT_ENV} (FDP) or {XNAT_PASS_ENV} (XNAT)",
    "--sparql-password": SPARQL_PASS_SHORT_ENV,
}


def _find_removed_password_argument(args: Sequence[str]) -> Optional[str]:
    """Return the removed password argument in the command line arguments, or None"""
    for arg in args:
        if arg == "--":
            break
        name = arg.split("=", 1)[0] if arg.startswith("--") else arg[:2]
        if name in _REMOVED_PASSWORD_ARGUMENTS:
            return name
    return None


def _load_dotenv(path: Path) -> None:
    """Set the variables of a .env file (KEY=value lines) that are not set in the environment yet.

    Variables set in the environment take precedence, so the .env file only fills in what is missing.
    """
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (part.strip() for part in line.split("=", 1))
        if key.startswith("export "):
            key = key[len("export ") :].strip()
        for quote in ('"', "'"):
            if len(value) > 1 and value.startswith(quote) and value.endswith(quote):
                value = value[1:-1]
                break
        if key and value and not os.environ.get(key):
            os.environ[key] = value


class Img2CatalogGroup(click.Group):
    """Loads the .env file of the current directory, and rejects the removed password arguments before any command runs.

    The commands are chained, so the options of the output are only parsed after the input has extracted the
    metadata. Checking all arguments up front makes sure nothing is extracted or pushed.
    """

    def main(self, *args, **kwargs):
        # Before the options are parsed, as they are read from the environment variables
        _load_dotenv(Path.cwd() / ".env")
        return super().main(*args, **kwargs)

    def parse_args(self, ctx: click.Context, args: List[str]) -> List[str]:
        removed = _find_removed_password_argument(args)
        if removed:
            raise click.UsageError(
                f"{removed} is no longer supported: passwords given on the command line are saved in your shell "
                f"history. Set {_REMOVED_PASSWORD_ARGUMENTS[removed]}, or leave it out to be prompted for the "
                "password.",
                ctx=ctx,
            )
        return super().parse_args(ctx, args)


def _is_terminal() -> bool:
    """Whether img2catalog runs in a terminal, so the user can be prompted"""
    if not sys.stdin.isatty():
        return False
    if sys.platform == "win32":
        # On Windows the NUL device also counts as a TTY, while only a console can be prompted
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(ctypes.c_ulong())))
    return True


def _get_password(env_names: Sequence[str], prompt: str) -> Optional[str]:
    """Return the password from the first environment variable set, else prompt for it in a terminal, else None"""
    for env_name in env_names:
        password = os.environ.get(env_name)
        if password:
            return password
    if _is_terminal():
        return click.prompt(prompt, hide_input=True)
    return None


@click.group(cls=Img2CatalogGroup, invoke_without_command=True)
# wontfix
# https://github.com/pallets/click/issues/714
@click.option(
    "-c",
    "--config",
    default=None,
    type=click.Path(exists=True, path_type=Path, readable=True),
    help="Configuration file to use. If not set, will use ~/.img2catalog/config.toml if it exists.",
)
@click.option("-v", "--verbose", is_flag=True, default=False, help="Enables debugging mode.")
@click.option(
    "-l",
    "--logfile",
    default="./img2catalog.log",
    type=click.Path(file_okay=True, dir_okay=False, path_type=Path, writable=True),
    help="Path of logfile to use. Default is img2catalog.log in current directory",
)
@optgroup(cls=MutuallyExclusiveOptionGroup)
@optgroup.option(
    # Both opt-in and opt-out at the same time is not very logical, so it is not allowed.
    "--optin",
    type=str,
    help="Opt-in keyword. If set, only projects with this keyword will be included",
    default=None,
)
@optgroup.option(
    "--optout", type=str, help="Opt-out keyword. If set, projects with this keyword will be excluded", default=None
)
@click.pass_context
@click.version_option(__version__)
def cli_click(
    ctx: click.Context,
    config: click.Path,
    verbose: bool,
    logfile: click.Path,
    optin: str,
    optout: str,
    **kwargs,
):
    """Extract metadata from an imaging data repository."""
    ctx.ensure_object(dict)
    log.add_file_handler(logfile)
    logger.info("======= img2catalog New Run ========")
    if verbose:
        log.setLevel(logging.DEBUG)
        logger.debug("Verbose mode enabled")

    config = load_img2catalog_configuration(config)

    if optin or optout:
        config["img2catalog"]["optin"] = optin
        config["img2catalog"]["optout"] = optout

    ctx.obj["config"] = config


@click.group(name="xnat")
@click.option(
    "-s",
    "--server",
    type=str,
    envvar=[XNATPY_HOST_ENV, XNAT_HOST_ENV],
    required=True,
    help=(
        "URI of the server to connect to (including http:// or https://). If not set, will use"
        f" environment variables {XNATPY_HOST_ENV} or {XNAT_HOST_ENV}."
    ),
)
@click.option(
    "-u",
    "--username",
    type=str,
    default=None,
    envvar=XNAT_USER_ENV,
    help=(
        f"Username to use, leave empty to use netrc entry or anonymous login or environment variable {XNAT_USER_ENV}."
        f" The password is read from {XNAT_PASS_ENV}, the netrc entry or prompted for."
    ),
)
@click.pass_context
def input_xnat(ctx: click.Context, server: str, username: str):
    """Extract metadata from the projects on an XNAT server."""
    config = ctx.obj["config"]
    ctx.obj["xnat_conn"] = __connect_xnat(server, username)

    with ctx.obj["xnat_conn"] as session:
        logger.debug("Connected to XNAT server")
        xnat_input = XNATInput(config, session)
        config_input = ConfigInput(config)
        unmapped_objects = xnat_input.get_and_update_metadata(config_input)
    ctx.obj["unmapped_objects"] = unmapped_objects


cli_click.add_command(input_xnat)


@click.group("map-xnat-hriv2")
@click.pass_context
def mapping_xnat_healthriv2(ctx: click.Context):
    """Map metadata from XNAT to the Health-RI v2 model."""
    unmapped_objects = ctx.obj["unmapped_objects"]

    mapped_objects = map_xnat_to_healthriv2(unmapped_objects)

    ctx.obj["mapped_objects"] = mapped_objects


input_xnat.add_command(mapping_xnat_healthriv2)


@mapping_xnat_healthriv2.command(name="rdf")
@click.option(
    "-o",
    "--output",
    "output",
    default=None,
    type=click.Path(writable=True, dir_okay=False),
    help="Destination file to write output to. If not set, the script will print serialized output to stdout.",
)
@click.option(
    "-f",
    "--format",
    default="turtle",
    type=click.Choice(
        ["xml", "n3", "turtle", "nt", "pretty-xml", "trix", "trig", "nquads", "json-ld", "hext"], case_sensitive=False
    ),
    help=(
        "The format that the output should be written in. This value references a"
        " Serializer plugin in RDFlib. Supportd values are: "
        ' "xml", "n3", "turtle", "nt", "pretty-xml", "trix", "trig", "nquads",'
        ' "json-ld" and "hext". Defaults to "turtle".'
    ),
)
@click.pass_context
def output_rdf(ctx: click.Context, output: click.Path, format: str):
    """Serialize metadata to RDF, either to file or stdout."""
    config = ctx.obj["config"]
    mapped_objects = ctx.obj["mapped_objects"]

    rdf_output = RDFOutput(config, format)

    if output:
        rdf_output.to_file(mapped_objects, output)

    else:
        rdf_output.to_stdout(mapped_objects)


@click.option(
    "-f",
    "--fdp",
    envvar=[FDP_SERVER_ENV, FDP_SERVER_SHORT_ENV],
    type=str,
    required=True,
    help="URL of FDP to push datasets to",
)
@click.option(
    "-u",
    "--username",
    envvar=[FDP_USER_ENV, FDP_USER_SHORT_ENV],
    type=str,
    required=True,
    help=f"Username of FDP to push to. The password is read from {FDP_PASS_SHORT_ENV} or prompted for.",
)
@click.option(
    "-c",
    "--catalog",
    default=None,
    type=URIRef,
    help=(
        "URI of an existing catalog in the FDP where datasets will be placed in. When not given, the Catalog of the "
        "mapping (EGA, XNAT) is found in the FDP by its title, or created. Required when the mapping has no Catalog "
        "(XDS), unless set as 'catalog' in the [fdp] configuration."
    ),
)
@click.option(
    "--update-catalog",
    is_flag=True,
    default=False,
    help=(
        "Update the existing catalog (given with -c, or found by its title) with the Catalog of the mapping "
        "(EGA, XNAT), replacing its metadata."
    ),
)
@click.option(
    "-s",
    "--sparql",
    envvar=[SPARQL_ENV, SPARQL_SHORT_ENV],
    type=URIRef,
    help=" URL of SPARQL endpoint of FDP, used for querying which records to update",
)
@click.option(
    "--sparql-username",
    envvar=[SPARQL_USER_ENV, SPARQL_USER_SHORT_ENV],
    type=str,
    default=None,
    help=(
        "Username of the SPARQL endpoint (e.g. GraphDB), sent with HTTP Basic auth. Not the FDP login. "
        f"Requires an HTTPS SPARQL URL. The password is read from {SPARQL_PASS_SHORT_ENV} or prompted for."
    ),
)
@click.option(
    "--identifier-from-fdp",
    is_flag=True,
    default=False,
    help=(
        "Set the identifier of every dataset that is created in the FDP to the URI the FDP gives it. The URI is only "
        "known after the FDP has created the dataset, so it is updated right after. Datasets that already are in the "
        "FDP and are updated are left as they are."
    ),
)
@mapping_xnat_healthriv2.command(name="fdp")
@click.pass_context
def output_fdp(
    ctx: click.Context,
    fdp: str,
    username: str,
    catalog: URIRef,
    update_catalog: bool,
    sparql: str,
    sparql_username: str,
    identifier_from_fdp: bool,
):
    """Push metadata to a FAIR Data Point (FDP): the Catalog, Datasets and Distributions."""
    config = ctx.obj["config"]
    mapped_objects = ctx.obj["mapped_objects"]

    password = _get_password([FDP_PASS_ENV, FDP_PASS_SHORT_ENV], "FDP password")
    if not password:
        raise click.ClickException(
            f"No FDP password: set {FDP_PASS_SHORT_ENV}, or run img2catalog in a terminal to be prompted for it"
        )
    sparql_password = None
    if sparql and sparql_username:
        sparql_password = _get_password([SPARQL_PASS_ENV, SPARQL_PASS_SHORT_ENV], "SPARQL password")
        if not sparql_password:
            raise click.ClickException(
                f"No SPARQL password for user '{sparql_username}': set {SPARQL_PASS_SHORT_ENV}, or run img2catalog "
                "in a terminal to be prompted for it"
            )

    if identifier_from_fdp and "identifier" in (config.get("xds", {}).get("column_mapping") or {}).values():
        logger.warning(
            "--identifier-from-fdp replaces the identifiers from the column mapped to 'identifier' of the datasets "
            "that are created, so a rerun does not find them by those identifiers"
        )

    try:
        fdp_output = FDPOutput(
            config,
            fdp,
            username,
            password,
            catalog_uri=catalog,
            sparql=sparql,
            update_catalog=update_catalog,
            sparql_username=sparql_username,
            sparql_password=sparql_password,
            identifier_from_fdp=identifier_from_fdp,
        )
        fdp_output.push_to_fdp(mapped_objects)
    except FDPError as e:
        # Exit with an error, so that scripts and schedulers notice that the FDP is not up to date
        raise click.ClickException(str(e)) from e


@click.group(name="xnat-project")
@click.argument("project_id", default=None, type=str)
@click.option(
    "-s",
    "--server",
    type=str,
    envvar=[XNATPY_HOST_ENV, XNAT_HOST_ENV],
    required=True,
    help=(
        "URI of the server to connect to (including http:// or https://). If not set, will use"
        f" environment variables {XNATPY_HOST_ENV} or {XNAT_HOST_ENV}."
    ),
)
@click.option(
    "-u",
    "--username",
    type=str,
    default=None,
    envvar=XNAT_USER_ENV,
    help=(
        f"Username to use, leave empty to use netrc entry or anonymous login or environment variable {XNAT_USER_ENV}."
        f" The password is read from {XNAT_PASS_ENV}, the netrc entry or prompted for."
    ),
)
@click.pass_context
def input_xnat_project(ctx: click.Context, project_id: str, server: str, username: str):
    """Extract metadata from one XNAT project.

    The XNAT project is specified by project ID."""
    config = ctx.obj["config"]
    ctx.obj["xnat_conn"] = __connect_xnat(server, username)

    with ctx.obj["xnat_conn"] as session:
        project = session.projects[project_id]
        logger.debug("Connected to XNAT server")
        xnat_input = XNATInput(config, session)
        config_input = ConfigInput(config)

        xnat_catalog = xnat_input.get_metadata_catalogs()
        config_catalog = config_input.get_metadata_concept("catalog")
        xnat_catalog = config_input.update_metadata(xnat_catalog, config_catalog)

        xnat_datasets = [xnat_input.project_to_dataset(project)]
        config_dataset = config_input.get_metadata_concept("dataset")
        xnat_datasets = config_input.update_metadata(xnat_datasets, config_dataset)

    unmapped_objects = {"catalog": xnat_catalog, "dataset": xnat_datasets}
    ctx.obj["unmapped_objects"] = unmapped_objects


cli_click.add_command(input_xnat_project)
input_xnat_project.add_command(mapping_xnat_healthriv2)


@click.group(name="xds")
@click.option(
    "--input", type=click.Path(exists=True, path_type=Path), required=True, help="Path to the XDS CSV data file."
)
@click.pass_context
def input_xds(ctx: click.Context, input: Path):
    """Extract metadata from an XDS CSV file."""
    config = ctx.obj["config"]
    csv_rows = read_csv(input)
    check_column_mapping(csv_rows, config)
    csv_rows = filter_by_unique_individuals(csv_rows, config)
    ctx.obj["unmapped_objects"] = {"dataset": csv_rows}


cli_click.add_command(input_xds)


@click.group(name="map-xds")
@click.pass_context
def mapping_xds(ctx: click.Context):
    """Map metadata from XDS to the Health-RI model."""
    config = ctx.obj["config"]
    unmapped_objects = ctx.obj["unmapped_objects"]

    datasets = []
    for _i, row in unmapped_objects["dataset"].iterrows():
        try:
            dataset = map_xds_to_healthri_dcat_dataset(row, config)
        except ValueError as e:
            raise click.ClickException(str(e)) from e
        datasets.append({"uri": URIRef(f"http://img2catalog.internal/dataset/{uuid.uuid4()}"), "model_object": dataset})

    try:
        ensure_unique_identifiers([dataset["model_object"] for dataset in datasets])
    except ValueError as e:
        raise click.ClickException(str(e)) from e

    ctx.obj["mapped_objects"] = {"dataset": datasets}


input_xds.add_command(mapping_xds)
mapping_xds.add_command(output_rdf)
mapping_xds.add_command(output_fdp)


@click.group(name="ega")
@click.option(
    "-a",
    "--dataset-id",
    "dataset_ids",
    type=str,
    multiple=True,
    required=True,
    help="EGA dataset dataset to import (e.g. EGAD00001005083). Can be repeated to import multiple datasets.",
)
@click.option(
    "--api-url",
    envvar=[EGA_API_URL_ENV, EGA_API_URL_SHORT_ENV],
    type=str,
    default=EGA_DEFAULT_API_URL,
    help=f"Base URL of the EGA metadata API. Defaults to {EGA_DEFAULT_API_URL}.",
)
@click.pass_context
def input_ega(ctx: click.Context, dataset_ids: tuple, api_url: str):
    """Extract dataset metadata from the EGA (European Genome-phenome Archive) metadata API."""
    ega_datasets = fetch_ega_datasets(list(dataset_ids), api_url)
    if not ega_datasets:
        raise click.ClickException("None of the requested EGA datasets could be fetched")
    ctx.obj["unmapped_objects"] = {"dataset": ega_datasets}
    # Datasets that could not be fetched fail the run after the others are mapped (see report_skipped_ega_datasets)
    fetched_ids = {ega_dataset.get("accession_id") for ega_dataset in ega_datasets}
    ctx.obj["skipped_ega_datasets"] = [dataset_id for dataset_id in dataset_ids if dataset_id not in fetched_ids]


cli_click.add_command(input_ega)


def _map_ega_dataset(ega_dataset: Dict, config: Dict) -> Optional[Tuple[Dict, List[Dict]]]:
    """Map an EGA dataset and its Distributions, or return None when the dataset is skipped.

    A dataset that cannot be mapped because of its own metadata is skipped with a warning, so the other datasets are
    still mapped. An invalid configuration applies to every dataset, so it fails the run instead.
    """
    try:
        accession_id = get_accession_id(ega_dataset)
    except MissingEGAValueError as e:
        logger.warning("Skipping an EGA dataset: %s", e.args[0])
        return None
    dataset_uri = URIRef(f"http://img2catalog.internal/dataset/{accession_id}")

    try:
        ega_distributions = map_ega_to_healthri_dcat_distributions(ega_dataset, config)

        # One Distribution per file format, identified by the format code and compression (e.g. BIN, TXT-gzip)
        distribution_base_uri = f"http://img2catalog.internal/distribution/{accession_id}/"
        distribution_uris = [
            URIRef(distribution_base_uri + get_distribution_code(distribution)) for distribution in ega_distributions
        ]
        dataset = map_ega_to_healthri_dcat_dataset(ega_dataset, config, distribution_uris)
    except MissingEGAValueError as e:
        logger.warning("Skipping EGA dataset %s: %s", accession_id, e.args[0])
        return None
    except EGAConfigError as e:
        raise click.UsageError(str(e)) from e
    except KeyError as e:
        raise click.UsageError(f"The configuration has no {e}") from e
    except (InvalidEGAValueError, ValidationError) as e:
        # Metadata of this dataset that cannot be mapped, e.g. a list instead of a text, or a value the model refuses.
        # Other errors are bugs in the mapping, which must fail the run instead of skipping the dataset.
        logger.warning("Skipping EGA dataset %s: %s", accession_id, e)
        return None

    distributions = [
        {"uri": distribution_uri, "model_object": distribution, "dataset_uri": dataset_uri}
        for distribution_uri, distribution in zip(distribution_uris, ega_distributions)
    ]
    return {"uri": dataset_uri, "model_object": dataset}, distributions


def _map_ega_catalog(config: Dict, dataset_uris: List[URIRef]) -> HRICatalog:
    """Map the Catalog grouping the EGA datasets. It only uses the configuration, so any error is a usage error."""
    try:
        return map_ega_to_healthri_dcat_catalog(config, dataset_uris)
    except KeyError as e:
        raise click.UsageError(f"The configuration has no {e}") from e
    except (TypeError, ValueError) as e:
        raise click.UsageError(str(e)) from e


@click.group("map-ega-hriv2")
@click.pass_context
def mapping_ega_healthriv2(ctx: click.Context):
    """Map metadata from EGA to the Health-RI model."""
    config = ctx.obj["config"]
    unmapped_objects = ctx.obj["unmapped_objects"]

    datasets = []
    distributions = []
    for ega_dataset in unmapped_objects["dataset"]:
        mapped = _map_ega_dataset(ega_dataset, config)
        if mapped is None:
            ctx.obj["skipped_ega_datasets"].append(ega_dataset.get("accession_id") or "(no accession ID)")
        else:
            datasets.append(mapped[0])
            distributions.extend(mapped[1])

    if not datasets:
        raise click.ClickException("None of the EGA datasets could be mapped, see the warnings above")

    mapped_objects = {"dataset": datasets, "distribution": distributions}

    # A Catalog grouping the EGA datasets is optional, as EGA has no equivalent of it
    if "catalog" in config:
        catalog = _map_ega_catalog(config, [dataset["uri"] for dataset in datasets])
        mapped_objects["catalog"] = [
            {"uri": URIRef("http://img2catalog.internal/catalog/ega"), "model_object": catalog}
        ]

    ctx.obj["mapped_objects"] = mapped_objects


@mapping_ega_healthriv2.result_callback()
@click.pass_context
def report_skipped_ega_datasets(ctx: click.Context, _result):
    """Fail the run after the output is written when datasets were skipped.

    The other datasets are still written or pushed, but a scheduled run must notice that the skipped datasets are
    missing or out of date in the output.
    """
    skipped = ctx.obj["skipped_ega_datasets"]
    if skipped:
        raise click.ClickException(
            f"{len(skipped)} of the requested EGA datasets were skipped, see the warnings above: {', '.join(skipped)}"
        )


input_ega.add_command(mapping_ega_healthriv2)
mapping_ega_healthriv2.add_command(output_rdf)
mapping_ega_healthriv2.add_command(output_fdp)

if __name__ == "__main__":
    cli_click()
