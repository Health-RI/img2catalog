"""Pushing the Catalog, Datasets, Distributions and their contact points (vcard:Kind) to an FDP, from the CLI.

Each input is run with its example configuration (and, for XDS, its example CSV); only the external systems (EGA API,
XNAT server, FDP) are simulated. Every push is run twice, as rerunning must update the FDP instead of adding to it.
"""

import copy
import csv
import datetime
import os
import pathlib
import signal
from collections import Counter
from unittest.mock import MagicMock, patch

import pytest
import requests
from fairclient.sparqlclient import FDPSPARQLClient
from fairclient.utils import rewrite_graph_subject
from rdflib import DCAT, DCTERMS, RDF, BNode, Graph, Literal, Namespace, URIRef
from sempyro.hri_dcat import HRICatalog

from img2catalog.cli_app import cli_click
from img2catalog.outputs.fdp import FDPOutput

from .outputs.fake_fdp import FDP_ROOT, FDP_URL, FakeFDP, FakeSPARQLEndpoint

EXAMPLES = pathlib.Path(__file__).parents[2] / "examples"
VCARD = Namespace("http://www.w3.org/2006/vcard/ns#")
FDP_ARGS = ["fdp", "--fdp", FDP_URL, "-u", "user", "-p", "password", "-s", f"{FDP_URL}/sparql"]

# The SPARQL parser of rdflib, used by the fake FDP, uses deprecated pyparsing functions
pytestmark = [
    pytest.mark.filterwarnings(r"ignore::DeprecationWarning:rdflib.plugins.sparql"),
    pytest.mark.filterwarnings(r"ignore::DeprecationWarning:pyparsing"),
]


@pytest.fixture
def fdp():
    """A simulated FDP, which the FDP output of the CLI logs in to and queries."""
    fake = FakeFDP()

    def sparql_client(endpoint):
        client = FDPSPARQLClient(endpoint)
        client.sparql = FakeSPARQLEndpoint(fake)
        return client

    fdp_client = patch("img2catalog.outputs.fdp.FDPClient", return_value=fake)
    sparql = patch("img2catalog.outputs.fdp.FDPSPARQLClient", side_effect=sparql_client)
    with fdp_client, sparql:
        yield fake


def run(runner, args):
    result = runner.invoke(cli_click, args, catch_exceptions=False)
    assert result.exit_code == 0, result.output
    return result


def existing_catalog(fdp, title="Existing catalog", datasets=0, parent=FDP_ROOT):
    """A catalog already in the FDP (in the FDP with this parent), with datasets that the push does not know about."""
    graph = Graph()
    subject = URIRef("http://example.com/catalog")
    graph.add((subject, RDF.type, DCAT.Catalog))
    graph.add((subject, DCTERMS.title, Literal(title)))
    graph.add((subject, DCTERMS.isPartOf, parent))
    catalog = fdp.create_and_publish("catalog", graph)
    for number in range(datasets):
        dataset = Graph()
        subject = URIRef(f"http://example.com/other-dataset-{number}")
        dataset.add((subject, RDF.type, DCAT.Dataset))
        dataset.add((subject, DCTERMS.identifier, Literal(str(subject))))
        dataset.add((subject, DCTERMS.isPartOf, catalog))
        fdp.create_and_publish("dataset", dataset)
    return catalog


def assert_contact_point(fdp, record):
    """The record has a contact point (vcard:Kind) with its name and email."""
    graph = fdp.records[record]
    contact_points = list(graph.objects(record, DCAT.contactPoint))
    assert len(contact_points) == 1, f"{record} has contact points {contact_points}"
    kind = contact_points[0]
    assert isinstance(kind, BNode)
    assert (kind, RDF.type, VCARD.Kind) in graph
    assert graph.value(kind, VCARD.fn) is not None
    assert str(graph.value(kind, VCARD.hasEmail)).startswith("mailto:")


def assert_fdp_consistent(fdp):
    """All records are published, linked to their parent and their parent to them, without internal URIs."""
    store = fdp.graph()
    assert not [term for triple in store for term in triple if "img2catalog.internal" in str(term)]
    assert set(fdp.states.values()) == {"PUBLISHED"}
    for catalog in fdp.of_type("catalog"):
        assert fdp.records[catalog].value(catalog, DCTERMS.isPartOf) == FDP_ROOT
        # A catalog only links to datasets in the FDP, not to e.g. XNAT project URLs
        assert set(fdp.records[catalog].objects(catalog, DCAT.dataset)) <= set(fdp.of_type("dataset"))
    for child_type, link in (("dataset", DCAT.dataset), ("distribution", DCAT.distribution)):
        for child in fdp.of_type(child_type):
            parent = fdp.records[child].value(child, DCTERMS.isPartOf)
            assert parent in fdp.records, f"{child} is part of {parent}, which is not in the FDP"
            assert (parent, link, child) in fdp.records[parent], f"{parent} does not link to {child}"


def test_ega_pushes_catalog_datasets_distributions_and_contact_points(fdp, default_ega_dataset, isolated_cli_runner):
    # Arrange: an EGA dataset with files in two formats
    default_ega_dataset["files"].append({"accession_id": "EGAF00000000003", "filesize": 500, "extension": "vcf"})
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]

    # Act: push, change the dataset in EGA, and push again
    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, args + FDP_ARGS)
        first = dict(fdp.records)
        default_ega_dataset["title"] = "Updated title"
        run(isolated_cli_runner, args + FDP_ARGS)

    # Assert: one Catalog, Dataset and Distribution per format, the same records as after the first push
    catalogs, datasets, distributions = (list(fdp.of_type(t)) for t in ("catalog", "dataset", "distribution"))
    assert (len(catalogs), len(datasets), len(distributions)) == (1, 1, 2)
    assert set(fdp.records) == set(first)
    assert_fdp_consistent(fdp)

    catalog, dataset = catalogs[0], datasets[0]
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Example EGA catalog")
    assert fdp.records[dataset].value(dataset, DCTERMS.title) == Literal("Updated title")
    assert_contact_point(fdp, catalog)
    assert_contact_point(fdp, dataset)
    formats = {fdp.records[d].value(d, DCTERMS.format) for d in distributions}
    assert formats == {
        URIRef("http://publications.europa.eu/resource/authority/file-type/BIN"),
        URIRef("http://publications.europa.eu/resource/authority/file-type/TXT"),
    }


def test_ega_pushes_into_given_catalog_without_changing_it(fdp, default_ega_dataset, isolated_cli_runner):
    """A catalog given with -c may be maintained otherwise, so by default it is not updated with the mapped Catalog."""
    catalog = existing_catalog(fdp, datasets=2)
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]

    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, [*args, *FDP_ARGS, "-c", str(catalog)])
        run(isolated_cli_runner, [*args, *FDP_ARGS, "-c", str(catalog)])

    assert list(fdp.of_type("catalog")) == [catalog]
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Existing catalog")
    assert len(list(fdp.records[catalog].objects(catalog, DCAT.dataset))) == 3
    assert_fdp_consistent(fdp)


def test_ega_updates_given_catalog_and_keeps_its_other_datasets(fdp, default_ega_dataset, isolated_cli_runner):
    # Arrange: a catalog in the FDP with two datasets not from this push
    catalog = existing_catalog(fdp, datasets=2)
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]
    fdp_args = [*FDP_ARGS, "-c", str(catalog), "--update-catalog"]

    # Act
    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, args + fdp_args)
        run(isolated_cli_runner, args + fdp_args)

    # Assert: the given catalog is updated with the mapped Catalog, and still lists its other datasets
    assert list(fdp.of_type("catalog")) == [catalog]
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Example EGA catalog")
    assert len(list(fdp.records[catalog].objects(catalog, DCAT.dataset))) == 3
    assert_contact_point(fdp, catalog)
    assert_fdp_consistent(fdp)


def test_xds_pushes_example_datasets_with_contact_points(fdp, isolated_cli_runner):
    # Arrange: XDS has no Catalog, so its datasets go into a given catalog
    catalog = existing_catalog(fdp)
    example_csv = EXAMPLES / "xds" / "input_example.csv"
    args = ["-c", str(EXAMPLES / "xds" / "example_config.toml"), "xds", "--input", str(example_csv), "map-xds"]

    # Act
    run(isolated_cli_runner, args + FDP_ARGS + ["-c", str(catalog)])

    # Assert: one Dataset per row of the example CSV
    datasets = list(fdp.of_type("dataset"))
    assert len(datasets) == 5
    assert list(fdp.of_type("catalog")) == [catalog]
    titles = {str(fdp.records[d].value(d, DCTERMS.title)) for d in datasets}
    assert titles == {
        "Hospital A - CT - 2024",
        "Hospital A - MR - 2024",
        "Hospital B - CT - 2024",
        "Hospital B - CT - 2023",
        "Máxima - CT - 2023",
    }
    for dataset in datasets:
        assert_contact_point(fdp, dataset)
    assert_fdp_consistent(fdp)


def test_xds_rerun_adds_the_datasets_again(fdp, isolated_cli_runner):
    """The identifier is a prefix and a new UUID on every run, so the FDP output cannot find a dataset again."""
    catalog = existing_catalog(fdp)
    example_csv = EXAMPLES / "xds" / "input_example.csv"
    args = ["-c", str(EXAMPLES / "xds" / "example_config.toml"), "xds", "--input", str(example_csv), "map-xds"]

    run(isolated_cli_runner, args + FDP_ARGS + ["-c", str(catalog)])
    run(isolated_cli_runner, args + FDP_ARGS + ["-c", str(catalog)])

    assert len(list(fdp.of_type("dataset"))) == 10
    assert_fdp_consistent(fdp)


def test_xds_without_catalog_fails(fdp, isolated_cli_runner):
    args = ["xds", "--input", str(EXAMPLES / "xds" / "input_example.csv"), "map-xds"]

    result = isolated_cli_runner.invoke(
        cli_click, ["-c", str(EXAMPLES / "xds" / "example_config.toml"), *args, *FDP_ARGS]
    )

    # Reported as an error of the push, not as a traceback
    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "No catalog URI set to push to" in result.output
    assert fdp.records == {}


def xnat_metadata(description="In this project, we test xnat and dcat and make sure a description appears."):
    """Metadata as XNATInput gathers it from the XNAT server, for one project."""
    project_uri = "https://xnat.example.com/data/archive/projects/test_img2catalog"
    dataset = {
        "title": ["Basic test project to test the img2catalog"],
        "description": [description],
        "creator": [{"name": ["prof. Albus Dumbledore"]}],
        "keyword": ["demo", "test"],
        "identifier": project_uri,
        "issued": datetime.datetime(2024, 1, 1),
        "modified": datetime.datetime(2024, 1, 1),
        "uri": project_uri,
    }
    return {"catalog": [{"uri": "https://xnat.example.com", "dataset": [project_uri]}], "dataset": [dataset]}


def test_xnat_pushes_catalog_and_datasets_with_contact_points(fdp, isolated_cli_runner):
    args = ["-c", str(EXAMPLES / "xnat" / "example-config.toml"), "xnat", "--server", "https://xnat.example.com"]

    # Act
    xnat_server = patch("xnat.connect", return_value=MagicMock())
    # The project description changes between the two runs
    metadata = [xnat_metadata(), xnat_metadata("Updated description")]
    xnat_projects = patch("img2catalog.cli_app.XNATInput.get_metadata", side_effect=metadata)
    with xnat_server, xnat_projects:
        run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS])
        first = dict(fdp.records)
        run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS])

    # Assert: the XNAT Catalog is created once and found again by its title, with the dataset in it
    catalogs, datasets = list(fdp.of_type("catalog")), list(fdp.of_type("dataset"))
    assert (len(catalogs), len(datasets)) == (1, 1)
    assert set(fdp.records) == set(first)
    assert fdp.records[catalogs[0]].value(catalogs[0], DCTERMS.title) == Literal("Example XNAT catalog")
    assert fdp.records[datasets[0]].value(datasets[0], DCTERMS.description) == Literal("Updated description")
    assert_contact_point(fdp, catalogs[0])
    assert_contact_point(fdp, datasets[0])
    assert_fdp_consistent(fdp)


def test_ega_skips_distributions_of_dataset_that_failed(fdp, default_ega_dataset, isolated_cli_runner, caplog):
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]
    create_record = fdp.post_serialized

    def refuse_datasets(resource_type, metadata):
        if resource_type == "dataset":
            raise ValueError("400 Bad Request")
        return create_record(resource_type, metadata)

    ega = patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset])
    with ega, patch.object(fdp, "post_serialized", side_effect=refuse_datasets):
        result = isolated_cli_runner.invoke(cli_click, args + FDP_ARGS)

    # The failed push is reported, so that scripts notice that the FDP is not up to date
    assert result.exit_code == 1
    assert "1 record(s) could not be pushed to the FDP: dataset" in result.output
    assert list(fdp.of_type("dataset")) == []
    assert list(fdp.of_type("distribution")) == []
    assert "as its Dataset was not pushed to the FDP" in caplog.text


def test_ega_reports_failed_distribution_but_pushes_the_rest(fdp, default_ega_dataset, isolated_cli_runner):
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]
    create_record = fdp.post_serialized

    def refuse_distributions(resource_type, metadata):
        if resource_type == "distribution":
            raise ValueError("400 Bad Request")
        return create_record(resource_type, metadata)

    ega = patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset])
    with ega, patch.object(fdp, "post_serialized", side_effect=refuse_distributions):
        result = isolated_cli_runner.invoke(cli_click, args + FDP_ARGS)

    assert result.exit_code == 1
    assert "1 record(s) could not be pushed to the FDP: distribution" in result.output
    assert len(list(fdp.of_type("dataset"))) == 1
    assert list(fdp.of_type("distribution")) == []


def test_ega_pushes_distributions_when_publishing_updated_dataset_fails(fdp, default_ega_dataset, isolated_cli_runner):
    """The dataset is updated, so its Distributions are still pushed into it; the push is reported as failed."""
    # Arrange: pushed once, then a file of the dataset changed in EGA
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]
    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, args + FDP_ARGS)
        get_record = fdp.get

        def state_unreachable(url, headers, timeout):
            if url.endswith("/meta"):
                raise requests.ConnectionError("timeout")
            return get_record(url, headers, timeout)

        default_ega_dataset["files"][0]["filesize"] = 5000

        # Act
        with patch.object(fdp, "get", side_effect=state_unreachable):
            result = isolated_cli_runner.invoke(cli_click, args + FDP_ARGS)

    # Assert
    assert result.exit_code == 1
    assert "publishing it failed" in result.output
    sizes = {str(size) for d in fdp.of_type("distribution") for size in fdp.records[d].objects(d, DCAT.byteSize)}
    assert sizes == {"7000"}


def test_push_without_catalog_and_sparql_warns_about_new_catalogs(
    fdp, default_ega_dataset, isolated_cli_runner, caplog
):
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]
    fdp_args = ["fdp", "--fdp", FDP_URL, "-u", "user", "-p", "password"]

    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, args + fdp_args)

    assert "a new catalog with new datasets is created on every push" in caplog.text


def test_xnat_removed_distribution_link_stays_removed(fdp, isolated_cli_runner):
    """Only links to children in the FDP are kept on an update, so a link removed in XNAT is removed in the FDP."""
    args = ["-c", str(EXAMPLES / "xnat" / "example-config.toml"), "xnat", "--server", "https://xnat.example.com"]
    link = URIRef("https://xnat.example.com/data/projects/test_img2catalog")
    with_link = xnat_metadata()
    with_link["dataset"][0]["distribution"] = [str(link)]

    with patch("xnat.connect", return_value=MagicMock()):
        with patch("img2catalog.cli_app.XNATInput.get_metadata", return_value=with_link):
            run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS])
        dataset = next(iter(fdp.of_type("dataset")))
        assert (dataset, DCAT.distribution, link) in fdp.records[dataset]
        with patch("img2catalog.cli_app.XNATInput.get_metadata", side_effect=xnat_metadata):
            run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS])

    assert (dataset, DCAT.distribution, link) not in fdp.records[dataset]


def test_xnat_pushes_into_given_catalog_without_changing_it(fdp, isolated_cli_runner):
    catalog = existing_catalog(fdp)
    args = ["-c", str(EXAMPLES / "xnat" / "example-config.toml"), "xnat", "--server", "https://xnat.example.com"]

    xnat_server = patch("xnat.connect", return_value=MagicMock())
    xnat_projects = patch("img2catalog.cli_app.XNATInput.get_metadata", side_effect=xnat_metadata)
    with xnat_server, xnat_projects:
        run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS, "-c", str(catalog)])

    assert list(fdp.of_type("catalog")) == [catalog]
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Existing catalog")
    assert len(fdp.of_type("dataset")) == 1
    assert_fdp_consistent(fdp)


def ega_args():
    return ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]


def invoke(runner, args, datasets):
    """Run the CLI with these EGA datasets, without asserting on the exit code."""
    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=datasets):
        return runner.invoke(cli_click, args)


def refuse_fdp_root(fdp):
    """Make reading the FDP itself fail, as when the FDP is briefly unreachable."""
    get_record = fdp.get

    def get(url, headers, timeout):
        if url == FDP_URL:
            raise requests.ConnectionError("timeout")
        return get_record(url, headers, timeout)

    return patch.object(fdp, "get", side_effect=get)


def add_record(fdp, uri, record_type, graph):
    """Put a record in the FDP as it is found with SPARQL, without going through the FDP API."""
    fdp.records[uri] = graph
    fdp.record_types[uri] = record_type
    fdp.states[uri] = "PUBLISHED"


def remove_record(fdp, uri):
    del fdp.records[uri], fdp.record_types[uri], fdp.states[uri]


def test_ega_fails_without_pushing_when_the_fdp_root_cannot_be_read(fdp, default_ega_dataset, isolated_cli_runner):
    """Without the URI of the FDP, the catalog would get the wrong parent and be created again on every push."""
    with refuse_fdp_root(fdp):
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert "Could not read the FDP root" in result.output
    assert fdp.records == {}


def test_ega_pushes_into_given_catalog_when_the_fdp_root_cannot_be_read_to_update_it(
    fdp, default_ega_dataset, isolated_cli_runner
):
    catalog = existing_catalog(fdp)

    with refuse_fdp_root(fdp):
        result = invoke(
            isolated_cli_runner, ega_args() + FDP_ARGS + ["-c", str(catalog), "--update-catalog"], [default_ega_dataset]
        )

    # The catalog is not updated, which is reported, but the datasets are still pushed into it
    assert result.exit_code == 1
    assert f"catalog {catalog}: Could not read the FDP root" in result.output
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Existing catalog")
    assert len(fdp.of_type("dataset")) == 1
    assert len(fdp.of_type("distribution")) == 1


def test_ega_rerun_updates_datasets_when_the_fdp_root_cannot_be_read(
    fdp, default_ega_dataset, isolated_cli_runner, caplog
):
    """The root is not needed to push into a given catalog; the records found are then only trusted on the FDP URL."""
    catalog = existing_catalog(fdp)
    args = ega_args() + FDP_ARGS + ["-c", str(catalog)]
    assert invoke(isolated_cli_runner, args, [default_ega_dataset]).exit_code == 0

    with refuse_fdp_root(fdp), caplog.at_level("WARNING"):
        result = invoke(isolated_cli_runner, args, [default_ega_dataset])

    assert result.exit_code == 0, result.output
    assert "Only accepting records of" in caplog.text
    assert len(fdp.of_type("dataset")) == 1


def test_ega_stops_when_two_catalogs_have_the_title_of_the_catalog(fdp, default_ega_dataset, isolated_cli_runner):
    first = existing_catalog(fdp, title="Example EGA catalog")
    second = existing_catalog(fdp, title="Example EGA catalog")

    result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 1
    assert "More than one catalog titled 'Example EGA catalog'" in result.output
    assert "give the one to use with -c" in result.output
    assert set(fdp.of_type("catalog")) == {first, second}
    assert fdp.of_type("dataset") == {}


def test_ega_ignores_catalog_with_its_title_that_is_not_in_the_fdp_root(fdp, default_ega_dataset, isolated_cli_runner):
    """A catalog is found by its title within the FDP itself, so records of another FDP are not updated."""
    foreign = existing_catalog(fdp, title="Example EGA catalog", parent=URIRef("http://other-fdp.example.com"))

    result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 0, result.output
    assert len(fdp.of_type("catalog")) == 2
    assert not list(fdp.records[foreign].objects(foreign, DCAT.contactPoint)), "the foreign catalog was updated"
    assert not list(fdp.records[foreign].objects(foreign, DCAT.dataset))


def test_ega_does_not_update_catalog_found_outside_the_fdp(fdp, default_ega_dataset, isolated_cli_runner):
    """A forged SPARQL result must not receive the authenticated requests of the FDP client."""
    forged = URIRef("http://attacker.invalid/catalog/1")
    graph = Graph()
    graph.add((forged, RDF.type, DCAT.Catalog))
    graph.add((forged, DCTERMS.title, Literal("Example EGA catalog")))
    graph.add((forged, DCTERMS.isPartOf, FDP_ROOT))
    add_record(fdp, forged, "catalog", graph)
    before = set(graph)

    with patch.object(fdp, "get", wraps=fdp.get) as get, patch.object(
        fdp, "update_serialized", wraps=fdp.update_serialized
    ) as update:
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 1
    assert "not a record of the FDP" in result.output
    assert not [call for call in get.call_args_list if "attacker" in str(call.args[0])]
    update.assert_not_called()
    assert set(fdp.records[forged]) == before
    assert fdp.of_type("dataset") == {}


def test_ega_does_not_update_distribution_found_outside_the_fdp(fdp, default_ega_dataset, isolated_cli_runner):
    # Arrange: pushed once, after which the SPARQL store holds the distribution as a record on another host
    assert invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset]).exit_code == 0
    (distribution,) = fdp.of_type("distribution")
    forged = URIRef("http://attacker.invalid/distribution/1")
    graph = Graph() + fdp.records[distribution]
    rewrite_graph_subject(graph, distribution, forged)
    remove_record(fdp, distribution)
    add_record(fdp, forged, "distribution", graph)
    before = set(graph)

    # Act
    with patch.object(fdp, "get", wraps=fdp.get) as get, patch.object(
        fdp, "update_serialized", wraps=fdp.update_serialized
    ) as update:
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    # Assert
    assert result.exit_code == 1
    assert "not a record of the FDP" in result.output
    assert not [call for call in get.call_args_list if "attacker" in str(call.args[0])]
    assert all(call.args[0] != forged for call in update.call_args_list)
    assert set(fdp.records[forged]) == before


def test_ega_distributions_are_found_within_their_own_dataset(fdp, default_ega_dataset, isolated_cli_runner):
    """Datasets with the same file formats each keep their own Distributions when rerunning."""
    default_ega_dataset["files"].append({"accession_id": "EGAF00000000003", "filesize": 500, "extension": "vcf"})
    second = copy.deepcopy(default_ega_dataset)
    second.update(accession_id="EGAD00001005084", title="Second dataset")
    datasets = [default_ega_dataset, second]

    first_run = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, datasets)
    first = set(fdp.records)
    second_run = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, datasets)

    assert (first_run.exit_code, second_run.exit_code) == (0, 0), second_run.output
    assert set(fdp.records) == first
    assert len(fdp.of_type("dataset")) == 2
    parents = Counter(fdp.records[d].value(d, DCTERMS.isPartOf) for d in fdp.of_type("distribution"))
    assert sorted(parents.values()) == [2, 2]
    assert set(parents) == set(fdp.of_type("dataset"))
    assert_fdp_consistent(fdp)


def test_ega_reports_two_distributions_with_the_same_format_in_a_dataset(fdp, default_ega_dataset, isolated_cli_runner):
    assert invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset]).exit_code == 0
    (distribution,) = fdp.of_type("distribution")
    fdp.create_and_publish("distribution", Graph() + fdp.records[distribution])

    result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 1
    assert "1 record(s) could not be pushed to the FDP: distribution" in result.output
    assert "More than one distribution with format" in result.output
    assert len(fdp.of_type("distribution")) == 2


def test_ega_pushes_datasets_into_given_catalog_when_updating_it_fails(fdp, default_ega_dataset, isolated_cli_runner):
    catalog = existing_catalog(fdp)
    update_record = fdp.update_serialized

    def refuse_catalog(resource_uri, metadata):
        if resource_uri == catalog:
            raise ValueError("400 Bad Request")
        return update_record(resource_uri, metadata)

    with patch.object(fdp, "update_serialized", side_effect=refuse_catalog):
        result = invoke(
            isolated_cli_runner, ega_args() + FDP_ARGS + ["-c", str(catalog), "--update-catalog"], [default_ega_dataset]
        )

    assert result.exit_code == 1
    assert f"1 record(s) could not be pushed to the FDP: catalog {catalog}: 400 Bad Request" in result.output
    assert fdp.records[catalog].value(catalog, DCTERMS.title) == Literal("Existing catalog")
    assert len(fdp.of_type("dataset")) == 1
    assert len(fdp.of_type("distribution")) == 1


def test_ega_pushes_nothing_when_the_catalog_cannot_be_created(fdp, default_ega_dataset, isolated_cli_runner):
    create_record = fdp.post_serialized

    def refuse_catalogs(resource_type, metadata):
        if resource_type == "catalog":
            raise ValueError("400 Bad Request")
        return create_record(resource_type, metadata)

    with patch.object(fdp, "post_serialized", side_effect=refuse_catalogs):
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit)
    assert (
        "Could not push catalog 'Example EGA catalog' to the FDP, so no records are pushed: 400 Bad Request"
        in result.output
    )
    assert fdp.records == {}


def renamed_catalog_config(tmp_path):
    """The EGA example configuration, with the title of the catalog changed."""
    config = (EXAMPLES / "ega" / "example_config.toml").read_text()
    assert 'title = "Example EGA catalog"' in config
    path = tmp_path / "renamed.toml"
    path.write_text(config.replace('title = "Example EGA catalog"', 'title = "Renamed EGA catalog"'))
    return path


def test_ega_refuses_new_catalog_when_its_datasets_are_in_another_catalog(
    fdp, default_ega_dataset, isolated_cli_runner, tmp_path
):
    """Renaming the catalog in the config must not create a second catalog with every dataset again."""
    # Arrange: pushed once under the original title
    assert invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset]).exit_code == 0
    records = set(fdp.records)
    (catalog,) = fdp.of_type("catalog")
    renamed = ["-c", str(renamed_catalog_config(tmp_path)), *ega_args()[2:]]

    # Act
    result = invoke(isolated_cli_runner, renamed + FDP_ARGS, [default_ega_dataset])

    # Assert
    assert result.exit_code == 1
    assert "No catalog titled 'Renamed EGA catalog' is in the FDP" in result.output
    assert f"datasets of this push are already in catalog(s) {catalog}" in result.output
    assert set(fdp.records) == records


def test_ega_updates_renamed_catalog_when_given_with_its_uri(fdp, default_ega_dataset, isolated_cli_runner, tmp_path):
    assert invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset]).exit_code == 0
    records = set(fdp.records)
    (catalog,) = fdp.of_type("catalog")
    renamed = ["-c", str(renamed_catalog_config(tmp_path)), *ega_args()[2:]]

    result = invoke(
        isolated_cli_runner, renamed + FDP_ARGS + ["-c", str(catalog), "--update-catalog"], [default_ega_dataset]
    )

    assert result.exit_code == 0, result.output
    assert set(fdp.records) == records
    assert Literal("Renamed EGA catalog") in set(fdp.records[catalog].objects(catalog, DCTERMS.title))


def test_ega_creates_catalog_when_its_datasets_are_not_in_the_fdp(fdp, default_ega_dataset, isolated_cli_runner):
    """Datasets with other identifiers in another catalog do not stop a new catalog."""
    existing_catalog(fdp, datasets=2)

    result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert result.exit_code == 0, result.output
    assert len(fdp.of_type("catalog")) == 2


def test_ega_keeps_compressed_and_uncompressed_distributions_apart_on_rerun(
    fdp, default_ega_dataset, isolated_cli_runner
):
    """A .vcf and a .vcf.gz file are both TXT; the compression keeps their Distributions apart in the FDP."""
    default_ega_dataset["files"] = [
        {"accession_id": "EGAF00000000001", "filesize": 100, "extension": "vcf"},
        {"accession_id": "EGAF00000000002", "filesize": 200, "extension": "vcf.gz"},
    ]

    first_run = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])
    records = set(fdp.records)
    second_run = invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset])

    assert (first_run.exit_code, second_run.exit_code) == (0, 0), second_run.output
    assert set(fdp.records) == records
    distributions = fdp.of_type("distribution")
    assert len(distributions) == 2
    gzip = URIRef("http://www.iana.org/assignments/media-types/application/gzip")
    sizes = {
        fdp.records[d].value(d, DCAT.compressFormat): str(fdp.records[d].value(d, DCAT.byteSize)) for d in distributions
    }
    assert sizes == {None: "100", gzip: "200"}
    assert_fdp_consistent(fdp)


def test_ega_pushes_into_catalog_found_by_its_title_without_changing_it(fdp, default_ega_dataset, isolated_cli_runner):
    """A catalog in the FDP with the title of the mapped Catalog gets the datasets, but keeps its metadata."""
    catalog = existing_catalog(fdp, title="Example EGA catalog", datasets=2)

    with patch.object(fdp, "update_serialized", wraps=fdp.update_serialized) as update:
        run_twice = [invoke(isolated_cli_runner, ega_args() + FDP_ARGS, [default_ega_dataset]) for _ in range(2)]

    assert all(result.exit_code == 0 for result in run_twice), run_twice[-1].output
    assert catalog not in [call.args[0] for call in update.call_args_list]
    assert list(fdp.of_type("catalog")) == [catalog]
    assert not list(fdp.records[catalog].objects(catalog, DCAT.contactPoint))
    assert len(list(fdp.records[catalog].objects(catalog, DCAT.dataset))) == 3


def test_ega_updates_catalog_found_by_its_title_with_update_catalog(fdp, default_ega_dataset, isolated_cli_runner):
    catalog = existing_catalog(fdp, title="Example EGA catalog", datasets=2)

    run_twice = [
        invoke(isolated_cli_runner, ega_args() + FDP_ARGS + ["--update-catalog"], [default_ega_dataset])
        for _ in range(2)
    ]

    assert all(result.exit_code == 0 for result in run_twice), run_twice[-1].output
    assert list(fdp.of_type("catalog")) == [catalog]
    assert_contact_point(fdp, catalog)
    assert len(list(fdp.records[catalog].objects(catalog, DCAT.dataset))) == 3


def _xds_example_with_identifiers(tmp_path, identifiers=("ds-a", "ds-b", "ds-c", "ds-d")):
    """The XDS example, with a column of given identifiers that the configuration maps to the identifier."""
    config = tmp_path / "config.toml"
    config.write_text(
        (EXAMPLES / "xds" / "example_config.toml")
        .read_text()
        .replace('# "datasetId" = "identifier"', '"datasetId" = "identifier"')
    )
    csv = tmp_path / "with_identifiers.csv"
    lines = (EXAMPLES / "xds" / "input_example.csv").read_text().splitlines()
    rows = [f"datasetId,{lines[0]}"] + [f"{identifier},{line}" for identifier, line in zip(identifiers, lines[1:])]
    csv.write_text("\n".join(rows) + "\n")
    return config, csv


def _identifier(fdp, record):
    return str(fdp.records[record].value(record, DCTERMS.identifier))


def test_identifier_from_fdp_sets_identifier_of_created_datasets_to_their_url(fdp, isolated_cli_runner):
    catalog = existing_catalog(fdp)
    args = [
        "-c",
        str(EXAMPLES / "xds" / "example_config.toml"),
        "xds",
        "--input",
        str(EXAMPLES / "xds" / "input_example.csv"),
        "map-xds",
    ]

    run(isolated_cli_runner, args + FDP_ARGS + ["-c", str(catalog), "--identifier-from-fdp"])

    datasets = list(fdp.of_type("dataset"))
    assert len(datasets) == 5
    for dataset in datasets:
        assert _identifier(fdp, dataset) == str(dataset)
        assert_contact_point(fdp, dataset)
    assert_fdp_consistent(fdp)


def test_without_identifier_from_fdp_the_identifier_is_the_generated_one(fdp, isolated_cli_runner):
    catalog = existing_catalog(fdp)
    args = [
        "-c",
        str(EXAMPLES / "xds" / "example_config.toml"),
        "xds",
        "--input",
        str(EXAMPLES / "xds" / "input_example.csv"),
        "map-xds",
    ]

    run(isolated_cli_runner, args + FDP_ARGS + ["-c", str(catalog)])

    for dataset in fdp.of_type("dataset"):
        assert _identifier(fdp, dataset).startswith("https://www.example.com/img-123/")
        assert _identifier(fdp, dataset) != str(dataset)


def test_identifier_from_fdp_leaves_updated_datasets_as_they_are(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    config, csv = _xds_example_with_identifiers(tmp_path)
    args = ["-c", str(config), "xds", "--input", str(csv), "map-xds", *FDP_ARGS, "-c", str(catalog)]

    run(isolated_cli_runner, args)
    run(isolated_cli_runner, [*args, "--identifier-from-fdp"])

    datasets = list(fdp.of_type("dataset"))
    assert len(datasets) == 4, "the rerun updated the datasets instead of adding them"
    assert {_identifier(fdp, d) for d in datasets} == {f"https://www.example.com/img-123/ds-{x}" for x in "abcd"}
    assert_fdp_consistent(fdp)


def test_identifier_from_fdp_replaces_given_identifiers_of_created_datasets(fdp, isolated_cli_runner, tmp_path, caplog):
    catalog = existing_catalog(fdp)
    config, csv = _xds_example_with_identifiers(tmp_path)

    run(
        isolated_cli_runner,
        [
            "-c",
            str(config),
            "xds",
            "--input",
            str(csv),
            "map-xds",
            *FDP_ARGS,
            "-c",
            str(catalog),
            "--identifier-from-fdp",
        ],
    )

    for dataset in fdp.of_type("dataset"):
        assert _identifier(fdp, dataset) == str(dataset)
    assert "replaces the identifiers from the column mapped to 'identifier'" in caplog.text


def test_identifier_from_fdp_reports_a_dataset_whose_identifier_could_not_be_set(fdp, isolated_cli_runner):
    catalog = existing_catalog(fdp)
    original_update = fdp.update_serialized

    def refuse_update(resource_uri, metadata):
        raise requests.HTTPError("500 Server Error")

    fdp.update_serialized = refuse_update
    args = [
        "-c",
        str(EXAMPLES / "xds" / "example_config.toml"),
        "xds",
        "--input",
        str(EXAMPLES / "xds" / "input_example.csv"),
        "map-xds",
    ]

    result = isolated_cli_runner.invoke(
        cli_click, args + FDP_ARGS + ["-c", str(catalog), "--identifier-from-fdp"], catch_exceptions=False
    )
    fdp.update_serialized = original_update

    assert result.exit_code == 1
    assert "setting its identifier to its URL failed" in result.output
    assert len(fdp.of_type("dataset")) == 5, "the datasets are created, and reported"


# --report: a CSV with one row per dataset of the push


def _xds_args(config=EXAMPLES / "xds" / "example_config.toml", csv=EXAMPLES / "xds" / "input_example.csv"):
    return ["-c", str(config), "xds", "--input", str(csv), "map-xds"]


XDS_EXAMPLE_TITLES = [
    "Hospital A - CT - 2024",
    "Hospital A - MR - 2024",
    "Hospital B - CT - 2024",
    "Hospital B - CT - 2023",
    "Máxima - CT - 2023",
]


def _read_report(path):
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf"), "the report starts with a UTF-8 BOM, so Excel reads it as UTF-8"
    with path.open(encoding="utf-8-sig", newline="") as report_file:
        return list(csv.DictReader(report_file))


def test_report_lists_created_datasets_with_their_identifiers(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "report.csv"

    run(isolated_cli_runner, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)])

    rows = _read_report(report)
    assert list(rows[0]) == ["title", "source_identifier", "identifier", "status", "fdp_uri", "error"]
    assert len(rows) == 5
    # Every row has the title of its own dataset; accented characters are kept
    assert sorted(row["title"] for row in rows) == sorted(XDS_EXAMPLE_TITLES)
    for row in rows:
        dataset = URIRef(row["fdp_uri"])
        assert row["title"] == str(fdp.records[dataset].value(dataset, DCTERMS.title))
    for row in rows:
        assert row["status"] == "created"
        assert row["error"] == ""
        assert row["source_identifier"].startswith("https://www.example.com/img-123/")
        assert row["identifier"] == row["source_identifier"]
        assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")
        assert _identifier(fdp, URIRef(row["fdp_uri"])) == row["identifier"]


def test_report_with_identifier_from_fdp_holds_the_url_as_identifier(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "report.csv"

    run(
        isolated_cli_runner,
        _xds_args() + FDP_ARGS + ["-c", str(catalog), "--identifier-from-fdp", "--report", str(report)],
    )

    rows = _read_report(report)
    assert len(rows) == 5
    for row in rows:
        assert row["status"] == "created"
        assert row["identifier"] == row["fdp_uri"]
        assert row["source_identifier"] != row["identifier"]
        assert _identifier(fdp, URIRef(row["fdp_uri"])) == row["identifier"]


def test_report_lists_updated_datasets(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    config, csv = _xds_example_with_identifiers(tmp_path)
    args = _xds_args(config, csv) + FDP_ARGS + ["-c", str(catalog)]
    run(isolated_cli_runner, args)
    report = tmp_path / "report.csv"

    run(isolated_cli_runner, [*args, "--identifier-from-fdp", "--report", str(report)])

    rows = _read_report(report)
    assert {row["source_identifier"] for row in rows} == {f"https://www.example.com/img-123/ds-{x}" for x in "abcd"}
    for row in rows:
        assert row["status"] == "updated"
        assert row["identifier"] == row["source_identifier"], "updated datasets keep their identifier"
        assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")


def test_report_is_written_when_datasets_fail(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    original_create = fdp.post_serialized
    calls = []

    def fail_second_dataset(resource_type, metadata):
        if resource_type == "dataset":
            calls.append(metadata)
            if len(calls) == 2:
                raise requests.HTTPError("500 Server Error")
        return original_create(resource_type, metadata)

    fdp.post_serialized = fail_second_dataset
    report = tmp_path / "report.csv"

    result = isolated_cli_runner.invoke(
        cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)], catch_exceptions=False
    )

    assert result.exit_code == 1
    rows = _read_report(report)
    assert [row["status"] for row in rows] == ["created", "failed", "created", "created", "created"]
    failed = rows[1]
    assert failed["source_identifier"]
    assert failed["title"]
    assert failed["identifier"] == ""
    assert failed["fdp_uri"] == ""
    assert failed["error"] == "500 Server Error"
    assert all(row["error"] == "" for row in rows if row is not failed)


def test_report_lists_datasets_whose_identifier_could_not_be_set(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)

    def refuse_update(resource_uri, metadata):
        raise requests.HTTPError("500 Server Error")

    fdp.update_serialized = refuse_update
    report = tmp_path / "report.csv"

    result = isolated_cli_runner.invoke(
        cli_click,
        _xds_args() + FDP_ARGS + ["-c", str(catalog), "--identifier-from-fdp", "--report", str(report)],
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    rows = _read_report(report)
    assert len(rows) == 5
    for row in rows:
        assert row["status"] == "identifier-not-set"
        assert row["error"] == "identifier not set to its URL: 500 Server Error"
        assert row["identifier"] == row["source_identifier"], "the dataset kept the identifier it was pushed with"
        assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")


def test_report_lists_every_dataset_as_failed_when_there_is_no_catalog(fdp, isolated_cli_runner, tmp_path):
    report = tmp_path / "report.csv"

    result = isolated_cli_runner.invoke(cli_click, _xds_args() + FDP_ARGS + ["--report", str(report)])

    assert result.exit_code == 1
    assert "No catalog URI set to push to" in result.output
    rows = _read_report(report)
    assert len(rows) == 5
    assert {row["status"] for row in rows} == {"failed"}
    assert all(row["error"].startswith("not pushed, as there is no catalog to push it into") for row in rows)


def test_existing_report_stops_before_pushing_and_is_kept(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "report.csv"
    report.write_text("earlier report\n")

    result = isolated_cli_runner.invoke(
        cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)]
    )

    assert result.exit_code == 2, "a usage error, before the FDP is logged in to"
    assert "already exists" in result.output
    assert report.read_text() == "earlier report\n"
    assert list(fdp.of_type("dataset")) == []


def test_report_in_a_missing_folder_stops_before_pushing(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "missing" / "report.csv"

    result = isolated_cli_runner.invoke(
        cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)]
    )

    assert result.exit_code == 2
    assert "of the report file does not exist" in result.output
    assert list(fdp.of_type("dataset")) == []


def test_report_lists_updated_datasets_that_may_not_be_published(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    config, csv_file = _xds_example_with_identifiers(tmp_path)
    args = _xds_args(config, csv_file) + FDP_ARGS + ["-c", str(catalog)]
    run(isolated_cli_runner, args)
    get_record = fdp.get

    def state_unreachable(url, headers, timeout):
        if url.endswith("/meta"):
            raise requests.ConnectionError("timeout")
        return get_record(url, headers, timeout)

    report = tmp_path / "report.csv"
    with patch.object(fdp, "get", side_effect=state_unreachable):
        result = isolated_cli_runner.invoke(cli_click, [*args, "--report", str(report)], catch_exceptions=False)

    assert result.exit_code == 1
    rows = _read_report(report)
    assert len(rows) == 4
    for row in rows:
        assert row["status"] == "updated"
        assert row["fdp_uri"]
        assert row["error"].startswith("may not be published: ")


def test_report_lists_created_datasets_that_are_not_published(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    fdp.publish_fails = True
    report = tmp_path / "report.csv"

    result = isolated_cli_runner.invoke(
        cli_click,
        _xds_args() + FDP_ARGS + ["-c", str(catalog), "--identifier-from-fdp", "--report", str(report)],
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    rows = _read_report(report)
    assert len(rows) == 5
    for row in rows:
        assert row["status"] == "created"
        assert row["identifier"] == row["fdp_uri"]
        assert fdp.states[URIRef(row["fdp_uri"])] == "DRAFT"
        assert row["error"] == "not published: FDP not reachable"


def test_report_names_the_distributions_that_failed(fdp, default_ega_dataset, isolated_cli_runner, tmp_path):
    create_record = fdp.post_serialized

    def refuse_distributions(resource_type, metadata):
        if resource_type == "distribution":
            raise ValueError("400 Bad Request")
        return create_record(resource_type, metadata)

    report = tmp_path / "report.csv"
    with patch.object(fdp, "post_serialized", side_effect=refuse_distributions):
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS + ["--report", str(report)], [default_ega_dataset])

    assert result.exit_code == 1
    (row,) = _read_report(report)
    assert row["status"] == "created"
    assert row["fdp_uri"]
    assert row["error"].startswith("distribution http://publications.europa.eu/resource/authority/file-type/")
    assert "not pushed: 400 Bad Request" in row["error"]


def test_xnat_report_lists_its_dataset(fdp, isolated_cli_runner, tmp_path):
    report = tmp_path / "report.csv"
    args = ["-c", str(EXAMPLES / "xnat" / "example-config.toml"), "xnat", "--server", "https://xnat.example.com"]

    xnat_server = patch("xnat.connect", return_value=MagicMock())
    xnat_projects = patch("img2catalog.cli_app.XNATInput.get_metadata", return_value=xnat_metadata())
    with xnat_server, xnat_projects:
        run(isolated_cli_runner, [*args, "map-xnat-hriv2", *FDP_ARGS, "--report", str(report)])

    (row,) = _read_report(report)
    assert row["title"] == "Basic test project to test the img2catalog"
    assert row["source_identifier"] == "https://xnat.example.com/data/archive/projects/test_img2catalog"
    assert row["identifier"] == row["source_identifier"]
    assert row["status"] == "created"
    assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")


def test_report_that_cannot_be_written_does_not_hide_the_error_of_the_push(fdp, isolated_cli_runner, tmp_path, caplog):
    report = tmp_path / "report.csv"

    with patch("img2catalog.cli_app.write_report", side_effect=OSError("No space left on device")):
        result = isolated_cli_runner.invoke(cli_click, _xds_args() + FDP_ARGS + ["--report", str(report)])

    assert result.exit_code == 1
    assert "No catalog URI set to push to" in result.output
    assert "Could not write the report file" in caplog.text
    assert "No space left on device" in caplog.text
    assert not report.exists(), "the partly written report is removed"


def test_report_that_cannot_be_written_after_a_push_is_an_error(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "report.csv"

    with patch("img2catalog.cli_app.write_report", side_effect=OSError("No space left on device")):
        result = isolated_cli_runner.invoke(
            cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)]
        )

    assert result.exit_code == 1
    assert "Could not write the report file" in result.output
    assert "the partly written file is removed" in result.output
    assert "No space left on device" in result.output
    assert len(fdp.of_type("dataset")) == 5
    assert not report.exists()


def test_report_names_a_catalog_that_could_not_be_published(fdp, default_ega_dataset, isolated_cli_runner, tmp_path):
    """The datasets are pushed into the new catalog, which stays a draft, so the FDP does not show them."""
    publish = fdp.publish_record

    def refuse_catalogs(record_url):
        if fdp.record_types[URIRef(record_url)] == "catalog":
            raise requests.ConnectionError("FDP not reachable")
        return publish(record_url)

    report = tmp_path / "report.csv"
    with patch.object(fdp, "publish_record", side_effect=refuse_catalogs):
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS + ["--report", str(report)], [default_ega_dataset])

    assert result.exit_code == 1
    assert "was created, but publishing it failed" in result.output
    (catalog,) = fdp.of_type("catalog")
    assert fdp.states[catalog] == "DRAFT"
    (dataset,) = fdp.of_type("dataset")
    assert fdp.states[dataset] == "PUBLISHED"
    (row,) = _read_report(report)
    assert row["status"] == "created"
    assert row["fdp_uri"] == str(dataset)
    assert row["error"] == f"catalog {catalog}: not published: FDP not reachable"


def test_ega_report_lists_its_datasets(fdp, default_ega_dataset, isolated_cli_runner, tmp_path):
    report = tmp_path / "report.csv"
    args = ["-c", str(EXAMPLES / "ega" / "example_config.toml"), "ega", "-a", "EGAD00001005083", "map-ega-hriv2"]

    with patch("img2catalog.cli_app.fetch_ega_datasets", return_value=[default_ega_dataset]):
        run(isolated_cli_runner, args + FDP_ARGS + ["--report", str(report)])

    rows = _read_report(report)
    assert len(rows) == 1
    assert rows[0]["status"] == "created"
    assert rows[0]["title"] == default_ega_dataset["title"]
    assert rows[0]["source_identifier"] == "https://ega-archive.org/datasets/EGAD00001005083"
    assert rows[0]["identifier"] == rows[0]["source_identifier"]


def test_report_is_written_when_the_push_gets_sigterm(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    report = tmp_path / "report.csv"
    push_dataset = FDPOutput.push_dataset
    pushed = []

    def terminate_at_third(self, dataset, catalog_uri):
        if len(pushed) == 2:
            os.kill(os.getpid(), signal.SIGTERM)
        pushed.append(dataset)
        return push_dataset(self, dataset, catalog_uri)

    with patch.object(FDPOutput, "push_dataset", terminate_at_third):
        result = isolated_cli_runner.invoke(
            cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)]
        )

    assert result.exit_code == 1
    assert "Stopped by SIGTERM: the push was stopped" in result.output
    assert signal.getsignal(signal.SIGTERM) is signal.SIG_DFL, "the handler is removed again"
    rows = _read_report(report)
    assert [row["status"] for row in rows] == ["created", "created", "failed", "failed", "failed"]
    assert all("the push stopped before it" in row["error"] for row in rows[2:])
    assert len(fdp.of_type("dataset")) == 2


def test_report_gives_the_url_of_a_dataset_created_when_the_answer_was_lost(fdp, isolated_cli_runner, tmp_path):
    """The FDP created the dataset, but the client got a timeout, so the dataset is looked up by its identifier."""
    catalog = existing_catalog(fdp)
    create = fdp.post_serialized

    def lose_the_answer(resource_type, metadata):
        create(resource_type, metadata)
        raise requests.ReadTimeout("read timed out")

    report = tmp_path / "report.csv"
    with patch.object(fdp, "post_serialized", side_effect=lose_the_answer):
        result = isolated_cli_runner.invoke(
            cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(report)]
        )

    assert result.exit_code == 1
    rows = _read_report(report)
    assert len(rows) == 5
    for row in rows:
        assert row["status"] == "failed"
        assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")
        assert row["identifier"] == row["source_identifier"]
        assert row["error"].startswith("read timed out; the FDP holds a dataset with this identifier at ")


def test_report_gives_the_url_of_a_dataset_whose_update_failed(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)
    config, csv_file = _xds_example_with_identifiers(tmp_path)
    args = _xds_args(config, csv_file) + FDP_ARGS + ["-c", str(catalog)]
    run(isolated_cli_runner, args)
    report = tmp_path / "report.csv"

    with patch.object(fdp, "update_serialized", side_effect=requests.HTTPError("500 Server Error")):
        result = isolated_cli_runner.invoke(cli_click, [*args, "--report", str(report)], catch_exceptions=False)

    assert result.exit_code == 1
    rows = _read_report(report)
    assert len(rows) == 4
    for row in rows:
        assert row["status"] == "failed"
        assert URIRef(row["fdp_uri"]) in fdp.of_type("dataset")
        assert row["identifier"] == row["source_identifier"]
        assert "500 Server Error" in row["error"]


def test_catalog_that_cannot_be_mapped_to_a_graph_is_reported(fdp, default_ega_dataset, isolated_cli_runner, tmp_path):
    report = tmp_path / "report.csv"
    with patch.object(HRICatalog, "to_graph", side_effect=ValueError("bad value")):
        result = invoke(isolated_cli_runner, ega_args() + FDP_ARGS + ["--report", str(report)], [default_ega_dataset])

    assert result.exit_code == 1
    assert isinstance(result.exception, SystemExit), "reported as an error, not a traceback"
    assert "so no records are pushed: bad value" in result.output
    (row,) = _read_report(report)
    assert row["status"] == "failed"
    assert row["error"].startswith("not pushed, as there is no catalog to push it into")
    assert fdp.records == {}


@pytest.mark.parametrize(
    "after",
    [
        [],
        ["--identifier-from-fdp"],
        ["-s", f"{FDP_URL}/sparql"],
        ["--update-catalog"],
    ],
)
def test_report_needs_a_path(fdp, isolated_cli_runner, tmp_path, after):
    """click takes the next word as the value of --report, also when it is another option, which is refused."""
    catalog = existing_catalog(fdp)

    with patch("img2catalog.cli_app.FDPOutput") as fdp_output:
        result = isolated_cli_runner.invoke(
            cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", *after]
        )

    assert result.exit_code == 2
    assert "'--report'" in result.output
    assert "requires an argument" in result.output or "needs the path of the report file" in result.output
    fdp_output.assert_not_called()
    assert not any(pathlib.Path(word).exists() for word in after), "no report file named after an option"
    assert list(fdp.of_type("dataset")) == []


@pytest.mark.parametrize("path", ["", " ", "-"])
def test_report_refuses_an_empty_or_option_like_path(fdp, isolated_cli_runner, path):
    catalog = existing_catalog(fdp)

    result = isolated_cli_runner.invoke(cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", path])

    assert result.exit_code == 2
    assert "'--report'" in result.output
    assert list(fdp.of_type("dataset")) == []


def test_report_refuses_a_folder(fdp, isolated_cli_runner, tmp_path):
    catalog = existing_catalog(fdp)

    result = isolated_cli_runner.invoke(
        cli_click, _xds_args() + FDP_ARGS + ["-c", str(catalog), "--report", str(tmp_path)]
    )

    assert result.exit_code == 2
    assert "is a directory" in result.output
    assert list(fdp.of_type("dataset")) == []


# An API key is only sent over HTTPS (or to a local FDP)
API_KEY_FDP_URL = FDP_URL.replace("http://", "https://")
API_KEY_ARGS = ["fdp", "--fdp", API_KEY_FDP_URL, "-s", f"{FDP_URL}/sparql"]


def xds_args(*fdp_args):
    return [
        "-c",
        str(EXAMPLES / "xds" / "example_config.toml"),
        "xds",
        "--input",
        str(EXAMPLES / "xds" / "input_example.csv"),
        "map-xds",
        *fdp_args,
    ]


def test_api_key_is_used_instead_of_logging_in(fdp, isolated_cli_runner):
    with patch("img2catalog.outputs.fdp.FDPApiKeyClient", return_value=fdp) as api_key_client:
        catalog = existing_catalog(fdp)
        run(isolated_cli_runner, xds_args(*API_KEY_ARGS, "--api-key", "secret", "-c", str(catalog)))
    api_key_client.assert_called_once_with(API_KEY_FDP_URL, "secret")
    assert len(fdp.datasets) == 5


def test_api_key_from_environment(fdp, isolated_cli_runner):
    with patch("img2catalog.outputs.fdp.FDPApiKeyClient", return_value=fdp) as api_key_client:
        catalog = existing_catalog(fdp)
        isolated_cli_runner.env = {"IMG2CATALOG_FDP_API_KEY": "from-env"}
        run(isolated_cli_runner, xds_args(*API_KEY_ARGS, "-c", str(catalog)))
    api_key_client.assert_called_once_with(API_KEY_FDP_URL, "from-env")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--api-key", "secret", "-u", "user"], "not both"),
        (["--api-key", "secret", "-p", "password"], "not both"),
        ([], "Give --api-key"),
        (["-u", "user"], "Give --api-key"),
    ],
)
def test_api_key_and_login_are_exclusive_and_one_is_required(fdp, isolated_cli_runner, extra, message):
    result = isolated_cli_runner.invoke(cli_click, xds_args(*API_KEY_ARGS, "-c", "http://x/catalog/1", *extra))
    assert result.exit_code == 2
    assert message in result.output
    assert not fdp.datasets


@pytest.mark.parametrize("identifier_from_fdp", [True, False])
def test_xds_rerun_updates_datasets_when_their_identifiers_are_written_back_to_the_input(
    fdp, isolated_cli_runner, tmp_path, identifier_from_fdp
):
    """Push, take the identifiers of the report, add them to the input as the column mapped to 'identifier', rerun."""
    catalog = existing_catalog(fdp)
    flags = ["--identifier-from-fdp"] if identifier_from_fdp else []
    first_config = EXAMPLES / "xds" / "example_config.toml"
    first_csv = EXAMPLES / "xds" / "input_example.csv"
    run(
        isolated_cli_runner,
        ["-c", str(first_config), "xds", "--input", str(first_csv), "map-xds", *FDP_ARGS, "-c", str(catalog), *flags],
    )
    created = list(fdp.of_type("dataset"))
    assert len(created) == 5
    # What the report gives as 'identifier': the identifier the dataset has in the FDP after the push
    identifiers = [_identifier(fdp, dataset) for dataset in created]

    config, csv = _xds_example_with_identifiers(tmp_path, identifiers)
    # A change in the export, to see that the existing datasets are updated and not only found
    csv.write_text(csv.read_text().replace("CT scan sessions of Hospital A in 2024", "Changed description"))
    run(isolated_cli_runner, ["-c", str(config), "xds", "--input", str(csv), "map-xds", *FDP_ARGS, "-c", str(catalog)])

    assert set(fdp.of_type("dataset")) == set(created), "the rerun updated the datasets instead of adding new ones"
    descriptions = {str(fdp.records[d].value(d, DCTERMS.description)) for d in created}
    assert "Changed description" in descriptions
    assert "CT scan sessions of Hospital A in 2024" not in descriptions
    assert [_identifier(fdp, dataset) for dataset in created] == identifiers
    assert_fdp_consistent(fdp)
