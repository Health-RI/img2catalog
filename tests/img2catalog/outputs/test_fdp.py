from unittest.mock import MagicMock, patch

import pytest
from fairclient.fdpclient import FDPClient
from rdflib import DCAT, DCTERMS, RDF, Graph, Literal, URIRef
from SPARQLWrapper.SPARQLExceptions import Unauthorized

from img2catalog.outputs.fdp import (
    FDPCatalogError,
    FDPOutput,
    FDPPushError,
    FDPSPARQLAuthError,
    FDPSPARQLInsecureError,
    escape_sparql_string,
)

from .fake_fdp import FDP_ROOT, connect_fake_fdp


@patch.object(FDPOutput, "push_record", return_value=URIRef("http://fdp.example.com/dataset/1"))
@patch.object(FDPClient, "__init__", return_value=None)
def test_xnat_to_fdp_push(mock_fdp_client, mock_push_record, mock_dataset, config, empty_graph):
    """Tests of XNAT to RDF pushing happens even when errors happen"""
    # FIXME: Figure out what the goal is of this test

    mapped_objects = {
        "catalog": [],
        "dataset": [{"uri": URIRef("http://example.com/dataset"), "model_object": mock_dataset}],
    }

    fdp_output = FDPOutput(
        config,
        fdp="http://localhost",
        fdp_username=None,
        fdp_password=None,
        catalog_uri=URIRef("http://example.com/catalog"),
    )
    fdp_output.push_to_fdp(mapped_objects)

    # Check if function is called and correct term added to Graph
    assert (
        URIRef("http://example.com/dataset"),
        DCTERMS.isPartOf,
        URIRef("http://example.com/catalog"),
    ) in mock_push_record.call_args.args[1], "FDP catalog reference missing"
    mock_push_record.assert_called_once()


@patch.object(FDPOutput, "push_record")
@patch.object(FDPClient, "__init__", return_value=None)
def test_xnat_to_fdp_push_error(mock_fdp_client, mock_push_record, mock_dataset, config, empty_graph):
    """An error pushing one dataset does not stop pushing the others"""
    mock_push_record.side_effect = [ValueError, URIRef("http://fdp.example.com/dataset/2")]

    mapped_objects = {
        "catalog": [],
        "dataset": [
            {"uri": URIRef("http://example.com/dataset1"), "model_object": mock_dataset},
            {"uri": URIRef("http://example.com/dataset2"), "model_object": mock_dataset},
        ],
    }

    fdp_output = FDPOutput(
        config,
        fdp="http://localhost",
        fdp_username=None,
        fdp_password=None,
        catalog_uri=URIRef("http://example.com/catalog"),
    )
    # The other dataset is still pushed, and the failed one makes the push fail afterwards
    with pytest.raises(FDPPushError, match="1 record"):
        fdp_output.push_to_fdp(mapped_objects)

    assert mock_push_record.call_count == 2
    assert (
        URIRef("http://example.com/dataset2"),
        DCTERMS.isPartOf,
        URIRef("http://example.com/catalog"),
    ) in mock_push_record.call_args_list[1].args[1], "FDP catalog reference missing"


@patch.object(FDPClient, "__init__", return_value=None)
def test_fdp_catalog_uri_from_config(mock_fdp_client, config):
    fdp_output = FDPOutput(config, fdp="http://localhost", fdp_username=None, fdp_password=None)
    assert fdp_output.catalog_uri == URIRef("http://example.com")


@patch.object(FDPClient, "__init__", return_value=None)
def test_fdp_no_catalog_uri(mock_fdp_client, mock_dataset):
    """Without a catalog URI and without a Catalog in the mapping, there is no catalog to push the datasets to"""
    fdp_output = FDPOutput({}, fdp="http://localhost", fdp_username=None, fdp_password=None)
    mapped_objects = {"dataset": [{"uri": URIRef("http://example.com/dataset"), "model_object": mock_dataset}]}

    with pytest.raises(FDPCatalogError, match="No catalog URI set to push to"):
        fdp_output.push_to_fdp(mapped_objects)


@patch.object(FDPClient, "__init__", return_value=None)
def test_sparql_credentials_use_basic_auth(mock_fdp_client):
    """The SPARQL endpoint (e.g. GraphDB) is queried with HTTP Basic auth when credentials are given"""
    fdp_output = FDPOutput(
        {},
        fdp="http://localhost",
        fdp_username=None,
        fdp_password=None,
        sparql="https://sparql.example.com/repositories/fdp",
        sparql_username="user",
        sparql_password="secret",
    )

    sparql = fdp_output.sparqlclient.sparql
    assert sparql.user == "user"
    assert sparql.passwd == "secret"
    assert sparql.http_auth == "BASIC"


@pytest.mark.parametrize("sparql", ["http://sparql.example.com/repositories/fdp", "sparql.example.com/fdp"])
@patch.object(FDPClient, "__init__", return_value=None)
def test_sparql_credentials_refused_without_https(mock_fdp_client, sparql):
    """Basic auth sends the credentials in clear text, so they are only sent to an HTTPS endpoint"""
    with pytest.raises(FDPSPARQLInsecureError, match="HTTPS"):
        FDPOutput(
            {},
            fdp="http://localhost",
            fdp_username=None,
            fdp_password=None,
            sparql=sparql,
            sparql_username="user",
            sparql_password="secret",
        )


@patch.object(FDPClient, "__init__", return_value=None)
def test_sparql_https_scheme_is_case_insensitive(mock_fdp_client):
    fdp_output = FDPOutput(
        {},
        fdp="http://localhost",
        fdp_username=None,
        fdp_password=None,
        sparql="HTTPS://sparql.example.com/repositories/fdp",
        sparql_username="user",
        sparql_password="secret",
    )

    assert fdp_output.sparqlclient.sparql.user == "user"


@patch.object(FDPClient, "__init__", return_value=None)
def test_sparql_without_credentials_sends_none(mock_fdp_client):
    fdp_output = FDPOutput(
        {}, fdp="http://localhost", fdp_username=None, fdp_password=None, sparql="http://sparql.example.com"
    )

    assert fdp_output.sparqlclient.sparql.user is None


@patch.object(FDPClient, "__init__", return_value=None)
def test_unauthorized_sparql_endpoint_names_the_sparql_credentials(mock_fdp_client):
    """A 401 of the SPARQL endpoint is reported as such, not as wrong FDP credentials"""
    fdp_output = FDPOutput(
        {}, fdp="http://localhost", fdp_username=None, fdp_password=None, sparql="http://sparql.example.com"
    )

    with patch.object(fdp_output.sparqlclient.sparql, "queryAndConvert", side_effect=Unauthorized()):
        with pytest.raises(FDPSPARQLAuthError, match="--sparql-username"):
            fdp_output.find_catalog("Example catalog", URIRef("http://localhost"))
        with pytest.raises(FDPSPARQLAuthError, match="--sparql-username"):
            fdp_output.find_dataset_uri("EGAD1", URIRef("http://localhost/catalog/1"))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://example.com/ds-1", "https://example.com/ds-1"),
        ('a" . ?s ?p ?o', 'a\\" . ?s ?p ?o'),
        ("back\\slash", "back\\\\slash"),
        ("two\nlines\r\tand tab", "two\\nlines\\r\\tand tab"),
    ],
)
def test_escape_sparql_string(text, expected):
    assert escape_sparql_string(text) == expected


@patch.object(FDPClient, "__init__", return_value=None)
def test_push_dataset_looks_up_an_escaped_identifier(mock_fdp_client):
    """An identifier from the input must not be able to end the string literal in the query for the dataset."""
    fdp_output = FDPOutput({}, fdp="http://localhost", fdp_username=None, fdp_password=None)
    fdp_output.sparqlclient = MagicMock()
    fdp_output.sparqlclient.find_subject.return_value = None
    fdp_output.push_record = MagicMock()
    model_object = MagicMock(identifier='ds-1" . ?subject ?p ?o #')
    model_object.to_graph.return_value = Graph()
    dataset = {"uri": URIRef("http://img2catalog.internal/dataset/1"), "model_object": model_object}
    catalog = URIRef("http://example.com/catalog")

    fdp_output.push_dataset(dataset, catalog)

    fdp_output.sparqlclient.find_subject.assert_called_once_with('ds-1\\" . ?subject ?p ?o #', catalog)


@patch.object(FDPClient, "__init__", return_value=None)
def test_apply_identifier_from_fdp_updates_the_created_record_without_reading_it(mock_fdp_client):
    # Arrange: a dataset that was just created from this graph, in a catalog
    fdp_output = FDPOutput({}, fdp="http://localhost", fdp_username=None, fdp_password=None)
    fdp = connect_fake_fdp(fdp_output)
    catalog = fdp.create_and_publish("catalog", _record(DCAT.Catalog, "http://example.com/catalog", FDP_ROOT, "x"))
    internal = URIRef("http://img2catalog.internal/dataset/1")
    sent = _record(DCAT.Dataset, internal, catalog, "https://example.com/prefix/generated")
    record = fdp.create_and_publish("dataset", sent)
    fdp.get = MagicMock(side_effect=AssertionError("the record must not be read to set its identifier"))

    # Act
    fdp_output.apply_identifier_from_fdp(sent, internal, record)

    # Assert
    assert fdp_output.failures == []
    assert [str(i) for i in fdp.records[record].objects(record, DCTERMS.identifier)] == [str(record)]
    assert fdp.records[record].value(record, DCTERMS.isPartOf) == catalog
    assert (catalog, DCAT.dataset, record) in fdp.records[catalog]
    assert fdp.states[record] == "PUBLISHED"
    assert not [t for t in fdp.records[record] if "img2catalog.internal" in str(t)]


@patch.object(FDPClient, "__init__", return_value=None)
def test_apply_identifier_from_fdp_reports_a_failed_update(mock_fdp_client):
    fdp_output = FDPOutput({}, fdp="http://localhost", fdp_username=None, fdp_password=None)
    fdp = connect_fake_fdp(fdp_output)
    catalog = fdp.create_and_publish("catalog", _record(DCAT.Catalog, "http://example.com/catalog", FDP_ROOT, "x"))
    internal = URIRef("http://img2catalog.internal/dataset/1")
    sent = _record(DCAT.Dataset, internal, catalog, "generated")
    record = fdp.create_and_publish("dataset", sent)
    fdp.update_serialized = MagicMock(side_effect=ConnectionError("FDP not reachable"))

    fdp_output.apply_identifier_from_fdp(sent, internal, record)

    assert len(fdp_output.failures) == 1
    assert "setting its identifier to its URL failed" in fdp_output.failures[0]


def _record(record_class, subject, parent, identifier=None):
    graph = Graph()
    subject = URIRef(subject)
    graph.add((subject, RDF.type, record_class))
    graph.add((subject, DCTERMS.isPartOf, URIRef(parent)))
    if identifier:
        graph.add((subject, DCTERMS.identifier, Literal(identifier)))
    return graph
