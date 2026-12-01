#!/usr/bin/env python3
"""Create and publish one catalog per dev FDP, and record its URI.

The URI is written to SEED_DIR/catalog-<version>.uri, so that img2catalog runs can push into it with -c.
An FDP whose URI file already exists is skipped, so rerunning does not create duplicate catalogs.

Usage:
    python seed_catalogs.py
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

from fairclient.fdpclient import FDPClient
from rdflib import Graph

logger = logging.getLogger(__name__)

FDP_USER = os.environ.get("FDP_USER", "albert.einstein@example.com")
FDP_PASSWORD = os.environ.get("FDP_PASSWORD", "password")
SEED_DIR = Path(os.environ.get("SEED_DIR", "/seed"))
TTL_DIR = Path(__file__).parent

FDP_VERSIONS = {
    "v203": "http://fdp-v203.test",
    "v210": "http://fdp-v210.test",
}


def seed(version: str, fdp_url: str) -> None:
    """Creates and publishes the catalog of one FDP, unless it was seeded before."""
    uri_file = SEED_DIR / f"catalog-{version}.uri"
    if uri_file.is_file():
        logger.info("%s: already seeded with catalog %s", fdp_url, uri_file.read_text().strip())
        return

    ttl_file = TTL_DIR / f"catalog-{version}.ttl"
    catalog = Graph().parse(ttl_file, format="turtle")

    client = FDPClient(fdp_url, FDP_USER, FDP_PASSWORD)
    catalog_uri = client.create_and_publish("catalog", catalog)

    uri_file.write_text(f"{catalog_uri}\n")
    logger.info("%s: created and published catalog %s", fdp_url, catalog_uri)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    for version, fdp_url in FDP_VERSIONS.items():
        seed(version, fdp_url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
