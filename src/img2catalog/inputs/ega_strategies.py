"""Strategies that choose which EGA datasets to import.

Each strategy resolves the accession IDs of datasets; the datasets themselves are then fetched in full by
`fetch_ega_datasets`, whichever strategy chose them.
"""

import logging
from typing import Dict, Iterable, List, Optional

from img2catalog.inputs.ega import create_ega_session, fetch_all_ega_dacs, fetch_ega_dac_datasets

logger = logging.getLogger(__name__)


def ids_from_dataset_ids(dataset_ids: Iterable[str]) -> List[str]:
    """Use the given dataset IDs, without duplicates, in the order given."""
    return list(dict.fromkeys(dataset_ids))


def ids_from_dacs(dac_ids: Iterable[str], api_url: str) -> List[str]:
    """Resolve the IDs of every dataset that one of the given DACs controls access to."""
    dataset_ids: Dict[str, None] = {}
    with create_ega_session() as session:
        for dac_id in dict.fromkeys(dac_ids):
            datasets = fetch_ega_dac_datasets(dac_id, api_url, session=session)
            if not datasets:
                logger.warning("EGA DAC %s has no datasets, or does not exist", dac_id)
            for dataset in datasets:
                if dataset.get("accession_id"):
                    dataset_ids[dataset["accession_id"]] = None
    return sorted(dataset_ids)


def dac_email_matches(email: Optional[str], domain: str) -> bool:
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


def _dac_matches(dac: Dict, domains: List[str]) -> bool:
    contacts = dac.get("contacts") or []
    return any(dac_email_matches((contact or {}).get("email"), domain) for contact in contacts for domain in domains)


def ids_from_dac_emails(domains: Iterable[str], api_url: str) -> List[str]:
    """Resolve the IDs of every dataset of the DACs that have a contact with an email in one of the given domains."""
    domains = list(domains)
    matching_dac_ids = [
        dac["accession_id"]
        for dac in fetch_all_ega_dacs(api_url)
        if dac.get("accession_id") and _dac_matches(dac, domains)
    ]
    logger.info(
        "%d EGA DACs have a contact email in %s: %s",
        len(matching_dac_ids),
        ", ".join(domains),
        ", ".join(matching_dac_ids),
    )
    return ids_from_dacs(matching_dac_ids, api_url)
