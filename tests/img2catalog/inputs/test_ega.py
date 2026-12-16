import logging

import pytest
import requests

from img2catalog.inputs.ega import (
    _create_session,
    _dac_email_matches,
    _fetch_paginated,
    fetch_ega_datasets,
    ids_from_dac_emails,
    ids_from_dacs,
    ids_from_dataset_ids,
)

API_URL = "https://metadata.ega-archive.org"


def test_fetch_ega_datasets_returns_all_on_success(requests_mock, default_ega_dataset):
    # Arrange
    dacs = default_ega_dataset.pop("dacs")
    files = default_ega_dataset.pop("files")
    studies = default_ega_dataset.pop("studies")
    other_dataset = {**default_ega_dataset, "accession_id": "EGAD00001005084"}
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005084", json=other_dataset)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/dacs", json=dacs)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005084/dacs", json=[])
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/files", json=files)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005084/files", json=[])
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/studies", json=studies)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005084/studies", json=[])

    # Act
    result = fetch_ega_datasets(["EGAD00001005083", "EGAD00001005084"], API_URL)

    # Assert
    assert result == [
        {**default_ega_dataset, "dacs": dacs, "files": files, "studies": studies},
        {**other_dataset, "dacs": [], "files": [], "studies": []},
    ]


def test_fetch_ega_datasets_skips_failed_dataset(requests_mock, default_ega_dataset):
    # Arrange
    dacs = default_ega_dataset.pop("dacs")
    files = default_ega_dataset.pop("files")
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/dacs", json=dacs)
    studies = default_ega_dataset.pop("studies")
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/files", json=files)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/studies", json=studies)
    requests_mock.get(f"{API_URL}/datasets/EGAD00000000000", status_code=404)

    # Act
    result = fetch_ega_datasets(["EGAD00001005083", "EGAD00000000000"], API_URL)

    # Assert
    assert result == [{**default_ega_dataset, "dacs": dacs, "files": files, "studies": studies}]


@pytest.mark.parametrize(
    ("failing_resource", "label"),
    [("dacs", "DACs"), ("files", "files"), ("studies", "studies")],
)
def test_fetch_ega_datasets_skips_dataset_when_a_sub_resource_fails(
    requests_mock, default_ega_dataset, caplog, failing_resource, label
):
    """A dataset without its DACs, files or studies would be a degraded record, so it is left out entirely."""
    # Arrange
    sub_resources = {key: default_ega_dataset.pop(key) for key in ("dacs", "files", "studies")}
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)
    for key, value in sub_resources.items():
        if key == failing_resource:
            requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/{key}", status_code=500)
        else:
            requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/{key}", json=value)

    # Act
    with caplog.at_level(logging.ERROR):
        result = fetch_ega_datasets(["EGAD00001005083"], API_URL)

    # Assert
    assert result == []
    assert f"Error fetching {label} for EGA dataset EGAD00001005083, so it is left out" in caplog.text


def test_fetch_ega_datasets_keeps_complete_datasets_next_to_a_failed_one(requests_mock, default_ega_dataset):
    # Arrange
    sub_resources = {key: default_ega_dataset.pop(key) for key in ("dacs", "files", "studies")}
    other_dataset = {**default_ega_dataset, "accession_id": "EGAD00001005084"}
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005084", json=other_dataset)
    for key, value in sub_resources.items():
        requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/{key}", json=value)
        requests_mock.get(f"{API_URL}/datasets/EGAD00001005084/{key}", status_code=500)

    # Act
    result = fetch_ega_datasets(["EGAD00001005083", "EGAD00001005084"], API_URL)

    # Assert
    assert result == [{**default_ega_dataset, **sub_resources}]


@pytest.mark.parametrize("missing_resource", ["dacs", "files", "studies"])
def test_fetch_ega_datasets_treats_not_found_sub_resource_as_none(
    requests_mock, default_ega_dataset, caplog, missing_resource
):
    """EGA answers Not Found when a dataset has no DACs, files or studies, which is not an error, but is logged."""
    # Arrange
    sub_resources = {key: default_ega_dataset.pop(key) for key in ("dacs", "files", "studies")}
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)
    for key, value in sub_resources.items():
        if key == missing_resource:
            requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/{key}", status_code=404)
        else:
            requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/{key}", json=value)

    # Act
    with caplog.at_level(logging.WARNING):
        result = fetch_ega_datasets(["EGAD00001005083"], API_URL)

    # Assert
    assert result == [{**default_ega_dataset, **sub_resources, missing_resource: []}]
    assert f"EGA dataset EGAD00001005083 has no {missing_resource}" in caplog.text
    assert f"{API_URL}/datasets/EGAD00001005083/{missing_resource}" in caplog.text


def test_fetch_paginated_follows_offset_until_a_short_page(requests_mock):
    # Arrange: pages of 2, the last one shorter
    url = f"{API_URL}/dacs"
    pages = {0: [{"accession_id": "A"}, {"accession_id": "B"}], 2: [{"accession_id": "C"}, {"accession_id": "D"}]}
    requests_mock.get(
        url, json=lambda request, _context: pages.get(int(request.qs["offset"][0]), [{"accession_id": "E"}])
    )

    # Act
    with _create_session() as session:
        result = _fetch_paginated(session, url, page_size=2)

    # Assert
    assert [item["accession_id"] for item in result] == ["A", "B", "C", "D", "E"]
    assert [(r.qs["limit"], r.qs["offset"]) for r in requests_mock.request_history] == [
        (["2"], ["0"]),
        (["2"], ["2"]),
        (["2"], ["4"]),
    ]


def test_fetch_paginated_stops_on_an_empty_page_after_full_pages(requests_mock):
    # Arrange
    url = f"{API_URL}/dacs"
    requests_mock.get(url, [{"json": [{"accession_id": "A"}]}, {"json": []}])

    # Act
    with _create_session() as session:
        result = _fetch_paginated(session, url, page_size=1)

    # Assert
    assert result == [{"accession_id": "A"}]
    assert requests_mock.call_count == 2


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
    assert _dac_email_matches(email, domain) is expected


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


def test_ids_from_dacs_fails_on_a_server_error(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", status_code=400)

    # Act & Assert
    with pytest.raises(requests.HTTPError):
        ids_from_dacs(["EGAC1"], API_URL)


def test_ids_from_dacs_accepts_an_api_url_with_trailing_slash(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", json=[{"accession_id": "EGAD1"}])

    # Act & Assert
    assert ids_from_dacs(["EGAC1"], API_URL + "/") == ["EGAD1"]
