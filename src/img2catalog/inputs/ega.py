import logging
from contextlib import nullcontext
from http import HTTPStatus
from typing import ContextManager, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3 import Retry

logger = logging.getLogger(__name__)

DEFAULT_RETRIES = 3
DEFAULT_BACKOFF = 1
DEFAULT_STATUS_FORCELIST = (429, 500, 502, 503, 504)
DEFAULT_TIMEOUT = 30
# EGA gets slower the further a page starts (about 45 s at offset 5000), so the fewest pages is fastest:
# all 5000 DACs (in 2026) come in one page of about 45 s, while pages of 1000 take minutes in total.
DEFAULT_PAGE_SIZE = 10000
LIST_TIMEOUT = 120


def create_ega_session(
    retries: int = DEFAULT_RETRIES,
    backoff: float = DEFAULT_BACKOFF,
    status_forcelist: Tuple[int, ...] = DEFAULT_STATUS_FORCELIST,
) -> requests.Session:
    """Create a session that retries GET requests on rate limiting and server errors."""
    session = requests.Session()
    session.headers.update({"Accept": "application/json"})

    retry = Retry(
        total=retries,
        backoff_factor=backoff,
        status_forcelist=status_forcelist,
        allowed_methods=("GET",),
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _session_scope(session: Optional[requests.Session]) -> ContextManager[requests.Session]:
    """Use the given session, left open for its owner, or a new one that is closed afterwards."""
    return nullcontext(session) if session is not None else create_ega_session()


def _fetch_paginated(session: requests.Session, url: str, page_size: int = DEFAULT_PAGE_SIZE) -> List[Dict]:
    """Fetch every item of a paginated EGA list. EGA pages with `limit` and an item `offset`, without a total count."""
    items: List[Dict] = []
    while True:
        response = session.get(url, params={"limit": page_size, "offset": len(items)}, timeout=LIST_TIMEOUT)
        response.raise_for_status()
        page = response.json()
        items.extend(page)
        if len(page) < page_size:
            return items


def fetch_all_ega_dacs(api_url: str, session: Optional[requests.Session] = None) -> List[Dict]:
    """Fetch every Data Access Committee (DAC) in EGA, with its contacts. This takes about a minute."""
    with _session_scope(session) as ega_session:
        return _fetch_paginated(ega_session, f"{api_url.rstrip('/')}/dacs")


def fetch_ega_dac_datasets(dac_id: str, api_url: str, session: Optional[requests.Session] = None) -> List[Dict]:
    """Fetch the datasets a DAC controls access to, as summaries without their DACs, files and studies.

    EGA answers an unknown DAC ID with an empty list, just as a DAC without datasets.
    """
    with _session_scope(session) as ega_session:
        return _fetch_paginated(ega_session, f"{api_url.rstrip('/')}/dacs/{dac_id}/datasets")


def fetch_ega_dataset(dataset_id: str, api_url: str) -> Dict:
    response = requests.get(f"{api_url}/datasets/{dataset_id}", timeout=DEFAULT_TIMEOUT)
    response.raise_for_status()

    return response.json()


def _fetch_ega_dataset_resource(dataset_id: str, api_url: str, resource: str) -> List[Dict]:
    """Fetch related resources of an EGA dataset; Not Found means the dataset has none of them."""
    response = requests.get(f"{api_url}/datasets/{dataset_id}/{resource}", timeout=30)
    if response.status_code == HTTPStatus.NOT_FOUND:
        # Not an error, but visible: if EGA stops serving a resource, every dataset would silently lose it
        logger.warning(
            "EGA dataset %s has no %s (Not Found: %s), so it is mapped without them", dataset_id, resource, response.url
        )
        return []
    response.raise_for_status()

    return response.json()


def fetch_ega_dacs(dataset_id: str, api_url: str) -> List[Dict]:
    """Fetch the Data Access Committees (DACs) that control access to an EGA dataset."""
    return _fetch_ega_dataset_resource(dataset_id, api_url, "dacs")


def fetch_ega_files(dataset_id: str, api_url: str) -> List[Dict]:
    """Fetch the files that together form an EGA dataset."""
    return _fetch_ega_dataset_resource(dataset_id, api_url, "files")


def fetch_ega_studies(dataset_id: str, api_url: str) -> List[Dict]:
    """Fetch the studies an EGA dataset belongs to, which hold the PubMed IDs of its publications."""
    return _fetch_ega_dataset_resource(dataset_id, api_url, "studies")


def _fetch_complete_ega_dataset(dataset_id: str, api_url: str) -> Optional[Dict]:
    """Fetch an EGA dataset with its DACs, files and studies, or None when any of them could not be fetched."""
    try:
        dataset = fetch_ega_dataset(dataset_id, api_url)
    except requests.RequestException as e:
        logger.error("Error fetching EGA dataset %s, so it is left out: %s", dataset_id, e)
        return None

    for key, label, fetch in (
        ("dacs", "DACs", fetch_ega_dacs),
        ("files", "files", fetch_ega_files),
        ("studies", "studies", fetch_ega_studies),
    ):
        try:
            dataset[key] = fetch(dataset_id, api_url)
        except requests.RequestException as e:
            logger.error("Error fetching %s for EGA dataset %s, so it is left out: %s", label, dataset_id, e)
            return None

    return dataset


def fetch_ega_datasets(dataset_ids: List[str], api_url: str) -> List[Dict]:
    """Fetch EGA datasets, each with its DACs, files and studies.

    A dataset is left out, with an error logged, when it or any of its DACs, files or studies cannot be fetched.
    Mapping it without them would give a degraded record, which a push to the FDP would use to overwrite a complete one.
    """
    datasets = []
    for dataset_id in dataset_ids:
        dataset = _fetch_complete_ega_dataset(dataset_id, api_url)
        if dataset is not None:
            datasets.append(dataset)

    return datasets
