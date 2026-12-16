"""Read datasets from the EGA metadata API.

Choosing the datasets and fetching them are separate steps. One of the `ids_from_*` strategies resolves the accession
IDs of the datasets to import, after which `fetch_ega_datasets` fetches each of them in full, whichever strategy chose
them.
"""

import logging
from http import HTTPStatus
from typing import Dict, Iterable, List, Optional, Tuple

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


# Strategies that choose the datasets


def ids_from_dataset_ids(dataset_ids: Iterable[str]) -> List[str]:
    """Use the given dataset IDs, without duplicates, in the order given."""
    return list(dict.fromkeys(dataset_ids))


def ids_from_dacs(dac_ids: Iterable[str], api_url: str) -> List[str]:
    """Resolve the IDs of every dataset that one of the given DACs controls access to."""
    with _create_session() as session:
        return _dataset_ids_of_dacs(session, dac_ids, api_url)


def ids_from_dac_emails(domains: Iterable[str], api_url: str) -> List[str]:
    """Resolve the IDs of every dataset of the DACs that have a contact with an email in one of the given domains.

    A domain matches itself and its subdomains, see `_dac_email_matches`. Looking through all DACs takes about a minute.
    """
    domains = list(domains)
    with _create_session() as session:
        matching_dac_ids = [
            dac["accession_id"]
            for dac in _fetch_all_dacs(session, api_url)
            if dac.get("accession_id") and _dac_matches(dac, domains)
        ]
        logger.info(
            "%d EGA DACs have a contact email in %s: %s",
            len(matching_dac_ids),
            ", ".join(domains),
            ", ".join(matching_dac_ids),
        )
        return _dataset_ids_of_dacs(session, matching_dac_ids, api_url)


def _dataset_ids_of_dacs(session: requests.Session, dac_ids: Iterable[str], api_url: str) -> List[str]:
    dataset_ids: Dict[str, None] = {}
    for dac_id in dict.fromkeys(dac_ids):
        datasets = _fetch_dac_datasets(session, dac_id, api_url)
        if not datasets:
            logger.warning("EGA DAC %s has no datasets, or does not exist", dac_id)
        for dataset in datasets:
            if dataset.get("accession_id"):
                dataset_ids[dataset["accession_id"]] = None
    return sorted(dataset_ids)


def _dac_matches(dac: Dict, domains: List[str]) -> bool:
    contacts = dac.get("contacts") or []
    return any(_dac_email_matches((contact or {}).get("email"), domain) for contact in contacts for domain in domains)


def _dac_email_matches(email: Optional[str], domain: str) -> bool:
    """Whether the domain of an email is the given domain or one of its subdomains, ignoring case.

    A leading dot is optional, so `.nl` and `nl` both match `x@umcg.nl`. `radboudumc.nl` matches
    `x@lab.radboudumc.nl`, but not `x@notradboudumc.nl`.
    """
    if not email or "@" not in email:
        return False
    email_domain = email.rsplit("@", 1)[1].strip().lower()
    wanted = domain.strip().lower().lstrip(".")
    if not wanted:
        return False
    return email_domain == wanted or email_domain.endswith(f".{wanted}")


# Fetching the chosen datasets


def fetch_ega_datasets(dataset_ids: List[str], api_url: str) -> List[Dict]:
    """Fetch EGA datasets, each with its DACs, files and studies.

    A dataset is left out, with an error logged, when it or any of its DACs, files or studies cannot be fetched.
    Mapping it without them would give a degraded record, which a push to the FDP would use to overwrite a complete one.
    """
    datasets = []
    for dataset_id in dataset_ids:
        dataset = _fetch_complete_dataset(dataset_id, api_url)
        if dataset is not None:
            datasets.append(dataset)

    return datasets


def _fetch_complete_dataset(dataset_id: str, api_url: str) -> Optional[Dict]:
    """Fetch an EGA dataset with its DACs, files and studies, or None when any of them could not be fetched."""
    try:
        dataset = _fetch_dataset(dataset_id, api_url)
    except requests.RequestException as e:
        logger.error("Error fetching EGA dataset %s, so it is left out: %s", dataset_id, e)
        return None

    for key, label in (("dacs", "DACs"), ("files", "files"), ("studies", "studies")):
        try:
            dataset[key] = _fetch_dataset_resource(dataset_id, api_url, key)
        except requests.RequestException as e:
            logger.error("Error fetching %s for EGA dataset %s, so it is left out: %s", label, dataset_id, e)
            return None

    return dataset


def _fetch_dataset(dataset_id: str, api_url: str) -> Dict:
    response = requests.get(f"{api_url}/datasets/{dataset_id}", timeout=DEFAULT_TIMEOUT)
    response.raise_for_status()

    return response.json()


def _fetch_dataset_resource(dataset_id: str, api_url: str, resource: str) -> List[Dict]:
    """Fetch the DACs, files or studies of an EGA dataset; Not Found means the dataset has none of them.

    The studies hold the PubMed IDs of the dataset's publications.
    """
    response = requests.get(f"{api_url}/datasets/{dataset_id}/{resource}", timeout=DEFAULT_TIMEOUT)
    if response.status_code == HTTPStatus.NOT_FOUND:
        # Not an error, but visible: if EGA stops serving a resource, every dataset would silently lose it
        logger.warning(
            "EGA dataset %s has no %s (Not Found: %s), so it is mapped without them", dataset_id, resource, response.url
        )
        return []
    response.raise_for_status()

    return response.json()


# EGA API lists


def _create_session(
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


def _fetch_all_dacs(session: requests.Session, api_url: str) -> List[Dict]:
    """Fetch every Data Access Committee (DAC) in EGA, with its contacts."""
    return _fetch_paginated(session, f"{api_url.rstrip('/')}/dacs")


def _fetch_dac_datasets(session: requests.Session, dac_id: str, api_url: str) -> List[Dict]:
    """Fetch the datasets a DAC controls access to, as summaries without their DACs, files and studies.

    EGA answers an unknown DAC ID with an empty list, just as a DAC without datasets.
    """
    return _fetch_paginated(session, f"{api_url.rstrip('/')}/dacs/{dac_id}/datasets")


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
