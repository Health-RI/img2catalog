import logging
import signal
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import click
import requests
import xnat
from click_option_group import MutuallyExclusiveOptionGroup, RequiredMutuallyExclusiveOptionGroup, optgroup
from pydantic import ValidationError
from rdflib import URIRef
from sempyro.hri_dcat import HRICatalog
from xnat import XNATSession

from img2catalog import log
from img2catalog.__about__ import __version__
from img2catalog.configmanager import load_img2catalog_configuration
from img2catalog.const import (
    EGA_API_URL_ENV,
    EGA_DEFAULT_API_URL,
    FDP_API_KEY_ENV,
    FDP_PASS_ENV,
    FDP_SERVER_ENV,
    FDP_USER_ENV,
    SPARQL_ENV,
    SPARQL_PASS_ENV,
    SPARQL_USER_ENV,
    XNAT_HOST_ENV,
    XNAT_PASS_ENV,
    XNAT_USER_ENV,
    XNATPY_HOST_ENV,
)
from img2catalog.inputs.config import ConfigInput
from img2catalog.inputs.csv_reader import filter_by_unique_individuals, read_csv
from img2catalog.inputs.ega import fetch_ega_datasets
from img2catalog.inputs.ega_strategies import ids_from_dac_emails, ids_from_dacs, ids_from_dataset_ids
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
from img2catalog.outputs.fdp import FDPError, FDPOutput, open_new_report, write_report
from img2catalog.outputs.rdf import RDFOutput

logger = logging.getLogger(__name__)


def __connect_xnat(server: str, username: str, password: str) -> XNATSession:
    """This function collects credentials and connects to XNAT

    Parameters
    ----------
    server : str
        XNAT server to connect (including https://)
    username: str
        Username of XNAT user
    password: str
         Password of XNAT user

    Returns
    -------
    XNATSession
    """

    logger.debug("Connecting to server %s using username %s", server, username)

    return xnat.connect(server=server, user=username, password=password)


@click.group(invoke_without_command=True)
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
    help=f"Username to use, leave empty to use netrc entry or anonymous login or environment variable {XNAT_USER_ENV}.",
)
@click.option(
    "-p",
    "--password",
    type=str,
    default=None,
    envvar=XNAT_PASS_ENV,
    help=(
        "Password to use with the username, leave empty when using netrc. If a"
        " username is given and no password or environment variable, there will be a prompt on the console"
        f" requesting the password. Environment variable: {XNAT_PASS_ENV}"
    ),
)
@click.pass_context
def input_xnat(ctx: click.Context, server: str, username: str, password: str):
    """Extract metadata from the projects on an XNAT server."""
    config = ctx.obj["config"]
    # If username is not environment variable and password is, that's usually not intended
    # Thus we clear password so xnatpy can deal with it
    if (
        ctx.get_parameter_source("username") != click.core.ParameterSource.ENVIRONMENT
        and ctx.get_parameter_source("password") == click.core.ParameterSource.ENVIRONMENT
    ):
        password = None

    ctx.obj["xnat_conn"] = __connect_xnat(server, username, password)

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


@click.option("-f", "--fdp", envvar=FDP_SERVER_ENV, type=str, required=True, help="URL of FDP to push datasets to")
@click.option("-u", "--username", envvar=FDP_USER_ENV, type=str, help="Username of FDP to push to")
@click.option("-p", "--password", envvar=FDP_PASS_ENV, type=str, help="Password of FDP to push to")
@click.option(
    "--api-key",
    envvar=FDP_API_KEY_ENV,
    type=str,
    help=(
        "API key of the FDP to push to, instead of --username and --password. Prefer the environment variable "
        f"{FDP_API_KEY_ENV}, as arguments are visible to other users of the machine."
    ),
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
    envvar=SPARQL_ENV,
    type=URIRef,
    help=" URL of SPARQL endpoint of FDP, used for querying which records to update",
)
@click.option(
    "--sparql-username",
    envvar=SPARQL_USER_ENV,
    type=str,
    default=None,
    help=(
        "Username of the SPARQL endpoint (e.g. GraphDB), sent with HTTP Basic auth. Not the FDP login. "
        "Requires an HTTPS SPARQL URL."
    ),
)
@click.option(
    "--sparql-password",
    envvar=SPARQL_PASS_ENV,
    type=str,
    default=None,
    help="Password of the SPARQL endpoint",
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
@click.option(
    "--report",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    callback=lambda _ctx, _param, value: check_report_path(value),
    metavar="PATH",
    help=(
        "Write a CSV file to this path with one row per dataset: its title, source_identifier (the identifier it was "
        "pushed with), identifier (the identifier it has in the FDP), status (created, updated, failed or "
        "identifier-not-set), fdp_uri and error. The path is required, its folder must exist and the file must not "
        "exist yet. It is also written when datasets fail to push."
    ),
)
@mapping_xnat_healthriv2.command(name="fdp")
@click.pass_context
def output_fdp(
    ctx: click.Context,
    fdp: str,
    username: Optional[str],
    password: Optional[str],
    api_key: Optional[str],
    catalog: URIRef,
    update_catalog: bool,
    sparql: str,
    sparql_username: str,
    sparql_password: str,
    identifier_from_fdp: bool,
    report: Optional[Path],
):
    """Push metadata to a FAIR Data Point (FDP): the Catalog, Datasets and Distributions."""
    config = ctx.obj["config"]
    mapped_objects = ctx.obj["mapped_objects"]

    if api_key and (username or password):
        raise click.UsageError("Give either --api-key, or --username and --password, not both.")
    if not api_key and not (username and password):
        raise click.UsageError("Give --api-key, or both --username and --password, to log in to the FDP.")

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
            fdp_api_key=api_key,
        )
        if report is None:
            fdp_output.push_to_fdp(mapped_objects)
        else:
            _push_with_report(fdp_output, mapped_objects, report)
    except FDPError as e:
        # Exit with an error, so that scripts and schedulers notice that the FDP is not up to date
        raise click.ClickException(str(e)) from e


# How click names the --report option in its error messages
REPORT_OPTION_HINT = "'--report'"


def check_report_path(report: Optional[Path]) -> Optional[Path]:
    """Check the path given with --report before anything is pushed (or the FDP is logged in to).

    The path is required: click takes the word after --report as its value even when it is another option, so e.g.
    `--report --identifier-from-fdp` would otherwise write the report to a file named "--identifier-from-fdp" and
    leave the identifiers as they are.
    """
    if report is None:
        return None
    text = str(report)
    if not text.strip() or text.startswith("-"):
        raise click.BadParameter(
            f"needs the path of the report file, not {text!r} (e.g. --report report.csv)", param_hint=REPORT_OPTION_HINT
        )
    if report.exists():
        raise click.BadParameter(
            f"the report file {report} already exists (e.g. from an earlier run, possibly one that was stopped); give "
            "another path, or remove it first if it is no longer needed",
            param_hint=REPORT_OPTION_HINT,
        )
    folder = report.parent
    if not folder.is_dir():
        raise click.BadParameter(
            f"the folder {folder} of the report file does not exist", param_hint=REPORT_OPTION_HINT
        )
    return report


def _push_with_report(fdp_output: FDPOutput, mapped_objects: Dict, report: Path) -> None:
    """Push to the FDP and write the report of the push, also when the push fails.

    When the push failed and the report cannot be written either, the error of the push is raised and the error of the
    report is logged, so the error of the push is not hidden.
    """
    try:
        # Created before pushing, and never overwriting a file: an earlier report (e.g. one with identifiers still to
        # be written back to the source) is kept, and a path that cannot be written stops the run before anything is
        # pushed
        report_file = open_new_report(report)
    except FileExistsError as e:
        raise click.ClickException(
            f"The report file {report} already exists (e.g. from an earlier run, possibly one that was stopped); give "
            "another path, or remove it first if it is no longer needed"
        ) from e
    except OSError as e:
        raise click.ClickException(f"Cannot write the report file {report}: {e}") from e

    sigterm = _SigtermState()
    try:
        with _stop_on_sigterm(sigterm):
            fdp_output.push_to_fdp(mapped_objects)
    except BaseException as e:
        try:
            _write_report(fdp_output, report_file, report)
        except Exception:  # logged, so the error of the push is raised
            logger.exception("The report could not be written")
        if sigterm.received:
            raise click.ClickException(
                "Stopped by SIGTERM: the push was stopped, and the report lists how far it got"
            ) from e
        raise
    try:
        _write_report(fdp_output, report_file, report)
    except OSError as e:
        raise click.ClickException(str(e)) from e


class _SigtermState:
    """Whether the process got SIGTERM (e.g. from a scheduler or container stop) while pushing."""

    received = False


@contextmanager
def _stop_on_sigterm(state: _SigtermState):
    """Stop the push on SIGTERM like on Ctrl-C (KeyboardInterrupt), so the report is still written.

    By default SIGTERM ends the process at once, which would leave an empty report file. A KeyboardInterrupt is not an
    Exception, so the push stops instead of going on with the next record. SIGKILL cannot be handled.
    """
    if threading.current_thread() is not threading.main_thread():
        # Signal handlers can only be set from the main thread
        yield
        return

    def terminate(signum, frame):
        state.received = True
        raise KeyboardInterrupt("Stopped by SIGTERM")

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _write_report(fdp_output: FDPOutput, report_file, report: Path) -> None:
    """Write the report to the file that was created for it, and remove the file when that fails.

    A partly written report would otherwise look complete, and keep the next run with the same path from starting.
    """
    try:
        with report_file:
            write_report(fdp_output.report, report_file)
    except Exception as e:
        try:
            report.unlink()
            removed = " (the partly written file is removed)"
        except OSError:
            removed = ""
        raise OSError(f"Could not write the report file {report}{removed}: {e}") from e
    logger.info("Wrote the report of %d dataset(s) to %s", len(fdp_output.report), report)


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
    help=f"Username to use, leave empty to use netrc entry or anonymous login or environment variable {XNAT_USER_ENV}.",
)
@click.option(
    "-p",
    "--password",
    type=str,
    default=None,
    envvar=XNAT_PASS_ENV,
    help=(
        "Password to use with the username, leave empty when using netrc. If a"
        " username is given and no password or environment variable, there will be a prompt on the console"
        f" requesting the password. Environment variable: {XNAT_PASS_ENV}"
    ),
)
@click.pass_context
def input_xnat_project(ctx: click.Context, project_id: str, server: str, username: str, password: str):
    """Extract metadata from one XNAT project.

    The XNAT project is specified by project ID."""
    config = ctx.obj["config"]
    # If username is not environment variable and password is, that's usually not intended
    # Thus we clear password so xnatpy can deal with it
    if (
        ctx.get_parameter_source("username") != click.core.ParameterSource.ENVIRONMENT
        and ctx.get_parameter_source("password") == click.core.ParameterSource.ENVIRONMENT
    ):
        password = None

    ctx.obj["xnat_conn"] = __connect_xnat(server, username, password)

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
@optgroup(
    "Datasets to import",
    cls=RequiredMutuallyExclusiveOptionGroup,
    help="Choose the EGA datasets in exactly one of these ways.",
)
@optgroup.option(
    "-a",
    "--dataset-id",
    "dataset_ids",
    type=str,
    multiple=True,
    help="EGA dataset to import (e.g. EGAD00001005083). Can be repeated to import multiple datasets.",
)
@optgroup.option(
    "--dac",
    "dac_ids",
    type=str,
    multiple=True,
    help="EGA DAC (e.g. EGAC00001001143) whose datasets to import. Can be repeated.",
)
@optgroup.option(
    "--dac-email",
    "dac_email_domains",
    type=str,
    multiple=True,
    help=(
        "Email domain (e.g. radboudumc.nl or .nl): import the datasets of every EGA DAC with a contact email in this "
        "domain or one of its subdomains. Can be repeated."
    ),
)
@click.option(
    "--api-url",
    envvar=EGA_API_URL_ENV,
    type=str,
    default=EGA_DEFAULT_API_URL,
    help=f"Base URL of the EGA metadata API. Defaults to {EGA_DEFAULT_API_URL}.",
)
@click.pass_context
def input_ega(ctx: click.Context, dataset_ids: tuple, dac_ids: tuple, dac_email_domains: tuple, api_url: str):
    """Extract dataset metadata from the EGA (European Genome-phenome Archive) metadata API."""
    if dataset_ids:
        selection = f"dataset IDs {', '.join(dataset_ids)}"
        requested_ids = ids_from_dataset_ids(dataset_ids)
    else:
        try:
            if dac_ids:
                selection = f"DACs {', '.join(dac_ids)}"
                requested_ids = ids_from_dacs(dac_ids, api_url)
            else:
                selection = f"DAC email domains {', '.join(dac_email_domains)}"
                requested_ids = ids_from_dac_emails(dac_email_domains, api_url)
        except requests.RequestException as e:
            raise click.ClickException(f"Could not look up the EGA datasets of the {selection}: {e}") from e
        if not requested_ids:
            raise click.ClickException(f"No EGA datasets found for the {selection}")
    logger.info("Importing %d EGA datasets chosen by %s", len(requested_ids), selection)

    ega_datasets = fetch_ega_datasets(requested_ids, api_url)
    if not ega_datasets:
        raise click.ClickException("None of the requested EGA datasets could be fetched")
    ctx.obj["unmapped_objects"] = {"dataset": ega_datasets}
    # Datasets that could not be fetched fail the run after the others are mapped (see report_skipped_ega_datasets)
    fetched_ids = {ega_dataset.get("accession_id") for ega_dataset in ega_datasets}
    ctx.obj["skipped_ega_datasets"] = [dataset_id for dataset_id in requested_ids if dataset_id not in fetched_ids]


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
