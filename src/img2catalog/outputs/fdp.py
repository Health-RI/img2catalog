import csv
import json
import logging
from collections import Counter
from dataclasses import astuple, dataclass, field, fields, replace
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple, Union
from urllib.parse import urlsplit

from fairclient.fdpclient import FDPClient
from fairclient.sparqlclient import FDPSPARQLClient
from fairclient.utils import rewrite_graph_subject
from rdflib import DCAT, DCTERMS, RDF, Graph, Literal, Namespace, URIRef
from sempyro import LiteralField
from SPARQLWrapper import BASIC
from SPARQLWrapper.SPARQLExceptions import Unauthorized

logger = logging.getLogger(__name__)


class FDPApiKeyClient(FDPClient):
    """An FDP client that authenticates with an API key, which the FDP accepts as a Bearer token, instead of logging in
    with a username and password."""

    def __init__(self, base_url: str, api_key: str):
        super().__init__(base_url, "", api_key)

    def login_fdp(self, username: str, password: str, timeout: float = 60) -> str:  # noqa: ARG002
        """Does not log in: the API key (given as the password) is the token."""
        return password


# FDP hosts on this machine, to which an API key can be sent without HTTPS
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")

FDP_O = Namespace("https://w3id.org/fdp/fdp-o#")
LDP = Namespace("http://www.w3.org/ns/ldp#")

# URIs that img2catalog gives to mapped objects before they get a URI in the FDP
INTERNAL_URI_PREFIX = "http://img2catalog.internal/"

# The FDP links a parent record to its children (e.g. a Catalog to its Datasets) when a child is pushed, and lists them
# with ldp:contains. Updating the parent replaces its metadata, which removes these links, so they are kept when
# updating a record. The FDP also adds the themes of the Datasets of a Catalog to it as dcat:themeTaxonomy.
CHILD_LINKS = {"catalog": DCAT.dataset, "dataset": DCAT.distribution}
FDP_MANAGED = {"catalog": [DCAT.themeTaxonomy]}


# Raised by fairclient when the FDP catalog holds more than one dataset with the identifier that is looked up
DUPLICATE_DATASET_MESSAGE = "More than one result"


class FDPError(RuntimeError):
    """Base of the errors of pushing to the FDP, which the command line reports without a traceback."""


class FDPPushError(FDPError):
    """Pushing one or more records to the FDP failed, after all records were tried."""


class FDPCatalogError(FDPError):
    """The catalog to push the Datasets into is not known or could not be pushed, so nothing is pushed."""


class FDPSPARQLAuthError(FDPError):
    """The SPARQL endpoint refused the query, as it needs (other) credentials than the ones given."""


class FDPSPARQLInsecureError(FDPError):
    """SPARQL credentials were given for an endpoint without HTTPS, where Basic auth would send them in clear text."""


class FDPApiKeyInsecureError(FDPError):
    """An API key was given for an FDP without HTTPS, where the Bearer token would be sent in clear text."""


class FDPRecordOriginError(FDPError):
    """A record found with SPARQL is not on the FDP, so no authenticated request is sent to it."""


def remove_internal_distribution_links(graph: Graph, dataset_uri: URIRef) -> None:
    """Remove the links of a Dataset to Distributions that only have an internal img2catalog URI.

    The FDP links a Dataset to the Distributions pushed into it, so these links would not resolve in the FDP. Links to
    Distributions with an actual URI are kept.
    """
    for distribution in graph.objects(dataset_uri, DCAT.distribution):
        if str(distribution).startswith(INTERNAL_URI_PREFIX):
            graph.remove((dataset_uri, DCAT.distribution, distribution))


def is_duplicate_dataset_error(error: Exception) -> bool:
    """Whether fairclient refused to update a dataset because the FDP catalog holds more than one with its identifier.

    Other ValueErrors can come out of the same call (e.g. a SPARQL endpoint that does not answer with JSON), which
    are not solved by removing datasets from the FDP.
    """
    return isinstance(error, ValueError) and DUPLICATE_DATASET_MESSAGE in str(error)


def escape_sparql_string(text: str) -> str:
    """Escape text for use inside a double-quoted SPARQL string literal.

    fairclient puts the identifier it looks up between double quotes in its query as it is. An identifier from the input
    (e.g. a column of an XDS file) could otherwise end the string and change the query.
    """
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("\b", "\\b")
        .replace("\f", "\\f")
    )


def get_identifier_value(identifier: Union[str, LiteralField, None]) -> Optional[str]:
    """Return the text of a Dataset identifier, which is matched to the identifiers of the datasets in the FDP.

    A mapping can set the identifier as text or as a LiteralField (e.g. EGA); the FDP is queried with the text.
    """
    if isinstance(identifier, LiteralField):
        return identifier.value
    return identifier


# Language of the title that is shown in the report, when a Dataset has titles in more than one language
REPORT_TITLE_LANGUAGE = "en"


def get_title_value(title) -> str:
    """Return the text of a Dataset title, which mappings set as text or (a list of) LiteralFields.

    With titles in more than one language, the English one is used, else the first.
    """
    if isinstance(title, (list, tuple)):
        titles = [t for t in title if t is not None]
        english = [t for t in titles if getattr(t, "language", None) == REPORT_TITLE_LANGUAGE]
        title = (english or titles or [None])[0]
    if isinstance(title, LiteralField):
        title = title.value
    return "" if title is None else str(title)


# A cell starting with one of these is read as a formula by spreadsheet programs such as Excel
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def escape_formula(text: str) -> str:
    """Keep spreadsheet programs from reading a cell as a formula, by starting it with a quote.

    Used for the title and the error: identifiers and URLs are written exactly as they are, so they can be written back
    to the source.
    """
    return f"'{text}" if text.startswith(FORMULA_PREFIXES) else text


def describe_error(error: BaseException) -> str:
    """The message of an error for the report, or its type when it has no message (e.g. KeyboardInterrupt)."""
    return str(error) or type(error).__name__


# Status of a Dataset in the report of a push
STATUS_CREATED = "created"
STATUS_UPDATED = "updated"
STATUS_FAILED = "failed"
# The Dataset was created, but its identifier could not be set to its URL in the FDP, so it kept its source identifier
STATUS_IDENTIFIER_NOT_SET = "identifier-not-set"


@dataclass
class DatasetReportRow:
    """What a push did with one Dataset: one row of the report written with --report."""

    title: str
    source_identifier: str
    identifier: str
    status: str
    fdp_uri: str
    # What went wrong for the Dataset, also when it was created or updated (e.g. it was not published, or one of its
    # Distributions could not be pushed); empty when nothing went wrong
    error: str = ""

    def add_error(self, message: str) -> None:
        self.error = f"{self.error}; {message}" if self.error else message


def write_report(rows: Iterable[DatasetReportRow], report_file) -> None:
    """Write the report of a push as CSV to an open text file.

    The file should be opened with encoding utf-8-sig (UTF-8 with a BOM, so Excel shows accented characters
    correctly) and newline="" (so the csv module controls the line endings).
    """
    writer = csv.writer(report_file)
    writer.writerow([column.name for column in fields(DatasetReportRow)])
    for row in rows:
        writer.writerow(astuple(replace(row, title=escape_formula(row.title), error=escape_formula(row.error))))


def open_new_report(path: Union[str, Path]):
    """Open a new report file for writing; an existing file is never overwritten (FileExistsError)."""
    return Path(path).open("x", encoding="utf-8-sig", newline="")


def warn_about_duplicate_dataset_uris(datasets: List[Dict]) -> None:
    """Warn when Datasets share a URI in the mapping, as their Distributions then all go into the last of them."""
    duplicates = sorted({str(uri) for uri, count in Counter(d["uri"] for d in datasets).items() if count > 1})
    if duplicates:
        logger.warning(
            "More than one Dataset has the URI %s in the mapping; their Distributions are pushed into the last one",
            ", ".join(duplicates),
        )


def _sparql_string(value: str) -> str:
    """Quote a text as a SPARQL string literal."""
    return json.dumps(value, ensure_ascii=False)


@dataclass
class _CatalogPush:
    """How far the push of the mapped Catalog got, for reporting errors."""

    title: str = ""
    # The URI of the catalog in the FDP: given, found by its title, or None when it is to be created
    fdp_uri: Union[str, URIRef, None] = None


@dataclass
class _DatasetPush:
    """How far the push of one Dataset got, for its row in the report."""

    identifier: Optional[str] = None
    # The URI of the existing record that is updated (None when it is created)
    fdp_uri: Optional[str] = None
    created: Optional[bool] = None
    # Whether the record was being written to the FDP
    writing: bool = False
    record_uri: Optional[URIRef] = None
    status: str = STATUS_FAILED
    report_identifier: Optional[str] = None
    errors: List[str] = field(default_factory=list)
    # The URI of the record as soon as the FDP created or updated it, also when the push stops before push_record
    # returns (e.g. an interrupt while publishing it)
    pushed: List[URIRef] = field(default_factory=list)

    def done(self) -> None:
        """The FDP holds the Dataset, with the identifier it was pushed with."""
        self.status = STATUS_CREATED if self.created else STATUS_UPDATED
        self.report_identifier = self.identifier


class FDPOutput:
    """Output class that handles output to a FAIR Data Point (FDP)

    Parameters
    ----------
    config : Dict
        Dictionary containing the contents of the configuration
    fdp : str
        URL to the FDP to push to
    fdp_username: Union[str, None]
        Username for the FDP to push to. Not used with fdp_api_key.
    fdp_password: Union[str, None]
        Password for the FDP to push to. Not used with fdp_api_key.
    catalog_uri: Union[str, None]
        URI of an existing catalog in the FDP to push the Datasets to. Without it, the mapped Catalog is found in the
        FDP by its title, or created.
    sparql: Union[str, None]
        URL to the SparQL endpoint
    sparql_username: Union[str, None]
        Username for the SPARQL endpoint, sent with HTTP Basic auth (e.g. for GraphDB). Not the FDP login. Only
        accepted for an HTTPS endpoint, as Basic auth sends the credentials in clear text.
    sparql_password: Union[str, None]
        Password for the SPARQL endpoint
    update_catalog: bool
        Update the existing catalog (given with catalog_uri, or found by its title) with the mapped Catalog. Off by
        default, as that replaces the metadata of an existing catalog.
    identifier_from_fdp: bool
        Set the identifier of every Dataset that is created in the FDP to its URI in the FDP. The URI is only known once
        the FDP has created the record, so the record is updated right after. Datasets that are updated are left as
        they are.
    fdp_api_key: Union[str, None]
        API key of the FDP, sent as Bearer token instead of logging in with fdp_username and fdp_password.

    """

    def __init__(
        self,
        config: Dict,
        fdp: str,
        fdp_username: Union[str, None] = None,
        fdp_password: Union[str, None] = None,
        catalog_uri: Union[str, None] = None,
        sparql: Union[str, None] = None,
        update_catalog: bool = False,
        sparql_username: Union[str, None] = None,
        sparql_password: Union[str, None] = None,
        identifier_from_fdp: bool = False,
        fdp_api_key: Union[str, None] = None,
    ):
        self.config = config
        self.fdp = fdp
        self.update_catalog = update_catalog
        self.identifier_from_fdp = identifier_from_fdp
        # The records that could not be pushed, which make the push fail after all records were tried
        self.failures: List[str] = []
        # One row per Dataset of the push, in the order of the input, for the report written with --report
        self.report: List[DatasetReportRow] = []
        # The rows of the Datasets pushed so far, by their URI in the mapping, to add the errors of their Distributions
        self._report_rows: Dict[URIRef, DatasetReportRow] = {}
        # The row of the Dataset that push_dataset pushed last
        self._last_report_row: Optional[DatasetReportRow] = None
        self._fdp_origins: Optional[Set[Tuple[str, str]]] = None
        if fdp_api_key:
            fdp_url = urlsplit(self.fdp)
            # The key is sent with every request, so over HTTP anyone on the network can read it (a local FDP is fine)
            if fdp_url.scheme.lower() != "https" and fdp_url.hostname not in LOOPBACK_HOSTS:
                raise FDPApiKeyInsecureError(
                    f"Refusing to send the API key to {self.fdp}: give an HTTPS URL for the FDP"
                )
            self.fdpclient = FDPApiKeyClient(self.fdp, fdp_api_key)
        else:
            self.fdpclient = FDPClient(self.fdp, fdp_username, fdp_password)
        self.sparqlclient = None

        if sparql:
            has_credentials = bool(sparql_username and sparql_password)
            url_protocol = urlsplit(str(sparql)).scheme.lower()
            if has_credentials and url_protocol != "https":
                # Basic auth only encodes the credentials, so over HTTP anyone on the network can read them
                raise FDPSPARQLInsecureError(
                    f"Refusing to send the SPARQL credentials to {sparql}: give an HTTPS URL for the SPARQL endpoint"
                )
            self.sparqlclient = FDPSPARQLClient(sparql)
            if has_credentials:
                self.sparqlclient.sparql.setHTTPAuth(BASIC)
                self.sparqlclient.sparql.setCredentials(sparql_username, sparql_password)

        self.catalog_uri = catalog_uri
        if not self.catalog_uri:
            self.catalog_uri = self.config["fdp"].get("catalog", None) if "fdp" in self.config else None
        if isinstance(self.catalog_uri, str):
            self.catalog_uri = URIRef(self.catalog_uri)

    def push_to_fdp(self, input_obj: Dict[str, List[Dict]]) -> None:
        """Push the Catalog, Datasets and Distributions to a FAIR Data Point

        The Catalog is pushed first, then the Datasets into it, then the Distributions into their Dataset. Contact
        points (vcard:Kind) and other nested classes are pushed as part of the record they belong to.

        A record already in the FDP is updated instead of added again, so rerunning a push keeps the FDP up to date: a
        Dataset is found by its identifier within the Catalog, a Distribution by its format and compression within its
        Dataset, and a Catalog by its title (unless an existing catalog is given). This needs the SPARQL endpoint of the
        FDP.

        Parameters
        ----------
        input_obj: Dict[str, List[Dict]]
            Dictionary with a list of Health-RI concept objects per concept type

        """
        self.failures = []
        self.report = []
        self._report_rows = {}
        if not self.sparqlclient:
            logger.warning(
                "No SPARQL endpoint set: existing records in the FDP cannot be found, so every push adds them again"
            )

        datasets = input_obj.get("dataset") or []
        warn_about_duplicate_dataset_uris(datasets)
        # The row of each Dataset by its position in the input, so Datasets with the same URI each get their own row
        rows: Dict[int, DatasetReportRow] = {}
        not_pushed = "not pushed, as the push stopped before it"
        try:
            catalog_errors: List[str] = []
            try:
                catalog_uri = self.push_catalog(input_obj.get("catalog") or [], datasets, catalog_errors)
            except FDPError as e:
                not_pushed = f"not pushed, as there is no catalog to push it into: {e}"
                raise
            fdp_datasets = self._push_datasets(datasets, catalog_uri, catalog_errors, rows)
            self._push_distributions(input_obj.get("distribution") or [], fdp_datasets)
        finally:
            self._complete_report(datasets, rows, not_pushed)

        if self.failures:
            raise FDPPushError(
                f"{len(self.failures)} record(s) could not be pushed to the FDP: {'; '.join(self.failures)}"
            )

    def _push_datasets(
        self, datasets: List[Dict], catalog_uri: URIRef, catalog_errors: List[str], rows: Dict[int, DatasetReportRow]
    ) -> Dict[URIRef, URIRef]:
        """Push the Datasets into the catalog, keep their rows by position, and return their URIs in the FDP."""
        fdp_datasets = {}
        for index, dataset in enumerate(datasets):
            self._last_report_row = None
            try:
                fdp_uri = self.push_dataset(dataset, catalog_uri)
            finally:
                self._keep_dataset_row(index, rows, catalog_uri, catalog_errors)
            if fdp_uri is not None:
                fdp_datasets[dataset["uri"]] = fdp_uri
        return fdp_datasets

    def _keep_dataset_row(
        self, index: int, rows: Dict[int, DatasetReportRow], catalog_uri: URIRef, catalog_errors: List[str]
    ) -> None:
        """Keep the row of the Dataset that was just pushed, with what went wrong with its catalog."""
        row = self._last_report_row
        if row is None:
            return
        rows[index] = row
        # What went wrong with the catalog the Dataset is in, e.g. it is a draft that is not shown
        for error in catalog_errors:
            row.add_error(f"catalog {catalog_uri}: {error}")

    def _push_distributions(self, distributions: List[Dict], fdp_datasets: Dict[URIRef, URIRef]) -> None:
        """Push the Distributions into their Datasets in the FDP; those of Datasets that were not pushed are skipped."""
        for distribution in distributions:
            dataset_uri = fdp_datasets.get(distribution["dataset_uri"])
            if dataset_uri is None:
                logger.warning(
                    "Skipping Distribution %s, as its Dataset was not pushed to the FDP", distribution["uri"]
                )
                continue
            self.push_distribution(distribution, dataset_uri, self._report_rows.get(distribution["dataset_uri"]))

    def _complete_report(self, datasets: List[Dict], rows: Dict[int, DatasetReportRow], not_pushed: str) -> None:
        """Make the report: one row per Dataset, in the order of the input.

        Also when the push stopped early (e.g. no catalog, an unexpected error or an interrupt): the Datasets it did not
        get to are listed as failed, with not_pushed as their error.
        """
        for index, dataset in enumerate(datasets):
            row = rows.get(index)
            if row is None:
                row = self._report_row(dataset, STATUS_FAILED)
                row.add_error(not_pushed)
            self.report.append(row)

    def _origin(self, uri: Union[str, URIRef]) -> Tuple[str, str]:
        parts = urlsplit(str(uri))
        return parts.scheme.lower(), parts.netloc.lower()

    def check_fdp_record_uri(self, uri: Union[str, URIRef]) -> str:
        """Return the URI of a record found with SPARQL, when it is on the FDP itself.

        The FDP client sends its login token with every request, so a record URI from a SPARQL store that points
        somewhere else (e.g. a forged result) must not be used. The FDP is known by the URL it is pushed to, and by the
        URI it gives itself, which differ when the FDP runs behind another address.
        """
        origins = self._fdp_origins
        if origins is None:
            origins = {self._origin(self.fdp)}
            try:
                origins.add(self._origin(self.get_fdp_root()))
                self._fdp_origins = origins
            except FDPError as e:
                # Only the URL that is pushed to is trusted then, which can only refuse records. This is not kept, so
                # the next record tries to read the URI of the FDP again.
                logger.warning("Only accepting records of %s, as the URI of the FDP is not known: %s", self.fdp, e)
        if self._origin(uri) not in origins:
            raise FDPRecordOriginError(f"{uri} found with SPARQL is not a record of the FDP {self.fdp}")
        return str(uri)

    def _fail(self, message: str) -> None:
        """Remember that a record could not be pushed, so the push is reported as failed after all records are tried."""
        self.failures.append(message)

    def push_catalog(
        self, catalogs: List[Dict], datasets: Optional[List[Dict]] = None, errors: Optional[List[str]] = None
    ) -> URIRef:
        """Push the mapped Catalog, and return the URI of the catalog in the FDP to push the Datasets to.

        An existing catalog, given with its URI or found by the title of the mapped Catalog, is only updated with the
        mapped Catalog when update_catalog is set, so the metadata of a catalog maintained otherwise is not replaced.
        When no catalog is given or found, the mapped Catalog is created. It is not created when the Datasets to push
        are already in another catalog of the FDP (see refuse_new_catalog_for_existing_datasets).

        What went wrong with a catalog that the Datasets are still pushed into (it could not be updated or published)
        is added to errors.
        """
        given = self._catalog_without_mapping(catalogs)
        if given is not None:
            return given

        push = _CatalogPush(fdp_uri=self.catalog_uri)
        try:
            return self._push_mapped_catalog(catalogs[0], push, datasets or [], errors)
        except FDPSPARQLAuthError:
            raise
        except Exception as e:
            if not push.fdp_uri:
                raise FDPCatalogError(
                    f"Could not push catalog {push.title!r} to the FDP, so no records are pushed: {e}"
                ) from e
            # The catalog exists, so the datasets can still be pushed into it, but its metadata is not up to date
            logger.warning("Error updating catalog %s in the FDP, pushing the datasets into it: %s", push.fdp_uri, e)
            self._fail(f"catalog {push.fdp_uri}: {e}")
            if errors is not None:
                errors.append(f"not updated: {describe_error(e)}")
            return URIRef(push.fdp_uri)

    def _catalog_without_mapping(self, catalogs: List[Dict]) -> Optional[URIRef]:
        """Return the catalog to push into when the mapped Catalog is not pushed: the mapping has none, or a catalog is
        given and not to be updated. Returns None when the mapped Catalog is pushed."""
        if not catalogs:
            if not self.catalog_uri:
                raise FDPCatalogError(
                    "No catalog URI set to push to: the mapping has no Catalog, so give an existing catalog with -c"
                )
            return self.catalog_uri
        if self.catalog_uri and not self.update_catalog:
            logger.info(
                "Pushing into catalog %s without updating it with the mapped Catalog (use --update-catalog for that)",
                self.catalog_uri,
            )
            return self.catalog_uri
        if not self.catalog_uri and not self.sparqlclient:
            logger.warning(
                "No catalog and no SPARQL endpoint given: the existing catalog cannot be found, so a new catalog with "
                "new datasets is created on every push. Give the catalog with -c or the SPARQL endpoint with -s"
            )
        if len(catalogs) > 1:
            logger.warning("Only the first of %d Catalogs is pushed to the FDP", len(catalogs))
        return None

    def _push_mapped_catalog(
        self, catalog: Dict, push: "_CatalogPush", datasets: List[Dict], errors: Optional[List[str]]
    ) -> URIRef:
        """Push the mapped Catalog, updating the existing catalog push.fdp_uri or the one found by its title.

        push keeps the title and the URI of the catalog in the FDP as soon as they are known, for reporting errors.
        """
        graph = catalog["model_object"].to_graph(catalog["uri"])
        # The FDP links the Catalog to the Datasets pushed into it
        graph.remove((catalog["uri"], DCAT.dataset, None))
        push.title = str(next(iter(graph.objects(catalog["uri"], DCTERMS.title)), ""))
        root = self.get_fdp_root()
        graph.add((catalog["uri"], DCTERMS.isPartOf, root))
        if not push.fdp_uri:
            found = self.find_catalog(push.title, root)
            push.fdp_uri = self.check_fdp_record_uri(found) if found else None
            if push.fdp_uri and not self.update_catalog:
                logger.info(
                    "Pushing into catalog %s found by its title %r, without updating it with the mapped Catalog "
                    "(use --update-catalog for that)",
                    push.fdp_uri,
                    push.title,
                )
                return URIRef(push.fdp_uri)
        if not push.fdp_uri:
            self.refuse_new_catalog_for_existing_datasets(push.title, root, datasets)
        return self.push_record("catalog", graph, catalog["uri"], push.fdp_uri, errors)

    def push_dataset(self, dataset: Dict, catalog_uri: URIRef) -> Optional[URIRef]:
        """Push a Dataset into the catalog in the FDP, and return its URI in the FDP (None when it failed).

        What happened to the Dataset is added to the report of the push.
        """
        push = _DatasetPush()
        try:
            self._push_dataset(dataset, catalog_uri, push)
            return push.record_uri
        except Exception as e:
            self._dataset_push_failed(push, e, catalog_uri)
            return push.record_uri or (push.pushed[0] if push.pushed else None)
        except BaseException as e:
            # E.g. an interrupt: the report is still written, and says where the push of this Dataset stopped
            push.errors.append(f"push stopped: {describe_error(e)}")
            raise
        finally:
            self._keep_report_row(dataset, push)

    def _push_dataset(self, dataset: Dict, catalog_uri: URIRef, push: "_DatasetPush") -> None:
        """Push a Dataset into the catalog in the FDP, keeping in push how far it got."""
        push.identifier = get_identifier_value(dataset["model_object"].identifier)
        graph = dataset["model_object"].to_graph(dataset["uri"])
        # This is FDP specific: Dataset points back to the Catalog
        graph.add((dataset["uri"], DCTERMS.isPartOf, catalog_uri))
        remove_internal_distribution_links(graph, dataset["uri"])
        logger.debug("Going to push %s to FDP", dataset["model_object"].title)
        if self.sparqlclient and push.identifier:
            found = self.find_dataset_uri(escape_sparql_string(push.identifier), catalog_uri)
            push.fdp_uri = self.check_fdp_record_uri(found) if found else None
        push.created = not push.fdp_uri
        # The record is created with this graph, so the graph is kept as it is for setting the identifier
        sent = Graph() + graph if push.created and self.identifier_from_fdp else None
        push.writing = True
        push.record_uri = self.push_record("dataset", graph, dataset["uri"], push.fdp_uri, push.errors, push.pushed)
        # The Dataset is in the FDP now, with the identifier it was pushed with
        push.done()
        if sent is None:
            return
        set_error = self.apply_identifier_from_fdp(sent, dataset["uri"], push.record_uri)
        if set_error is None:
            push.report_identifier = str(push.record_uri)
        else:
            push.status = STATUS_IDENTIFIER_NOT_SET
            push.errors.append(f"identifier not set to its URL: {set_error}")

    def _keep_report_row(self, dataset: Dict, push: "_DatasetPush") -> None:
        """Make the row of a Dataset in the report from how far its push got."""
        if push.pushed and push.status == STATUS_FAILED:
            # The FDP holds the Dataset, with the identifier it was pushed with, though the push did not finish
            push.record_uri = push.pushed[0]
            push.done()
        row = self._report_row(dataset, push.status, push.record_uri, push.report_identifier)
        for error in push.errors:
            row.add_error(error)
        if push.status == STATUS_FAILED and not row.error:
            row.add_error("not pushed")
        self._report_rows[dataset["uri"]] = row
        self._last_report_row = row

    def _dataset_push_failed(self, push: "_DatasetPush", error: Exception, catalog_uri: URIRef) -> None:
        """Report that pushing a Dataset failed, with its URI when the FDP holds it after all."""
        hint = (
            ". Remove the duplicate datasets with this identifier from the FDP catalog to update it again"
            if is_duplicate_dataset_error(error)
            else ""
        )
        logger.warning("Error pushing dataset %s to FDP: %s%s", push.identifier, error, hint)
        self._fail(f"dataset {push.identifier}: {error}")
        push.errors.append(describe_error(error))
        if push.writing and not push.pushed:
            # The FDP may have done the write, but its answer was lost (e.g. a timeout), so look the Dataset up
            found = push.fdp_uri or self._find_after_failed_write(push.identifier, catalog_uri)
            if found:
                push.record_uri = URIRef(found)
                push.report_identifier = push.identifier
                push.errors.append(
                    f"the FDP holds a dataset with this identifier at {found}, so the push may have been done in part; "
                    "a rerun updates it"
                )

    def _find_after_failed_write(self, identifier: Optional[str], catalog_uri: URIRef) -> Optional[str]:
        """Find a Dataset in the FDP after writing it failed, which may still have been done; None when not found."""
        if not self.sparqlclient or not identifier:
            return None
        try:
            found = self.find_dataset_uri(escape_sparql_string(identifier), catalog_uri)
            return self.check_fdp_record_uri(found) if found else None
        except Exception as e:
            logger.debug("Could not look up dataset %s after a failed push: %s", identifier, e)
            return None

    def _report_row(
        self,
        dataset: Dict,
        status: str,
        fdp_uri: Optional[URIRef] = None,
        identifier: Optional[str] = None,
    ) -> DatasetReportRow:
        """Make the row of a Dataset in the report of the push.

        identifier is the identifier the Dataset has in the FDP after the push. It is left empty when the push failed,
        as then it is not known what the FDP holds.
        """
        model_object = dataset.get("model_object")
        try:
            source_identifier = get_identifier_value(getattr(model_object, "identifier", None))
        except Exception:  # the report lists the Dataset even when its model object is broken
            source_identifier = None
        return DatasetReportRow(
            title=get_title_value(getattr(model_object, "title", None)),
            source_identifier=source_identifier or "",
            identifier=identifier or "",
            status=status,
            fdp_uri=str(fdp_uri) if fdp_uri else "",
        )

    def apply_identifier_from_fdp(self, graph: Graph, subject: URIRef, record_uri: URIRef) -> Optional[str]:
        """Set the identifier of a Dataset that was just created to its URI, and report it when that fails.

        The FDP gives the record its URI when it creates it, so the identifier that is that URL is set afterwards, by
        updating the record with the graph it was created with, with its URI as subject and as identifier. The record
        is new, so it has no links to children that the update would remove, and it keeps its state.

        The Dataset exists in the FDP, so it is still returned as pushed (its Distributions are pushed into it), but
        the push is reported as failed when its identifier is not the URI it was asked to be. Returns None when the
        identifier was set, else what went wrong.
        """
        try:
            updated = Graph() + graph
            rewrite_graph_subject(updated, subject, record_uri)
            updated.remove((record_uri, DCTERMS.identifier, None))
            updated.add((record_uri, DCTERMS.identifier, Literal(str(record_uri))))
            self.fdpclient.update_serialized(record_uri, updated)
            logger.info("Set the identifier of dataset %s to its URL", record_uri)
            return None
        except Exception as e:
            logger.warning("Created dataset %s, but could not set its identifier to its URL: %s", record_uri, e)
            self._fail(f"dataset {record_uri} was created, but setting its identifier to its URL failed: {e}")
            return describe_error(e)

    def push_distribution(
        self, distribution: Dict, dataset_uri: URIRef, dataset_row: Optional[DatasetReportRow] = None
    ) -> Optional[URIRef]:
        """Push a Distribution into its Dataset in the FDP, and return its URI in the FDP (None when it failed).

        What went wrong is added to the row of its Dataset in the report of the push.
        """
        errors: List[str] = []
        try:
            return self._push_distribution(distribution, dataset_uri, errors)
        finally:
            if dataset_row is not None:
                for error in errors:
                    dataset_row.add_error(error)

    def _push_distribution(self, distribution: Dict, dataset_uri: URIRef, errors: List[str]) -> Optional[URIRef]:
        graph = distribution["model_object"].to_graph(distribution["uri"])
        graph.add((distribution["uri"], DCTERMS.isPartOf, dataset_uri))
        file_format = getattr(distribution["model_object"], "format", None)
        compression_format = getattr(distribution["model_object"], "compression_format", None)
        try:
            fdp_uri = None
            if self.sparqlclient and file_format:
                found = self.find_distribution(
                    dataset_uri,
                    URIRef(str(file_format)),
                    URIRef(str(compression_format)) if compression_format else None,
                )
                fdp_uri = self.check_fdp_record_uri(found) if found else None
            uri = self.push_record("distribution", graph, distribution["uri"], fdp_uri, errors)
            # push_record names the record type, so the Distribution is named in the row of its Dataset
            errors[:] = [f"distribution {file_format}: {error}" for error in errors]
            return uri
        except Exception as e:
            logger.warning("Error pushing distribution %s of dataset %s to FDP: %s", file_format, dataset_uri, e)
            self._fail(f"distribution {file_format} of dataset {dataset_uri}: {e}")
            errors.append(f"distribution {file_format} not pushed: {describe_error(e)}")
        return None

    def push_record(
        self,
        record_type: str,
        graph: Graph,
        subject: URIRef,
        fdp_uri: Union[str, URIRef, None],
        errors: Optional[List[str]] = None,
        pushed: Optional[List[URIRef]] = None,
    ) -> URIRef:
        """Create a record in the FDP, or update the existing record with URI fdp_uri, and return its URI.

        When the record is created or updated but cannot be published, the push is reported as failed and what went
        wrong is added to errors, but its URI is still returned: the record is in the FDP, so its children can be pushed
        into it, and a rerun finds and publishes it. The URI is added to pushed as soon as the record is created or
        updated, so it is known when the push stops before this returns.
        """
        if not fdp_uri:
            # Created and published in two steps (not with create_and_publish of fairclient), so the URI of a record
            # that was created but not published is known
            response = self.fdpclient.post_serialized(resource_type=record_type, metadata=graph)
            location = response.headers.get("Location")
            if not location:
                raise FDPPushError(
                    f"The FDP did not return the URI of the created {record_type} (no Location header), so it may "
                    "have been created without its URI being known"
                )
            created = URIRef(location)
            if pushed is not None:
                pushed.append(created)
            logger.info("Created %s %s in the FDP", record_type, created)
            try:
                self.fdpclient.publish_record(created)
            except Exception as e:
                logger.warning("Created %s %s, but could not publish it: %s", record_type, created, e)
                self._fail(f"{record_type} {created} was created, but publishing it failed: {e}")
                if errors is not None:
                    errors.append(f"not published: {describe_error(e)}")
            return created

        fdp_uri = URIRef(fdp_uri)
        rewrite_graph_subject(graph, subject, fdp_uri)
        self.keep_fdp_managed_links(record_type, fdp_uri, graph)
        self.fdpclient.update_serialized(fdp_uri, graph)
        if pushed is not None:
            pushed.append(fdp_uri)
        logger.info("Updated %s %s in the FDP", record_type, fdp_uri)
        # An updated record keeps its state in the FDP
        try:
            self.publish_if_draft(fdp_uri)
        except Exception as e:
            # The record is updated and exists in the FDP, so its children (the Distributions of a Dataset) can still
            # be pushed into it; the push is reported as failed, as the record may not be published
            logger.warning("Updated %s %s, but it may not be published: %s", record_type, fdp_uri, e)
            self._fail(f"{record_type} {fdp_uri} was updated, but publishing it failed: {e}")
            if errors is not None:
                errors.append(f"may not be published: {describe_error(e)}")
        return fdp_uri

    def keep_fdp_managed_links(self, record_type: str, fdp_uri: URIRef, graph: Graph) -> None:
        """Add the links the FDP manages for an existing record to the graph it is updated with.

        Otherwise the update removes them, and e.g. the Datasets of a Catalog that are not pushed again would no
        longer be listed in it. Only links to the children the FDP holds for the record (ldp:contains) are kept, so a
        link that was removed from the mapped metadata, e.g. an external distribution URL, stays removed.

        When the record cannot be read, an error is raised instead of updating it, as the update would remove the links.
        """
        predicate = CHILD_LINKS.get(record_type)
        managed = FDP_MANAGED.get(record_type, [])
        if predicate is None and not managed:
            return
        response = self.fdpclient.session.get(
            str(fdp_uri), headers={"Accept": "text/turtle"}, timeout=self.fdpclient.timeout
        )
        response.raise_for_status()
        existing = Graph().parse(data=response.text, format="turtle")

        if predicate is not None:
            # The FDP lists the children of a record on a container (e.g. <.../dataset/> ldp:contains <child>), not on
            # the record itself, so any subject is read. The response only describes this record, so the containers
            # in it are those of this record.
            children = set(existing.objects(None, LDP.contains))
            for child in existing.objects(fdp_uri, predicate):
                if child in children:
                    graph.add((fdp_uri, predicate, child))
        for managed_predicate in managed:
            for value in existing.objects(fdp_uri, managed_predicate):
                graph.add((fdp_uri, managed_predicate, value))

    def publish_if_draft(self, fdp_uri: URIRef) -> None:
        """Publish an existing record in the FDP when it is still a draft.

        Updating a record keeps its state, and the FDP refuses to publish a record that is already published. A record
        stays a draft when publishing it failed when it was created; without publishing it, it would never be shown.
        """
        try:
            response = self.fdpclient.session.get(
                f"{fdp_uri}/meta", headers={"Accept": "application/json"}, timeout=self.fdpclient.timeout
            )
            response.raise_for_status()
            state = (response.json().get("state") or {}).get("current")
        except Exception as e:
            raise FDPPushError(f"Could not check if {fdp_uri} is published in the FDP: {e}") from e

        if state == "DRAFT":
            logger.info("Publishing %s, which was still a draft in the FDP", fdp_uri)
            self.fdpclient.publish_record(fdp_uri)
        elif state != "PUBLISHED":
            # Another FDP version may answer with another shape; then a draft would silently stay unpublished
            logger.warning(
                "%s has an unknown state %r in the FDP, so it is not published if it is still a draft",
                fdp_uri,
                state,
            )

    def get_fdp_root(self) -> URIRef:
        """Return the URI of the FAIR Data Point itself, which is the parent of its catalogs.

        It can differ from the URL the FDP is pushed to, so the URL is not used when the FDP cannot be read: a catalog
        with the wrong parent would not be found again, and be created again on every push.
        """
        try:
            response = self.fdpclient.session.get(self.fdp, headers={"Accept": "text/turtle"}, timeout=30)
            response.raise_for_status()
            root = (
                Graph().parse(data=response.text, format="turtle").value(predicate=RDF.type, object=FDP_O.FAIRDataPoint)
            )
        except Exception as e:
            raise FDPError(f"Could not read the FDP root {self.fdp}: {e}") from e
        if root is None:
            raise FDPError(f"{self.fdp} does not describe a FAIR Data Point, so its URI is not known")
        return URIRef(root)

    def _sparql_auth_error(self) -> FDPSPARQLAuthError:
        return FDPSPARQLAuthError(
            f"The SPARQL endpoint {self.sparqlclient.endpoint} refused the query as unauthorized. It needs its own "
            "credentials (not the FDP login): give them with --sparql-username and --sparql-password"
        )

    def _query_subjects(self, query: str) -> List[str]:
        self.sparqlclient.sparql.setQuery(query)
        try:
            bindings = self.sparqlclient.sparql.queryAndConvert()["results"]["bindings"]
        except Unauthorized as e:
            raise self._sparql_auth_error() from e
        return sorted({binding["subject"]["value"] for binding in bindings})

    def find_dataset_uri(self, identifier: str, catalog_uri: URIRef) -> Optional[str]:
        """Find the dataset with this identifier in the catalog of the FDP."""
        try:
            return self.sparqlclient.find_subject(identifier, catalog_uri)
        except Unauthorized as e:
            raise self._sparql_auth_error() from e

    def find_catalog(self, title: str, root: URIRef) -> Optional[str]:
        """Find the catalog with this title in the FDP."""
        if not self.sparqlclient or not title:
            return None
        subjects = self._query_subjects(
            f"""PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT DISTINCT ?subject
WHERE {{
    ?subject a dcat:Catalog ;
        dcterms:isPartOf {URIRef(root).n3()} ;
        dcterms:title ?title .
    FILTER(str(?title) = {_sparql_string(title)})
}}"""
        )
        if len(subjects) > 1:
            raise ValueError(
                f"More than one catalog titled {title!r} in the FDP: {subjects}; give the one to use with -c"
            )
        return subjects[0] if subjects else None

    def find_distribution(
        self, dataset_uri: URIRef, file_format: URIRef, compression_format: Optional[URIRef] = None
    ) -> Optional[str]:
        """Find the Distribution of a Dataset in the FDP with this format and compression, which identify it within
        the Dataset: e.g. TXT, and TXT compressed with gzip, are separate Distributions."""
        if compression_format is None:
            compression = "FILTER NOT EXISTS { ?subject dcat:compressFormat ?compression }"
        else:
            compression = f"?subject dcat:compressFormat {URIRef(compression_format).n3()} ."
        subjects = self._query_subjects(
            f"""PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT DISTINCT ?subject
WHERE {{
    ?subject a dcat:Distribution ;
        dcterms:isPartOf {URIRef(dataset_uri).n3()} ;
        dcterms:format {URIRef(file_format).n3()} .
    {compression}
}}"""
        )
        if len(subjects) > 1:
            raise ValueError(
                f"More than one distribution with format {file_format} and compression {compression_format} in dataset "
                f"{dataset_uri}"
            )
        return subjects[0] if subjects else None

    def refuse_new_catalog_for_existing_datasets(self, title: str, root: URIRef, datasets: List[Dict]) -> None:
        """Refuse to create a catalog when Datasets of this push are already in another catalog of the FDP.

        No catalog with the title of the mapped Catalog was found, but its datasets were: most likely the title was
        changed in the configuration. As datasets are found within their catalog, a new catalog would get every
        dataset again.
        """
        identifiers = sorted(
            {get_identifier_value(dataset["model_object"].identifier) for dataset in datasets} - {None, ""}
        )
        if not self.sparqlclient or not identifiers:
            return
        identifier_list = ", ".join(_sparql_string(identifier) for identifier in identifiers)
        catalogs = self._query_subjects(
            f"""PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT DISTINCT ?subject
WHERE {{
    ?dataset a dcat:Dataset ;
        dcterms:identifier ?identifier ;
        dcterms:isPartOf ?subject .
    ?subject a dcat:Catalog ;
        dcterms:isPartOf {URIRef(root).n3()} .
    FILTER(str(?identifier) IN ({identifier_list}))
}}"""
        )
        if catalogs:
            raise FDPCatalogError(
                f"No catalog titled {title!r} is in the FDP, but datasets of this push are already in catalog(s) "
                f"{', '.join(catalogs)}. If the catalog title was changed in the configuration, give the existing "
                "catalog with -c (and --update-catalog to update its title); a new catalog would add every dataset "
                "again"
            )
