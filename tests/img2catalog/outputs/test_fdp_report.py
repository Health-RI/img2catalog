"""The report of a push to the FDP: one row per Dataset, whatever happened to it."""

import csv
import io
from dataclasses import dataclass, field
from typing import List
from unittest.mock import Mock, patch

import pytest
import requests
from fairclient.fdpclient import FDPClient
from rdflib import DCAT, DCTERMS, RDF, Graph, Literal, URIRef
from sempyro import LiteralField

from img2catalog.outputs.fdp import (
    STATUS_CREATED,
    STATUS_FAILED,
    DatasetReportRow,
    FDPOutput,
    FDPPushError,
    escape_formula,
    get_title_value,
    write_report,
)

from .fake_fdp import FDP_URL, connect_fake_fdp

CATALOG_URI = URIRef(f"{FDP_URL}/catalog/1")

pytestmark = [
    pytest.mark.filterwarnings(r"ignore::DeprecationWarning:rdflib.plugins.sparql"),
    pytest.mark.filterwarnings(r"ignore::DeprecationWarning:pyparsing"),
]


@dataclass
class FakeDataset:
    """A mapped Dataset with only what the FDP output uses."""

    identifier: str
    title: List[LiteralField] = field(default_factory=list)
    broken: bool = False

    def to_graph(self, subject):
        if self.broken:
            raise ValueError("cannot serialize")
        graph = Graph()
        graph.add((subject, RDF.type, DCAT.Dataset))
        graph.add((subject, DCTERMS.identifier, Literal(self.identifier)))
        return graph


def _datasets(*names, broken=()):
    return [
        {
            "uri": URIRef(f"http://img2catalog.internal/dataset/{name}"),
            "model_object": FakeDataset(f"id-{name}", [LiteralField(value=f"Title {name}")], name in broken),
        }
        for name in names
    ]


@pytest.fixture
def fdp_output():
    with patch.object(FDPClient, "__init__", return_value=None):
        output = FDPOutput({}, fdp=FDP_URL, fdp_username="user", fdp_password="pass", catalog_uri=CATALOG_URI)
    connect_fake_fdp(output)
    return output


def test_a_dataset_that_cannot_be_mapped_to_a_graph_is_reported_as_failed(fdp_output):
    datasets = _datasets("a", "b", "c", broken=("b",))

    with pytest.raises(FDPPushError, match="1 record"):
        fdp_output.push_to_fdp({"dataset": datasets})

    assert [row.status for row in fdp_output.report] == [STATUS_CREATED, STATUS_FAILED, STATUS_CREATED]
    failed = fdp_output.report[1]
    assert (failed.title, failed.source_identifier, failed.identifier, failed.fdp_uri) == ("Title b", "id-b", "", "")
    assert "cannot serialize" in failed.error
    assert len(fdp_output.fdpclient.datasets) == 2


def test_every_dataset_gets_a_row_when_the_push_is_interrupted(fdp_output):
    datasets = _datasets("a", "b", "c")
    push_dataset = fdp_output.push_dataset
    pushed = []

    def interrupt_at_second(dataset, catalog_uri):
        if pushed:
            raise KeyboardInterrupt
        pushed.append(dataset)
        return push_dataset(dataset, catalog_uri)

    with patch.object(fdp_output, "push_dataset", side_effect=interrupt_at_second), pytest.raises(KeyboardInterrupt):
        fdp_output.push_to_fdp({"dataset": datasets})

    assert [row.source_identifier for row in fdp_output.report] == ["id-a", "id-b", "id-c"]
    assert [row.status for row in fdp_output.report] == [STATUS_CREATED, STATUS_FAILED, STATUS_FAILED]
    assert fdp_output.report[0].error == ""
    assert all("the push stopped before it" in row.error for row in fdp_output.report[1:])


def test_a_dataset_created_but_not_published_is_reported_with_its_url(fdp_output):
    fdp_output.fdpclient.publish_fails = True

    mapped = {"dataset": _datasets("a")}
    with pytest.raises(FDPPushError, match="publishing it failed"):
        fdp_output.push_to_fdp(mapped)

    (row,) = fdp_output.report
    assert row.status == STATUS_CREATED
    assert row.fdp_uri == f"{FDP_URL}/dataset/1"
    assert row.identifier == "id-a"
    assert row.error.startswith("not published: ")
    assert fdp_output.fdpclient.states[URIRef(row.fdp_uri)] == "DRAFT"


def test_a_dataset_created_but_not_published_gets_its_url_as_identifier(fdp_output):
    fdp_output.identifier_from_fdp = True
    fdp_output.fdpclient.publish_fails = True

    mapped = {"dataset": _datasets("a")}
    with pytest.raises(FDPPushError, match="publishing it failed"):
        fdp_output.push_to_fdp(mapped)

    (row,) = fdp_output.report
    assert row.status == STATUS_CREATED
    assert row.identifier == row.fdp_uri == f"{FDP_URL}/dataset/1"
    graph = fdp_output.fdpclient.records[URIRef(row.fdp_uri)]
    assert str(graph.value(URIRef(row.fdp_uri), DCTERMS.identifier)) == row.fdp_uri


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ([LiteralField(value="Titel", language="nl"), LiteralField(value="Title", language="en")], "Title"),
        ([LiteralField(value="Titel", language="nl"), LiteralField(value="Titre", language="fr")], "Titel"),
        ([LiteralField(value="Máxima")], "Máxima"),
        (["plain"], "plain"),
        ("plain", "plain"),
        ([None], ""),
        ([], ""),
        (None, ""),
    ],
)
def test_title_in_the_report(title, expected):
    assert get_title_value(title) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("=HYPERLINK(1)", "'=HYPERLINK(1)"),
        ("+1", "'+1"),
        ("-1", "'-1"),
        ("@SUM(1)", "'@SUM(1)"),
        ("\tx", "'\tx"),
        ("Hospital A - CT", "Hospital A - CT"),
        ("", ""),
    ],
)
def test_escape_formula(text, expected):
    assert escape_formula(text) == expected


def test_report_escapes_formulas_only_in_the_title():
    row = DatasetReportRow("=1+1", "-id", "-id", STATUS_CREATED, f"{FDP_URL}/dataset/1")
    out = io.StringIO()

    write_report([row], out)

    rows = list(csv.DictReader(io.StringIO(out.getvalue())))
    assert rows[0]["title"] == "'=1+1"
    assert rows[0]["source_identifier"] == "-id"
    assert rows[0]["identifier"] == "-id"
    assert row.title == "=1+1", "the row itself is not changed"


def test_errors_of_a_dataset_are_joined():
    row = DatasetReportRow("t", "s", "i", STATUS_CREATED, "u")
    row.add_error("first")
    row.add_error("second")
    assert row.error == "first; second"


def test_an_unreachable_fdp_is_reported_per_dataset(fdp_output):
    unreachable = patch.object(
        fdp_output.fdpclient, "post_serialized", side_effect=requests.ConnectionError("unreachable")
    )
    mapped = {"dataset": _datasets("a", "b")}
    with unreachable, pytest.raises(FDPPushError, match="2 record"):
        fdp_output.push_to_fdp(mapped)

    assert [(row.status, row.error) for row in fdp_output.report] == [(STATUS_FAILED, "unreachable")] * 2


def test_a_dataset_created_when_the_push_is_interrupted_is_reported_with_its_url(fdp_output):
    """An interrupt after the FDP created the dataset, but before its URI was returned, e.g. while publishing it."""

    def interrupt(record_url):
        raise KeyboardInterrupt

    mapped = {"dataset": _datasets("a", "b")}
    with patch.object(fdp_output.fdpclient, "publish_record", side_effect=interrupt), pytest.raises(KeyboardInterrupt):
        fdp_output.push_to_fdp(mapped)

    created, not_pushed = fdp_output.report
    assert created.status == STATUS_CREATED
    assert created.fdp_uri == f"{FDP_URL}/dataset/1"
    assert created.identifier == "id-a"
    assert created.error == "push stopped: KeyboardInterrupt"
    assert (not_pushed.status, not_pushed.fdp_uri) == (STATUS_FAILED, "")
    assert "the push stopped before it" in not_pushed.error


def test_datasets_with_the_same_uri_each_get_their_own_row(fdp_output, caplog):
    first, second = _datasets("a", "b")
    second["uri"] = first["uri"]

    fdp_output.push_to_fdp({"dataset": [first, second]})

    assert [(row.source_identifier, row.fdp_uri) for row in fdp_output.report] == [
        ("id-a", f"{FDP_URL}/dataset/1"),
        ("id-b", f"{FDP_URL}/dataset/2"),
    ]
    assert "More than one Dataset has the URI" in caplog.text


def test_a_created_record_without_location_is_reported(fdp_output):
    no_location = Mock(headers={})

    no_uri = patch.object(fdp_output.fdpclient, "post_serialized", return_value=no_location)
    mapped = {"dataset": _datasets("a")}
    with no_uri, pytest.raises(FDPPushError, match="1 record"):
        fdp_output.push_to_fdp(mapped)

    (row,) = fdp_output.report
    assert row.status == STATUS_FAILED
    assert "did not return the URI of the created dataset (no Location header)" in row.error


def test_an_error_without_message_is_reported_by_its_type(fdp_output):
    failing = patch.object(fdp_output.fdpclient, "post_serialized", side_effect=TimeoutError())
    mapped = {"dataset": _datasets("a")}
    with failing, pytest.raises(FDPPushError, match="1 record"):
        fdp_output.push_to_fdp(mapped)

    assert fdp_output.report[0].error == "TimeoutError"


def test_report_escapes_formulas_in_the_error():
    row = DatasetReportRow("t", "id", "id", STATUS_FAILED, "", error="=cmd|' /C calc'!A0")
    out = io.StringIO()

    write_report([row], out)

    assert next(csv.DictReader(io.StringIO(out.getvalue())))["error"] == "'=cmd|' /C calc'!A0"
