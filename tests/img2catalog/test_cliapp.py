import pathlib
import uuid
from unittest.mock import ANY, MagicMock, Mock, patch

import pandas as pd
import pytest
from rdflib import DCAT, DCTERMS, RDF, Graph, URIRef

from img2catalog.cli_app import cli_click, load_img2catalog_configuration
from img2catalog.const import (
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
from img2catalog.inputs.xnat import XNATInput
from img2catalog.outputs.fdp import FDPOutput
from img2catalog.outputs.rdf import RDFOutput

from ..conftest import TEST_CONFIG


@patch("xnat.connect")
def test_cli_connect(connect, isolated_cli_runner):
    """Test CLI connect

    Test if calling `img2catalog dcat` works.
    """

    # Mock context manager of xnatpy
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    # Run isolated (to keep log files safe)
    result = isolated_cli_runner.invoke(
        cli_click, ["--verbose", "xnat", "--server", "http://example.com", "map-xnat-hriv2", "rdf"]
    )

    connect.assert_called_once_with(server="http://example.com", user=None, password=None)
    assert result.exit_code == 0


@patch("xnat.connect")
def test_anonymous_envhost(connect, isolated_cli_runner, monkeypatch):
    """Test XNATPY_HOST_ENV

    Test that `img2catalog dcat` uses the XNAT server configuration set through
    `XNATPY_HOST_ENV` and not `XNAT_HOST_ENV`, when both are set.
    """
    # Mock context manager of xnatpy
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://test.example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    monkeypatch.setenv(XNATPY_HOST_ENV, "http://test.example.com")
    monkeypatch.setenv(XNAT_HOST_ENV, "http://fail_test.example.com")

    # Run isolated (to keep log files safe)
    result = isolated_cli_runner.invoke(cli_click, ["xnat", "map-xnat-hriv2", "rdf"])

    connect.assert_called_once_with(server="http://test.example.com", user=None, password=None)

    assert result.exit_code == 0


@patch("xnat.connect")
def test_second_env_var(connect, isolated_cli_runner, monkeypatch):
    """Test XNAT_HOST_ENV

    Test that `img2catalog dcat` uses the XNAT server configuration set through
    `XNAT_HOST_ENV`, when it is set and `XNATPY_HOST_ENV` is not.
    """
    # Mock context manager of xnatpy
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://pass_test.example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    monkeypatch.setenv(XNAT_HOST_ENV, "http://pass_test.example.com")
    # Run isolated (to keep log files safe)
    result = isolated_cli_runner.invoke(cli_click, ["xnat", "map-xnat-hriv2", "rdf"])

    connect.assert_called_once_with(server="http://pass_test.example.com", user=None, password=None)

    assert result.exit_code == 0


# @pytest.mark.xfail(reason="Clearing password not implemented yet")
@patch("xnat.connect")
def test_user_pass_prio_env(connect, isolated_cli_runner, monkeypatch):
    """Test credentials CLI priority

    Test that `img2catalog dcat` uses the credentials set through the CLI, and not through `XNAT_USER_ENV` and
    `XNAT_PASS_ENV`. When only one of the two is set through the CLI, both environment variables should still be
    ignored.
    """
    # Mock context manager of xnatpy and the XNAT to RDF function
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://test.example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    monkeypatch.setenv(XNAT_USER_ENV, "fail_user")
    monkeypatch.setenv(XNAT_PASS_ENV, "fail_password")
    # Run isolated (to keep log files safe)
    result = isolated_cli_runner.invoke(
        cli_click, ["xnat", "-u", "pass_user", "-s", "http://test.example.com", "map-xnat-hriv2", "rdf"]
    )

    # FIXME Not sure if this is desired behavior. Ideally, if the username is set as an argument,
    # it should prompt for the password or at least ignore the environment variable.
    connect.assert_called_once_with(server="http://test.example.com", user="pass_user", password=None)

    assert result.exit_code == 0


@patch("xnat.connect")
def test_user_pass_envvar(connect, isolated_cli_runner, monkeypatch):
    """Test credentials environment variables.

    Test that `img2catalog dcat` uses the credentials set through `XNAT_USER_ENV` and `XNAT_PASS_ENV`,
    when none are supplied through the CLI.
    """
    # Mock context manager of xnatpy and the XNAT to RDF function
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://test.example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    monkeypatch.setenv(XNAT_USER_ENV, "pass_user")
    monkeypatch.setenv(XNAT_PASS_ENV, "password")
    # Run isolated (to keep log files safe)
    result = isolated_cli_runner.invoke(
        cli_click,
        ["xnat", "-s", "http://test.example.com", "map-xnat-hriv2", "rdf"],
    )

    connect.assert_called_once_with(server="http://test.example.com", user="pass_user", password="password")

    assert result.exit_code == 0


@patch("xnat.connect")
@pytest.mark.parametrize(
    ("test_input", "expected"),
    [
        (["xnat", "-s", "http://test.example.com", "map-xnat-hriv2", "rdf"], {"format": "turtle"}),
        (
            [
                "xnat",
                "-s",
                "http://test.example.com",
                "map-xnat-hriv2",
                "rdf",
                "-o",
                "tester_1.ttl",
                "-f",
                "xml",
            ],
            {"destination": "tester_1.ttl", "format": "xml"},
        ),
        (
            [
                "xnat",
                "-s",
                "http://test.example.com",
                "map-xnat-hriv2",
                "rdf",
                "-o",
                "tester_2.ttl",
            ],
            {"destination": "tester_2.ttl", "format": "turtle"},
        ),
    ],
)
def test_serialize_cli_args(connect, test_input, expected, empty_graph, isolated_cli_runner):
    """Test CLI input for RDF serialization

    See the parametrize decorator for the CLI input and the expected output.
    """

    def mock_init(self, config, format="turtle"):
        self.config = config
        self.format = format

    # Mock context manager of xnatpy and the XNAT to RDF function
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://test.example.com"

    connect.return_value.__enter__.return_value = mock_xnat_session

    # Run isolated (to keep log files clean)
    with patch.object(RDFOutput, "__init__", autospec=True, return_value=None) as initializer:
        initializer.side_effect = mock_init
        result = isolated_cli_runner.invoke(
            cli_click,
            test_input,
        )
        initializer.assert_called_once()

    connect.assert_called_once_with(server="http://test.example.com", user=None, password=None)

    assert result.exit_code == 0


@patch("xnat.connect")
def test_nonexisting_config(connect, isolated_cli_runner):
    """Test nonexisting configuration

    The CLI should return exit code 2 and not proceed to connecting to XNAT if a nonexisting configuration
    file is supplied.
    """
    result = isolated_cli_runner.invoke(
        cli_click, ["--config", "non_existing_file.toml", "xnat", "-s", "http://example.com"]
    )

    assert not connect.called, "Function was called despite having to error out"

    # Click says that a UsageError should have exit code 2.
    assert result.exit_code == 2


def test_config_loader_error():
    """Test config loader error

    The function load_img2catalog_configuration() should return a FileNotFoundError if the config file does not exist.
    """
    config_path = Mock(spec=pathlib.Path)
    config_path.exists.return_value = False

    with pytest.raises(FileNotFoundError):
        load_img2catalog_configuration(config_path)


@pytest.mark.parametrize("config_param", [None, TEST_CONFIG])
@patch("img2catalog.configmanager.CONFIG_HOME_PATH", TEST_CONFIG)
@patch("builtins.open")
def test_config_dir(fileopen, toml_patch_target, config_param):
    """Test config dir

    If config_param is `None`, no files should be opened; an example config is loaded from a hardcoded string.
    If config_param is `TEST_CONFIG`, this file should be loaded.
    In both cases the right toml loader should be called.
    """
    with patch(toml_patch_target) as load:
        load_img2catalog_configuration(config_param)
        # Make sure the correct configuration is loaded
        fileopen.assert_called_once_with(TEST_CONFIG, "rb")
        # Make sure the file de-serializer is called, not the string de-serializer
        load.assert_called_once()


@patch("img2catalog.outputs.fdp.FDPOutput.__init__")
@patch("fairclient.fdpclient.FDPClient.__init__")
@patch("xnat.connect")
def test_fdp_cli(connect, mock_fdp_client, mock_fdp_output, isolated_cli_runner):
    """Test CLI push to FDP, using CLI configuration"""
    connect.__enter__.return_value = True

    mock_fdp_client.return_value = None

    isolated_cli_runner.invoke(
        cli_click,
        [
            "--verbose",
            "xnat",
            "-s",
            "http://example.com",
            "map-xnat-hriv2",
            "fdp",
            "--fdp",
            "http://fdp.example.com",
            "-u",
            "test",
            "-p",
            "more_test",
            "-c",
            "http://catalog.example.com",
        ],
    )

    connect.assert_called_once_with(server="http://example.com", user=ANY, password=ANY)
    mock_fdp_output.assert_called_once()


@patch("fairclient.fdpclient.FDPClient.__init__")
@patch("fairclient.sparqlclient.FDPSPARQLClient.__init__")
@patch("xnat.connect")
def test_fdp_cli_env(connect, mock_sparql_client, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """Test CLI push to FDP, using environment variables configuration"""
    connect.__enter__.return_value = True

    mock_fdp_client.return_value = None
    mock_sparql_client.return_value = None

    monkeypatch.setenv(XNAT_HOST_ENV, "http://example.com")
    monkeypatch.setenv(FDP_USER_ENV, "userFDP")
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    monkeypatch.setenv(FDP_SERVER_ENV, "http://fdp.example.com")
    monkeypatch.setenv(SPARQL_ENV, "http://sparql.example.com")

    isolated_cli_runner.invoke(
        cli_click,
        [
            "--verbose",
            "xnat",
            "map-xnat-hriv2",
            "fdp",
            "-c",
            "http://catalog.example.com",
        ],
    )

    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "passwordFDP")
    mock_sparql_client.assert_called_once_with(URIRef("http://sparql.example.com"))
    connect.assert_called_once_with(server="http://example.com", user=ANY, password=ANY)


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("xnat.connect")
def test_fdp_cli_sparql_credentials_env(connect, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """The SPARQL endpoint credentials are read from the environment and passed to the FDP output"""
    monkeypatch.setenv(XNAT_HOST_ENV, "http://example.com")
    monkeypatch.setenv(FDP_USER_ENV, "userFDP")
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    monkeypatch.setenv(FDP_SERVER_ENV, "http://fdp.example.com")
    monkeypatch.setenv(SPARQL_ENV, "https://sparql.example.com")
    monkeypatch.setenv(SPARQL_USER_ENV, "userSPARQL")
    monkeypatch.setenv(SPARQL_PASS_ENV, "passwordSPARQL")

    with patch("img2catalog.cli_app.FDPOutput", wraps=FDPOutput) as mock_fdp_output:
        isolated_cli_runner.invoke(cli_click, ["xnat", "map-xnat-hriv2", "fdp", "-c", "http://catalog.example.com"])

    kwargs = mock_fdp_output.call_args.kwargs
    assert kwargs["sparql_username"] == "userSPARQL"
    assert kwargs["sparql_password"] == "passwordSPARQL"


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("xnat.connect")
def test_fdp_cli_sparql_credentials_refused_over_http(connect, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """SPARQL credentials for an HTTP endpoint stop the push with an error message, not a traceback"""
    monkeypatch.setenv(XNAT_HOST_ENV, "http://example.com")
    monkeypatch.setenv(FDP_USER_ENV, "userFDP")
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    monkeypatch.setenv(FDP_SERVER_ENV, "http://fdp.example.com")
    monkeypatch.setenv(SPARQL_ENV, "http://sparql.example.com")
    monkeypatch.setenv(SPARQL_USER_ENV, "userSPARQL")
    monkeypatch.setenv(SPARQL_PASS_ENV, "passwordSPARQL")

    with patch("img2catalog.cli_app.FDPOutput.push_to_fdp") as mock_push:
        result = isolated_cli_runner.invoke(
            cli_click, ["xnat", "map-xnat-hriv2", "fdp", "-c", "http://catalog.example.com"]
        )

    assert result.exit_code == 1
    assert "HTTPS" in result.output
    # A ClickException exits the CLI; any other exception means a traceback
    assert isinstance(result.exception, SystemExit)
    mock_push.assert_not_called()


@patch("img2catalog.outputs.fdp.FDPOutput.__init__")
@patch("fairclient.fdpclient.FDPClient.__init__")
def test_xds_cli(mock_fdp_client, mock_fdp_output, isolated_cli_runner, xds_csv_example):
    """Test CLI push to FDP, using an XDS CSV export as input"""
    mock_fdp_client.return_value = None
    mock_fdp_output.return_value = None

    config_path = str(pathlib.Path(__file__).parent / "examples" / "xds" / "example-config.toml")

    isolated_cli_runner.invoke(
        cli_click,
        [
            "--config",
            config_path,
            "xds",
            "--input",
            xds_csv_example,
            "map-xds",
            "fdp",
            "--fdp",
            "http://fdp.example.com",
            "-u",
            "test",
            "-p",
            "more_test",
            "-c",
            "http://catalog.example.com",
        ],
    )

    mock_fdp_output.assert_called_once()


def _write_xds_csv(path, institutes):
    """Write an XDS CSV export with a CT row, for the period of 2024, per institute."""
    rows = len(institutes)
    pd.DataFrame(
        {
            "instituteName": institutes,
            "numberOfUniqueIndividuals": [5041] * rows,
            "numberOfRecords": [11052] * rows,
            "minTypicalAge": [16] * rows,
            "maxTypicalAge": [89] * rows,
            "temporalCoverage": ["01-01-2024 to 31-12-2024"] * rows,
            "modality": ["CT"] * rows,
            "exportDate": ["2025-11-14"] * rows,
        }
    ).to_csv(path, index=False)
    return str(path)


def _run_xds_to_fdp(runner, csv_path):
    config_path = str(pathlib.Path(__file__).parent / "examples" / "xds" / "example-config.toml")
    return runner.invoke(
        cli_click,
        [
            *("--config", config_path, "xds", "--input", csv_path, "map-xds", "fdp"),
            *("--fdp", "http://fdp.example.com", "-u", "test", "-p", "more_test", "-c", "http://catalog.example.com"),
        ],
    )


@patch("img2catalog.cli_app.FDPOutput")
def test_xds_cli_gives_each_row_its_own_generated_identifier(mock_fdp_output, isolated_cli_runner, tmp_path):
    """Each row gets the configured prefix followed by a UUID of its own."""
    csv_path = _write_xds_csv(tmp_path / "distinct.csv", ["Hospital A", "Hospital B"])

    result = _run_xds_to_fdp(isolated_cli_runner, csv_path)

    assert result.exit_code == 0, result.output
    pushed = mock_fdp_output.return_value.push_to_fdp.call_args.args[0]["dataset"]
    identifiers = [dataset["model_object"].identifier.value for dataset in pushed]
    assert len(set(identifiers)) == 2
    for identifier in identifiers:
        prefix, _, suffix = identifier.rpartition("/")
        assert prefix == "https://www.example.com/img-123"
        assert str(uuid.UUID(suffix)) == suffix


@patch("xnat.connect")
@patch.object(XNATInput, "project_to_dataset")
def test_output_project(
    mock_project_to_dataset,
    connect,
    mock_dataset,
    empty_graph,
    isolated_cli_runner,
):
    """Test CLI for one project, stdout

    This CLI should only retrieve metadata of the project `test_project` and only return that dataset.
    The output is parsed from stdout.
    """
    connect.return_value.__enter__.return_value.projects.__getitem__.side_effect = lambda x: x

    _ = isolated_cli_runner.invoke(
        cli_click,
        ["--verbose", "xnat-project", "-s", "http://example.com", "test_project", "map-xnat-hriv2", "rdf"],
    )

    connect.assert_called_once_with(server="http://example.com", user=ANY, password=ANY)
    mock_project_to_dataset.assert_called_once_with("test_project")


def test_xds_cli_rdf_output(isolated_cli_runner, xds_csv_example):
    """Test CLI serialization to RDF, using an XDS CSV export as input"""
    config_path = str(pathlib.Path(__file__).parent / "examples" / "xds" / "example-config.toml")

    result = isolated_cli_runner.invoke(
        cli_click,
        ["--config", config_path, "xds", "--input", xds_csv_example, "map-xds", "rdf"],
    )

    assert result.exit_code == 0, result.output
    graph = Graph().parse(data=result.output, format="turtle")
    assert len(list(graph.subjects(RDF.type, DCAT.Dataset))) == 4
    assert len(list(graph.objects(None, DCAT.startDate))) == 4


def _xds_config_with_mapping(tmp_path, mapping_toml):
    """Copy the XDS test configuration, with the given text in its [xds] section."""
    source = pathlib.Path(__file__).parent / "examples" / "xds" / "example-config.toml"
    config_path = tmp_path / "config.toml"
    config_path.write_text(source.read_text().replace("[xds]", "[xds]\n" + mapping_toml, 1))
    return str(config_path)


def _write_mapped_xds_csv(path):
    pd.DataFrame(
        {
            "instituteName": ["Hospital A", "Hospital B"],
            "numberOfUniqueIndividuals": [5041, 6543],
            "numberOfRecords": [11052, 8436],
            "minTypicalAge": [16, 21],
            "maxTypicalAge": [89, 92],
            "temporalCoverage": ["01-01-2024 to 31-12-2024"] * 2,
            "modality": ["CT", "MR"],
            "Beschrijving": ["Scans of Hospital A", None],
            "Trefwoorden": ["ct;thorax", "mr"],
            "Dataset ID": ["ds-a", "ds-b"],
        }
    ).to_csv(path, index=False)
    return str(path)


def test_xds_cli_applies_column_mapping(isolated_cli_runner, tmp_path):
    mapping = '"Beschrijving" = "description"\n"Trefwoorden" = "keyword"\n"Dataset ID" = "identifier"\n'
    config_path = _xds_config_with_mapping(tmp_path, "[xds.column_mapping]\n" + mapping)
    csv_path = _write_mapped_xds_csv(tmp_path / "mapped.csv")

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", csv_path, "map-xds", "rdf"]
    )

    assert result.exit_code == 0, result.output
    graph = Graph().parse(data=result.output, format="turtle")
    identifiers = {str(o) for o in graph.objects(None, DCTERMS.identifier) if str(o).startswith("https://www.example")}
    assert identifiers == {"https://www.example.com/img-123/ds-a", "https://www.example.com/img-123/ds-b"}
    descriptions = {str(o) for o in graph.objects(None, DCTERMS.description)}
    assert descriptions == {"Scans of Hospital A", "This is imaging data description"}
    keywords = {str(o) for o in graph.objects(None, DCAT.keyword)}
    assert keywords == {"ct", "thorax", "mr"}


def test_xds_cli_refuses_unknown_property_in_column_mapping(isolated_cli_runner, tmp_path):
    config_path = _xds_config_with_mapping(tmp_path, '[xds.column_mapping]\n"Beschrijving" = "descriptoin"\n')
    csv_path = _write_mapped_xds_csv(tmp_path / "mapped.csv")

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", csv_path, "map-xds", "rdf"]
    )

    assert result.exit_code == 1
    assert "Invalid [xds.column_mapping]" in result.output
    assert "'descriptoin'" in result.output


def test_xds_cli_reports_row_with_invalid_mapped_value(isolated_cli_runner, tmp_path):
    config_path = _xds_config_with_mapping(tmp_path, '[xds.column_mapping]\n"Beschrijving" = "number_of_records"\n')
    csv_path = _write_mapped_xds_csv(tmp_path / "mapped.csv")

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", csv_path, "map-xds", "rdf"]
    )

    assert result.exit_code == 1
    assert "Line 2 of the XDS file" in result.output


def test_xds_cli_skips_mapped_column_that_is_not_in_the_file(isolated_cli_runner, tmp_path, xds_csv_example):
    config_path = _xds_config_with_mapping(tmp_path, '[xds.column_mapping]\n"Not in the file" = "description"\n')

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", xds_csv_example, "map-xds", "rdf"]
    )

    assert result.exit_code == 0, result.output


def test_xds_cli_refuses_rows_with_the_same_mapped_identifier(isolated_cli_runner, tmp_path):
    config_path = _xds_config_with_mapping(tmp_path, '[xds.column_mapping]\n"Dataset ID" = "identifier"\n')
    csv_path = tmp_path / "clash.csv"
    csv_path.write_text(
        "instituteName,numberOfUniqueIndividuals,numberOfRecords,minTypicalAge,maxTypicalAge,temporalCoverage,"
        "modality,Dataset ID\n"
        "Hospital A,5041,11052,16,89,01-01-2024 to 31-12-2024,CT,ds-1\n"
        "Hospital B,6543,8436,21,92,01-01-2024 to 31-12-2024,MR,ds-1\n"
    )

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", str(csv_path), "map-xds", "rdf"]
    )

    assert result.exit_code == 1
    assert "get the same dataset identifier" in result.output


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ('column_mapping = "description"', "[xds.column_mapping] in the configuration: it must be a table"),
        ("list_separator = 5", "list_separator in [xds]"),
        ('list_separator = ""', "list_separator in [xds]"),
    ],
)
def test_xds_cli_refuses_malformed_settings_without_traceback(isolated_cli_runner, tmp_path, settings, message):
    config_path = _xds_config_with_mapping(tmp_path, settings + "\n")
    csv_path = _write_mapped_xds_csv(tmp_path / "mapped.csv")

    result = isolated_cli_runner.invoke(
        cli_click, ["--config", config_path, "xds", "--input", csv_path, "map-xds", "rdf"]
    )

    assert result.exit_code == 1
    assert message in result.output
    assert isinstance(result.exception, SystemExit)
