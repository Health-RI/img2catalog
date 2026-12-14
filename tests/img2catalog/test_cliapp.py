import os
import pathlib
import sys
import uuid
from unittest.mock import ANY, MagicMock, Mock, patch

import pandas as pd
import pytest
from rdflib import DCAT, DCTERMS, RDF, Graph, URIRef

from img2catalog.cli_app import _is_terminal, cli_click, load_img2catalog_configuration
from img2catalog.const import (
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


@patch("xnat.connect")
def test_cli_username_uses_password_envvar(connect, isolated_cli_runner, monkeypatch):
    """A username given on the command line is used with the password from `XNAT_PASS_ENV`, without a prompt."""
    mock_xnat_session = MagicMock()
    mock_xnat_session.url_for.return_value = "http://test.example.com"
    connect.return_value.__enter__.return_value = mock_xnat_session
    monkeypatch.setenv(XNAT_USER_ENV, "env_user")
    monkeypatch.setenv(XNAT_PASS_ENV, "env_password")

    result = isolated_cli_runner.invoke(
        cli_click, ["xnat", "-u", "cli_user", "-s", "http://test.example.com", "map-xnat-hriv2", "rdf"]
    )

    connect.assert_called_once_with(server="http://test.example.com", user="cli_user", password="env_password")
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
def test_fdp_cli(connect, mock_fdp_client, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """Test CLI push to FDP, using CLI configuration"""
    monkeypatch.setenv(FDP_PASS_ENV, "more_test")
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
def test_xds_cli(mock_fdp_client, mock_fdp_output, isolated_cli_runner, xds_csv_example, monkeypatch):
    """Test CLI push to FDP, using an XDS CSV export as input"""
    monkeypatch.setenv(FDP_PASS_ENV, "more_test")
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
            *("--fdp", "http://fdp.example.com", "-u", "test", "-c", "http://catalog.example.com"),
        ],
        env={FDP_PASS_ENV: "more_test"},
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


XNAT_ARGS = ["xnat", "-s", "http://example.com", "map-xnat-hriv2"]
FDP_ARGS = ["fdp", "--fdp", "http://fdp.example.com", "-u", "userFDP", "-c", "http://catalog.example.com"]


def _clear_env(monkeypatch, *names):
    for name in names:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def in_terminal(monkeypatch):
    """Run as in a terminal, where the user can be prompted (the CLI runner has no terminal)"""
    monkeypatch.setattr("img2catalog.cli_app._is_terminal", lambda: True)


@pytest.mark.parametrize(
    ("args", "env_var"),
    [
        (["xnat", "-s", "http://example.com", "-u", "user", "-p", "secret", "map-xnat-hriv2", "rdf"], XNAT_PASS_ENV),
        (["xnat", "-s", "http://example.com", "--password", "secret", "map-xnat-hriv2", "rdf"], XNAT_PASS_ENV),
        (
            ["xnat-project", "proj", "-s", "http://example.com", "--password=secret", "map-xnat-hriv2", "rdf"],
            XNAT_PASS_ENV,
        ),
        ([*XNAT_ARGS, *FDP_ARGS, "-p", "secret"], FDP_PASS_SHORT_ENV),
        ([*XNAT_ARGS, *FDP_ARGS, "-psecret"], FDP_PASS_SHORT_ENV),
        ([*XNAT_ARGS, *FDP_ARGS, "--password", "secret"], FDP_PASS_SHORT_ENV),
        ([*XNAT_ARGS, *FDP_ARGS, "--sparql-username", "u", "--sparql-password", "secret"], SPARQL_PASS_SHORT_ENV),
        ([*XNAT_ARGS, *FDP_ARGS, "--sparql-password=secret"], SPARQL_PASS_SHORT_ENV),
    ],
)
@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_removed_password_argument_is_rejected(connect, mock_fdp_output, args, env_var, isolated_cli_runner):
    """A password argument stops the run with a clear message before anything is extracted or pushed."""
    result = isolated_cli_runner.invoke(cli_click, args)

    assert result.exit_code == 2
    assert "no longer supported" in result.output
    assert env_var in result.output
    connect.assert_not_called()
    mock_fdp_output.assert_not_called()


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_password_value_after_double_dash_is_not_rejected(connect, mock_fdp_output, isolated_cli_runner):
    """Arguments after `--` are not options, so they are not taken for a password argument."""
    result = isolated_cli_runner.invoke(cli_click, ["xnat-project", "-s", "http://example.com", "--", "-p"])

    assert "no longer supported" not in result.output


@pytest.mark.usefixtures("in_terminal")
@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_fdp_password_is_prompted_in_terminal(connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """Without the environment variable, the FDP password is prompted for and not shown."""
    _clear_env(monkeypatch, FDP_PASS_ENV, FDP_PASS_SHORT_ENV)

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS], input="typed_secret\n")

    assert result.exit_code == 0, result.output
    assert "FDP password" in result.output
    assert "typed_secret" not in result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "typed_secret")
    mock_push.assert_called_once()


@pytest.mark.usefixtures("in_terminal")
@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_fdp_password_envvar_is_not_prompted(connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """With the environment variable set, there is no prompt, also in a terminal."""
    monkeypatch.setenv(FDP_PASS_ENV, "env_secret")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 0, result.output
    assert "FDP password" not in result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "env_secret")


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_fdp_password_missing_without_terminal(connect, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """Without a terminal and the environment variable, the run stops with a clear message instead of waiting."""
    _clear_env(monkeypatch, FDP_PASS_ENV, FDP_PASS_SHORT_ENV)

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 1
    assert f"No FDP password: set {FDP_PASS_SHORT_ENV}" in result.output
    mock_fdp_output.assert_not_called()


@pytest.mark.usefixtures("in_terminal")
@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_sparql_password_is_prompted_in_terminal(connect, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """With a SPARQL username and no environment variable, the SPARQL password is prompted for."""
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    _clear_env(monkeypatch, SPARQL_PASS_ENV, SPARQL_PASS_SHORT_ENV)
    sparql_args = ["-s", "https://sparql.example.com", "--sparql-username", "userSPARQL"]

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS, *sparql_args], input="typed_sparql\n")

    assert result.exit_code == 0, result.output
    assert "SPARQL password" in result.output
    assert "typed_sparql" not in result.output
    assert mock_fdp_output.call_args.kwargs["sparql_password"] == "typed_sparql"


@pytest.mark.usefixtures("in_terminal")
@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_sparql_password_not_prompted_without_username(connect, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """Without a SPARQL username, the SPARQL endpoint is used without credentials and there is no prompt."""
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    _clear_env(monkeypatch, SPARQL_USER_ENV, SPARQL_USER_SHORT_ENV)
    _clear_env(monkeypatch, SPARQL_PASS_ENV, SPARQL_PASS_SHORT_ENV)

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS, "-s", "https://sparql.example.com"])

    assert result.exit_code == 0, result.output
    assert "SPARQL password" not in result.output
    assert mock_fdp_output.call_args.kwargs["sparql_password"] is None


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_sparql_password_missing_without_terminal(connect, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """Without a terminal, a SPARQL username without password stops the run instead of running unauthenticated."""
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    _clear_env(monkeypatch, SPARQL_PASS_ENV, SPARQL_PASS_SHORT_ENV)
    sparql_args = ["-s", "https://sparql.example.com", "--sparql-username", "userSPARQL"]

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS, *sparql_args])

    assert result.exit_code == 1
    assert f"No SPARQL password for user 'userSPARQL': set {SPARQL_PASS_SHORT_ENV}" in result.output
    mock_fdp_output.assert_not_called()


@patch("xnat.connect", side_effect=EOFError)
def test_xnat_password_missing_without_terminal(connect, isolated_cli_runner, monkeypatch):
    """xnatpy cannot prompt without a terminal; the run stops with a clear message instead of a traceback."""
    monkeypatch.delenv(XNAT_PASS_ENV, raising=False)

    result = isolated_cli_runner.invoke(
        cli_click, ["xnat", "-s", "http://example.com", "-u", "user", "map-xnat-hriv2", "rdf"]
    )

    assert result.exit_code == 1
    assert f"No XNAT password for user 'user': set {XNAT_PASS_ENV} or add a .netrc login" in result.output


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_fdp_short_env_names(connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """The FDP URL, username and password can be set without the IMG2CATALOG_ prefix."""
    _clear_env(monkeypatch, FDP_SERVER_ENV, FDP_USER_ENV, FDP_PASS_ENV)
    monkeypatch.setenv(FDP_SERVER_SHORT_ENV, "http://fdp.example.com")
    monkeypatch.setenv(FDP_USER_SHORT_ENV, "shortUser")
    monkeypatch.setenv(FDP_PASS_SHORT_ENV, "shortPass")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, "fdp", "-c", "http://catalog.example.com"])

    assert result.exit_code == 0, result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "shortUser", "shortPass")


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_sparql_short_env_names(connect, mock_fdp_output, isolated_cli_runner, monkeypatch):
    """The SPARQL endpoint, username and password can be set without the IMG2CATALOG_ prefix."""
    _clear_env(monkeypatch, SPARQL_ENV, SPARQL_USER_ENV, SPARQL_PASS_ENV)
    monkeypatch.setenv(FDP_PASS_SHORT_ENV, "shortPass")
    monkeypatch.setenv(SPARQL_SHORT_ENV, "https://sparql.example.com")
    monkeypatch.setenv(SPARQL_USER_SHORT_ENV, "shortSPARQLUser")
    monkeypatch.setenv(SPARQL_PASS_SHORT_ENV, "shortSPARQLPass")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 0, result.output
    kwargs = mock_fdp_output.call_args.kwargs
    assert kwargs["sparql"] == URIRef("https://sparql.example.com")
    assert kwargs["sparql_username"] == "shortSPARQLUser"
    assert kwargs["sparql_password"] == "shortSPARQLPass"


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_prefixed_env_names_take_precedence(connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """When both are set, the variables with the IMG2CATALOG_ prefix are used."""
    monkeypatch.setenv(FDP_SERVER_ENV, "http://prefixed.example.com")
    monkeypatch.setenv(FDP_SERVER_SHORT_ENV, "http://short.example.com")
    monkeypatch.setenv(FDP_USER_ENV, "prefixedUser")
    monkeypatch.setenv(FDP_USER_SHORT_ENV, "shortUser")
    monkeypatch.setenv(FDP_PASS_ENV, "prefixedPass")
    monkeypatch.setenv(FDP_PASS_SHORT_ENV, "shortPass")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, "fdp", "-c", "http://catalog.example.com"])

    assert result.exit_code == 0, result.output
    mock_fdp_client.assert_called_once_with("http://prefixed.example.com", "prefixedUser", "prefixedPass")


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_dotenv_in_current_directory_is_loaded(connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch):
    """The .env file in the current directory sets the variables, with comments, quotes and empty values allowed."""
    # Set to empty (unset for img2catalog), so monkeypatch removes what the .env file sets after the test
    for name in (
        FDP_SERVER_ENV,
        FDP_USER_ENV,
        FDP_PASS_ENV,
        FDP_SERVER_SHORT_ENV,
        FDP_USER_SHORT_ENV,
        FDP_PASS_SHORT_ENV,
    ):
        monkeypatch.setenv(name, "")
    pathlib.Path(".env").write_text(
        "# FDP\nFDP=http://fdp.example.com\nexport FDP_USER='dotenvUser'\nFDP_PASS=\"dotenv=Pass\"\nSPARQL_PASS=\n",
        encoding="utf-8",
    )

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, "fdp", "-c", "http://catalog.example.com"])

    assert result.exit_code == 0, result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "dotenvUser", "dotenv=Pass")


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_environment_takes_precedence_over_dotenv(
    connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch
):
    """A variable already set in the environment is not replaced by the .env file."""
    monkeypatch.setenv(FDP_PASS_SHORT_ENV, "environmentPass")
    monkeypatch.setenv(FDP_PASS_ENV, "")
    monkeypatch.setenv(FDP_USER_SHORT_ENV, "")
    pathlib.Path(".env").write_text("FDP_USER=dotenvUser\nFDP_PASS=dotenvPass\n", encoding="utf-8")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 0, result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "environmentPass")


@patch("xnat.connect")
def test_xnat_password_missing_is_reported_before_connecting(connect, isolated_cli_runner, monkeypatch, tmp_path):
    """Without a terminal, password and .netrc login, xnatpy is not called, as its prompt could wait forever."""
    monkeypatch.delenv(XNAT_PASS_ENV, raising=False)
    monkeypatch.setenv("NETRC", str(tmp_path / "missing_netrc"))

    result = isolated_cli_runner.invoke(
        cli_click, ["xnat", "-s", "http://example.com", "-u", "user", "map-xnat-hriv2", "rdf"]
    )

    assert result.exit_code == 1
    assert f"No XNAT password for user 'user': set {XNAT_PASS_ENV} or add a .netrc login" in result.output
    connect.assert_not_called()


@patch("xnat.connect")
def test_xnat_netrc_login_is_used_without_terminal(connect, isolated_cli_runner, monkeypatch, tmp_path):
    """With a .netrc login of the user, xnatpy is called, as it uses that login instead of prompting."""
    monkeypatch.delenv(XNAT_PASS_ENV, raising=False)
    netrc_file = tmp_path / "netrc"
    netrc_file.write_text("machine example.com login user password netrcPass\n", encoding="utf-8")
    netrc_file.chmod(0o600)
    monkeypatch.setenv("NETRC", str(netrc_file))

    isolated_cli_runner.invoke(cli_click, ["xnat", "-s", "http://example.com", "-u", "user", "map-xnat-hriv2", "rdf"])

    connect.assert_called_once_with(server="http://example.com", user="user", password=None)


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_fdp_password_missing_is_reported_before_the_input_runs(
    connect, mock_fdp_output, isolated_cli_runner, monkeypatch
):
    """Without a terminal, a missing FDP password stops the run before the input connects to XNAT."""
    _clear_env(monkeypatch, FDP_PASS_ENV, FDP_PASS_SHORT_ENV)

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 1
    assert f"No FDP password: set {FDP_PASS_SHORT_ENV}" in result.output
    connect.assert_not_called()


@patch("img2catalog.cli_app.FDPOutput")
@patch("xnat.connect")
def test_sparql_password_missing_is_reported_before_the_input_runs(
    connect, mock_fdp_output, isolated_cli_runner, monkeypatch
):
    """Without a terminal, a missing SPARQL password stops the run before the input connects to XNAT."""
    monkeypatch.setenv(FDP_PASS_ENV, "passwordFDP")
    _clear_env(monkeypatch, SPARQL_PASS_ENV, SPARQL_PASS_SHORT_ENV)
    sparql_args = ["-s", "https://sparql.example.com", "--sparql-username", "userSPARQL"]

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS, *sparql_args])

    assert result.exit_code == 1
    assert "No SPARQL password for user 'userSPARQL'" in result.output
    connect.assert_not_called()


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_environment_takes_precedence_over_prefixed_alias_in_dotenv(
    connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch
):
    """A short name set in the environment is not overridden by its prefixed alias in the .env file."""
    monkeypatch.setenv(FDP_PASS_SHORT_ENV, "environmentPass")
    monkeypatch.setenv(FDP_PASS_ENV, "")
    pathlib.Path(".env").write_text(f"{FDP_PASS_ENV}=dotenvPass\n", encoding="utf-8")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 0, result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "environmentPass")


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_unreadable_dotenv_is_skipped_with_a_warning(
    connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch
):
    """A .env file that is not UTF-8 is skipped with a warning instead of stopping with a traceback."""
    monkeypatch.setenv(FDP_PASS_ENV, "environmentPass")
    pathlib.Path(".env").write_bytes(b"FDP_USER=\xff\xfe\n")

    result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])

    assert result.exit_code == 0, result.output
    assert "Warning: skipping" in result.output
    mock_fdp_client.assert_called_once_with("http://fdp.example.com", "userFDP", "environmentPass")


@patch("fairclient.fdpclient.FDPClient.__init__", return_value=None)
@patch("img2catalog.cli_app.FDPOutput.push_to_fdp")
@patch("xnat.connect")
def test_dotenv_values_do_not_leak_into_later_runs(
    connect, mock_push, mock_fdp_client, isolated_cli_runner, monkeypatch, tmp_path
):
    """The values of a .env file are removed after the run, so a run from another directory uses its own .env file."""
    _clear_env(monkeypatch, FDP_PASS_ENV, FDP_PASS_SHORT_ENV)
    first, second = tmp_path / "first", tmp_path / "second"
    for directory, password in ((first, "firstPass"), (second, "secondPass")):
        directory.mkdir()
        (directory / ".env").write_text(f"{FDP_PASS_SHORT_ENV}={password}\n", encoding="utf-8")

    for directory in (first, second):
        monkeypatch.chdir(directory)
        result = isolated_cli_runner.invoke(cli_click, [*XNAT_ARGS, *FDP_ARGS])
        assert result.exit_code == 0, result.output

    assert [c.args[2] for c in mock_fdp_client.call_args_list] == ["firstPass", "secondPass"]
    assert FDP_PASS_SHORT_ENV not in os.environ


def test_is_terminal_with_redirected_stdin_uses_the_controlling_terminal(monkeypatch):
    """With stdin redirected, a controlling terminal still allows the hidden prompt."""
    monkeypatch.setattr("sys.stdin", sys.__stdin__)
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("os.open", Mock(return_value=99), raising=False)
    monkeypatch.setattr("os.close", Mock())

    assert _is_terminal() is True


def test_is_terminal_without_controlling_terminal(monkeypatch):
    """Without a controlling terminal (e.g. a detached Docker run), there is no prompt."""
    monkeypatch.setattr("sys.stdin", sys.__stdin__)
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("os.open", Mock(side_effect=OSError), raising=False)

    assert _is_terminal() is False
