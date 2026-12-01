#!/usr/bin/env python3
"""Create and publish a catalog in a dev FDP, and record its URI.

The URI is written to dev-setup/.state/catalog-<version>.uri, so that img2catalog runs can push into it with -c.
When the recorded catalog still exists in the FDP, nothing is created, so rerunning does not add duplicate catalogs.

Usage:
    python dev-setup/fdp/seed/seed_catalogs.py [v203|v210 ...]   (default: all versions)
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import requests
from fairclient.fdpclient import FDPClient
from rdflib import Graph

logger = logging.getLogger(__name__)

FDP_USER = "albert.einstein@example.com"
FDP_PASSWORD = "password"
REQUEST_TIMEOUT_SECONDS = 30

TTL_DIR = Path(__file__).parent
STATE_DIR = Path(__file__).parents[2] / ".state"

FDP_URLS = {
    "v203": "http://localhost:8081",
    "v210": "http://localhost:8082",
}


def catalog_exists(catalog_uri: str) -> bool:
    """Whether the FDP still serves the catalog, e.g. not after its volumes were removed."""
    try:
        response = requests.get(catalog_uri, headers={"Accept": "text/turtle"}, timeout=REQUEST_TIMEOUT_SECONDS)
    except requests.RequestException as e:
        msg = f"Cannot reach the FDP at {catalog_uri}; is it running?"
        raise ConnectionError(msg) from e
    return response.status_code == requests.codes.ok


def seed(version: str) -> str:
    """Returns the URI of the catalog of one FDP, creating and publishing it when needed."""
    fdp_url = FDP_URLS[version]
    uri_file = STATE_DIR / f"catalog-{version}.uri"
    if uri_file.is_file():
        catalog_uri = uri_file.read_text().strip()
        if catalog_exists(catalog_uri):
            logger.info("%s: using catalog %s", fdp_url, catalog_uri)
            return catalog_uri

    catalog = Graph().parse(TTL_DIR / f"catalog-{version}.ttl", format="turtle")
    client = FDPClient(fdp_url, FDP_USER, FDP_PASSWORD)
    catalog_uri = str(client.create_and_publish("catalog", catalog))

    STATE_DIR.mkdir(exist_ok=True)
    uri_file.write_text(f"{catalog_uri}\n")
    logger.info("%s: created and published catalog %s", fdp_url, catalog_uri)
    return catalog_uri


def main(versions: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    unknown = [version for version in versions if version not in FDP_URLS]
    if unknown:
        logger.error("Unknown FDP version(s) %s; choose from %s", ", ".join(unknown), ", ".join(FDP_URLS))
        return 1
    for version in versions or FDP_URLS:
        seed(version)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
