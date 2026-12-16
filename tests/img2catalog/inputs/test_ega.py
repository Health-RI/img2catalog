import logging
from unittest.mock import Mock

import pytest
import requests

from img2catalog.inputs.ega import (
    _fetch_paginated,
    create_ega_session,
    fetch_all_ega_dacs,
    fetch_ega_dac_datasets,
    fetch_ega_dacs,
    fetch_ega_dataset,
    fetch_ega_datasets,
    fetch_ega_files,
    fetch_ega_studies,
)

API_URL = "https://metadata.ega-archive.org"


def test_fetch_ega_dataset_returns_json(requests_mock, default_ega_dataset):
    # Arrange
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083", json=default_ega_dataset)

    # Act
    result = fetch_ega_dataset("EGAD00001005083", API_URL)

    # Assert
    assert result == default_ega_dataset


def test_fetch_ega_dataset_raises_on_404(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/datasets/EGAD00000000000", status_code=404)

    # Act & Assert
    with pytest.raises(requests.HTTPError):
        fetch_ega_dataset("EGAD00000000000", API_URL)


def test_fetch_ega_dacs_returns_json(requests_mock, default_ega_dataset):
    # Arrange
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/dacs", json=default_ega_dataset["dacs"])

    # Act
    result = fetch_ega_dacs("EGAD00001005083", API_URL)

    # Assert
    assert result == default_ega_dataset["dacs"]


def test_fetch_ega_files_returns_json(requests_mock, default_ega_dataset):
    # Arrange
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/files", json=default_ega_dataset["files"])

    # Act
    result = fetch_ega_files("EGAD00001005083", API_URL)

    # Assert
    assert result == default_ega_dataset["files"]


def test_fetch_ega_studies_returns_json(requests_mock, default_ega_dataset):
    # Arrange
    requests_mock.get(f"{API_URL}/datasets/EGAD00001005083/studies", json=default_ega_dataset["studies"])

    # Act
    result = fetch_ega_studies("EGAD00001005083", API_URL)

    # Assert
    assert result == default_ega_dataset["studies"]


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
    with create_ega_session() as session:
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
    with create_ega_session() as session:
        result = _fetch_paginated(session, url, page_size=1)

    # Assert
    assert result == [{"accession_id": "A"}]
    assert requests_mock.call_count == 2


def test_fetch_all_ega_dacs_returns_every_dac(requests_mock, default_ega_dataset):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs", json=default_ega_dataset["dacs"])

    # Act
    result = fetch_all_ega_dacs(API_URL)

    # Assert
    assert result == default_ega_dataset["dacs"]


def test_fetch_ega_dac_datasets_returns_the_dac_datasets(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC00001001143/datasets", json=[{"accession_id": "EGAD00001005083"}])

    # Act
    result = fetch_ega_dac_datasets("EGAC00001001143", API_URL + "/")

    # Assert
    assert result == [{"accession_id": "EGAD00001005083"}]


def test_fetch_ega_dac_datasets_raises_on_server_error(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC00001001143/datasets", status_code=400)

    # Act & Assert
    with pytest.raises(requests.HTTPError):
        fetch_ega_dac_datasets("EGAC00001001143", API_URL)


def test_fetch_ega_dac_datasets_leaves_a_given_session_open(requests_mock):
    # Arrange
    requests_mock.get(f"{API_URL}/dacs/EGAC1/datasets", json=[])
    session = create_ega_session()
    session.close = Mock()

    # Act
    fetch_ega_dac_datasets("EGAC1", API_URL, session=session)

    # Assert
    session.close.assert_not_called()
