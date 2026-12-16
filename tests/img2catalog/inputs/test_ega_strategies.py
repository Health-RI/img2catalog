import logging

import pytest

from img2catalog.inputs.ega_strategies import (
    dac_email_matches,
    ids_from_dac_emails,
    ids_from_dacs,
    ids_from_dataset_ids,
)

API_URL = "https://metadata.ega-archive.org"


def _dac(accession_id, *emails):
    return {"accession_id": accession_id, "contacts": [{"email": email, "is_main": False} for email in emails]}


@pytest.mark.parametrize(
    ("email", "domain", "expected"),
    [
        ("x@umcg.nl", ".nl", True),
        ("x@umcg.nl", "nl", True),
        ("x@radboudumc.nl", "radboudumc.nl", True),
        ("x@lab.radboudumc.nl", "radboudumc.nl", True),
        ("x@notradboudumc.nl", "radboudumc.nl", False),
        ("X@RadboudUMC.NL", "radboudumc.NL", True),
        ("a.nlx@example.com", ".nl", False),
        ("x@example.com", ".nl", False),
        (None, ".nl", False),
        ("", ".nl", False),
        ("not-an-email", ".nl", False),
        ("x@umcg.nl", ".", False),
    ],
)
def test_dac_email_matches(email, domain, expected):
    assert dac_email_matches(email, domain) is expected


def test_ids_from_dataset_ids_removes_duplicates_and_keeps_order():
    assert ids_from_dataset_ids(["EGAD2", "EGAD1", "EGAD2"]) == ["EGAD2", "EGAD1"]


def test_ids_from_dacs_combines_datasets_of_all_dacs_without_duplicates(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", json=[{"accession_id": "EGAD2"}, {"accession_id": "EGAD1"}])
    requests_mock.get(f"{API_URL}/dacs/EGAC2/datasets", json=[{"accession_id": "EGAD2"}, {"accession_id": "EGAD3"}])

    # Act
    result = ids_from_dacs(["EGAC1", "EGAC2"], API_URL)

    # Assert
    assert result == ["EGAD1", "EGAD2", "EGAD3"]


def test_ids_from_dacs_warns_about_dac_without_datasets(requests_mock, caplog):
    # Arrange: EGA answers an unknown DAC with an empty list
    requests_mock.get(f"{API_URL}/dacs/EGAC0/datasets", json=[])

    # Act
    with caplog.at_level(logging.WARNING):
        result = ids_from_dacs(["EGAC0"], API_URL)

    # Assert
    assert result == []
    assert "EGA DAC EGAC0 has no datasets, or does not exist" in caplog.text


def test_ids_from_dac_emails_uses_datasets_of_dacs_with_any_matching_contact(requests_mock):
    # Arrange
    dacs = [
        _dac("EGAC1", "x@example.com", "y@radboudumc.nl"),  # a contact other than the first matches
        _dac("EGAC2", "x@notradboudumc.nl"),
        {"accession_id": "EGAC3", "contacts": None},
        _dac("EGAC4", "z@lab.radboudumc.nl"),
    ]
    requests_mock.get(f"{API_URL}/dacs", json=dacs)
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", json=[{"accession_id": "EGAD1"}])
    requests_mock.get(f"{API_URL}/dacs/EGAC4/datasets", json=[{"accession_id": "EGAD4"}])

    # Act
    result = ids_from_dac_emails(["radboudumc.nl"], API_URL)

    # Assert
    assert result == ["EGAD1", "EGAD4"]
    requested = {request.path for request in requests_mock.request_history}
    assert "/dacs/egac2/datasets" not in requested
    assert "/dacs/egac3/datasets" not in requested


def test_ids_from_dac_emails_matches_any_of_several_domains(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs", json=[_dac("EGAC1", "x@umcg.nl"), _dac("EGAC2", "x@uzleuven.be")])
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", json=[{"accession_id": "EGAD1"}])
    requests_mock.get(f"{API_URL}/dacs/EGAC2/datasets", json=[{"accession_id": "EGAD2"}])

    # Act
    result = ids_from_dac_emails([".nl", "be"], API_URL)

    # Assert
    assert result == ["EGAD1", "EGAD2"]
