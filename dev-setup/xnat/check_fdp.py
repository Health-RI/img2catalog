#!/usr/bin/env python3
"""Check what img2catalog pushed from the test XNAT into a dev FDP.

Reads the projects of fixtures.yaml and checks, in the GraphDB of the FDP, that:
- the public and protected projects with the opt-in keyword are in the seeded catalog, once each;
- the other projects (private, or without the keyword) are not in the FDP;
- the opt-in keyword was removed, and the fallback keyword is used when no keyword was left;
- datasets of projects with the custom form filled in have the form values, the others the fallback values of
  img2catalog-test-config.toml.

Prints PASS or FAIL per check and exits 1 when a check fails.

Usage:
    python dev-setup/xnat/check_fdp.py v203|v210
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml
from SPARQLWrapper import JSON, SPARQLWrapper

HERE = Path(__file__).parent
STATE_DIR = HERE.parent / ".state"

SPARQL_URLS = {
    "v203": "http://localhost:7201/repositories/fdp",
    "v210": "http://localhost:7202/repositories/fdp",
}

# As in img2catalog-test-config.toml
OPTIN = "healthdata_catalog"
FALLBACK_KEYWORD = "img2catalog-fallback"
FALLBACK_CONTACT = "Fallback contact"
FALLBACK_ACCESS = "http://publications.europa.eu/resource/authority/access-right/NON_PUBLIC"
# As in setup/populate.py
FORM_ACCESS = "http://publications.europa.eu/resource/authority/access-right/PUBLIC"
XNAT_PROJECT_URI = "http://localhost:8080/data/archive/projects/{}"

QUERY = """
PREFIX dcat: <http://www.w3.org/ns/dcat#>
PREFIX dct: <http://purl.org/dc/terms/>
PREFIX vcard: <http://www.w3.org/2006/vcard/ns#>
SELECT ?dataset ?title ?identifier ?access ?contact ?keyword ?inCatalog WHERE {
    ?dataset a dcat:Dataset ;
        dct:title ?title .
    FILTER(STRSTARTS(STR(?title), "img2catalog test "))
    OPTIONAL { ?dataset dct:identifier ?identifier }
    OPTIONAL { ?dataset dct:accessRights ?access }
    OPTIONAL { ?dataset dcat:contactPoint/vcard:fn ?contact }
    OPTIONAL { ?dataset dcat:keyword ?keyword }
    BIND(EXISTS { <%s> dcat:dataset ?dataset } AS ?inCatalog)
}
"""


def query_datasets(sparql_url: str, catalog_uri: str) -> dict[str, dict]:
    """The test datasets in the FDP, by title, with the values to check collected in sets."""
    sparql = SPARQLWrapper(sparql_url)
    sparql.setQuery(QUERY % catalog_uri)
    sparql.setReturnFormat(JSON)
    datasets: dict[str, dict] = {}
    for row in sparql.query().convert()["results"]["bindings"]:
        found = datasets.setdefault(row["title"]["value"], {})
        for name, binding in row.items():
            if name != "title":
                found.setdefault(name, set()).add(binding["value"])
    return datasets


class Checks:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, description: str, ok: bool, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {description}{'' if ok else f': {detail}'}")
        if not ok:
            self.failed += 1


def check_project(checks: Checks, spec: dict, found: dict | None) -> None:
    project_id = spec["id"]
    harvested = spec["accessibility"] != "private" and OPTIN in spec["keywords"]

    if not harvested:
        checks.check(
            f"{project_id} is not in the FDP", found is None, f"found {sorted((found or {}).get('dataset', []))}"
        )
        return

    if found is None:
        checks.check(f"{project_id} is in the FDP", False, "not found")
        return
    checks.check(f"{project_id} is in the FDP once", len(found["dataset"]) == 1, f"found {sorted(found['dataset'])}")
    checks.check(f"{project_id} is in the seeded catalog", "true" in found.get("inCatalog", set()))

    expected_keywords = {keyword for keyword in spec["keywords"] if keyword != OPTIN} or {FALLBACK_KEYWORD}
    keywords = found.get("keyword", set())
    checks.check(
        f"{project_id} has keywords {sorted(expected_keywords)}",
        keywords == expected_keywords,
        f"has {sorted(keywords)}",
    )

    if spec["form"]:
        expected = {
            "identifier": f"form-{project_id}",
            "access": FORM_ACCESS,
            "contact": f"Form contact {project_id}",
        }
        source = "form"
    else:
        expected = {
            "identifier": XNAT_PROJECT_URI.format(project_id),
            "access": FALLBACK_ACCESS,
            "contact": FALLBACK_CONTACT,
        }
        source = "XNAT and fallback"
    for name, value in expected.items():
        values = found.get(name, set())
        checks.check(
            f"{project_id} has the {source} {name}", values == {value}, f"expected {value!r}, has {sorted(values)}"
        )


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in SPARQL_URLS:
        raise SystemExit(f"Usage: {sys.argv[0]} {'|'.join(SPARQL_URLS)}")
    version = sys.argv[1]

    catalog_uri = (STATE_DIR / f"catalog-{version}.uri").read_text().strip()
    projects = yaml.safe_load((HERE / "fixtures.yaml").read_text(encoding="utf-8"))["projects"]
    datasets = query_datasets(SPARQL_URLS[version], catalog_uri)

    print(f"Checking FDP {version} (catalog {catalog_uri})")
    checks = Checks()
    for spec in projects:
        check_project(checks, spec, datasets.get(f"img2catalog test {spec['id']}"))

    if checks.failed:
        print(f"FAILED: {checks.failed} check(s) failed for FDP {version}", file=sys.stderr)
        sys.exit(1)
    print(f"All checks passed for FDP {version}")


if __name__ == "__main__":
    main()
