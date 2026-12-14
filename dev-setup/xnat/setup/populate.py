"""Create the img2catalog test projects in XNAT, with the Health-RI custom form.

Reads fixtures.yaml and, for every project:
- creates it, with a name, description, PI and keywords;
- sets its accessibility (public, protected or private);
- fills in the Health-RI custom form when the fixture says `form: true`.

The custom form (ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json) is registered site-wide for projects first.
XNAT gives the form its UUID; img2catalog finds the form data of a project by that UUID (dataset_form_id), so the run
scripts look it up by the form title.

Safe to rerun: existing projects and the existing form are reused. Changes to the name, description, PI or keywords of
a fixture need a fresh XNAT (`docker compose ... down -v`). Runs as the xnat-populate compose service.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import xnat
import yaml
from xnat.exceptions import XNATResponseError

ACCESSIBILITY = ("public", "protected", "private")
CREATE_ATTEMPTS = 30
CREATE_RETRY_SECONDS = 5

PROJECT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<xnat:Project ID="{id}" xmlns:xnat="http://nrg.wustl.edu/xnat"
              xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <xnat:name>{name}</xnat:name>
  <xnat:description>{description}</xnat:description>
  <xnat:keywords>{keywords}</xnat:keywords>
  <xnat:PI>
    <xnat:firstname>{pi_firstname}</xnat:firstname>
    <xnat:lastname>{pi_lastname}</xnat:lastname>
    <xnat:title>{pi_title}</xnat:title>
    <xnat:institution>{pi_institution}</xnat:institution>
  </xnat:PI>
</xnat:Project>
"""


def project_name(project_id: str) -> str:
    """The name of a test project, which img2catalog uses as the title of its dataset."""
    return f"img2catalog test {project_id}"


def form_values(project_id: str) -> dict[str, Any]:
    """The values filled in on the Health-RI form of a project; check_fdp.py expects the same values in the FDP.

    They differ from the fallbacks in img2catalog-test-config.toml, so the FDP shows which of the two was used.
    """
    return {
        "identifier": f"form-{project_id}",
        "access_rights": "http://publications.europa.eu/resource/authority/access-right/PUBLIC",
        "applicable_legislation": ["http://data.europa.eu/eli/reg/2025/327/oj"],
        "theme": ["http://publications.europa.eu/resource/authority/data-theme/HEAL"],
        "contact_point": {
            "formatted_name": f"Form contact {project_id}",
            "email": "mailto:form-contact@example.org",
        },
        "publisher": {
            "name": ["Form publisher"],
            "identifier": ["http://example.org/form-publisher"],
            "mbox": "mailto:form-publisher@example.org",
            "homepage": "http://example.org/form-publisher",
        },
    }


def load_fixtures(path: str) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def find_form_uuid(session, title: str) -> str | None:
    """The UUID of the custom form with this title, or None when XNAT has none."""
    # The listing holds the form definition as a JSON string, in `contents`
    for form in session.get_json("/xapi/customforms"):
        if json.loads(form.get("contents") or "{}").get("title") == title:
            return form["formUUID"]
    return None


def register_form(session, form_path: str) -> str:
    """Register the Health-RI form site-wide for projects, unless it is there already, and return its UUID."""
    builder = json.loads(Path(form_path).read_text(encoding="utf-8"))
    title = builder["title"]

    form_uuid = find_form_uuid(session, title)
    if form_uuid:
        print(f"Form {title!r} already exists: {form_uuid}")
        return form_uuid

    payload = {
        "submission": {
            "data": {
                "zIndex": 10,
                "xnatDatatype": {"label": "Project", "value": "xnat:projectData"},
                "isThisASiteWideConfiguration": "yes",
            }
        },
        "builder": builder,
    }
    # XNAT answers with the UUID it gave the form
    form_uuid = session.put("/xapi/customforms/save", json=payload, accepted_status=[200, 201]).text.strip()
    print(f"Registered form {title!r}: {form_uuid}")
    return form_uuid


def post_project(session, project_id: str, xml: str) -> None:
    """Create a project, retrying while XNAT is still finishing its start.

    In the first seconds after its first start, XNAT answers 500 (a NullPointerException in initArcProject) and leaves
    a half-created project behind. That project is deleted before the next attempt.
    """
    for attempt in range(1, CREATE_ATTEMPTS + 1):
        try:
            session.post(
                "/data/archive/projects",
                data=xml.encode("utf-8"),
                headers={"Content-Type": "application/xml"},
                accepted_status=[200, 201],
            )
        except XNATResponseError as error:
            if attempt == CREATE_ATTEMPTS:
                raise
            print(f"  {project_id}: XNAT is not ready to create projects ({error}); retrying")
            session.delete(f"/data/projects/{project_id}", accepted_status=[200, 404])
            time.sleep(CREATE_RETRY_SECONDS)
        else:
            break
        finally:
            # The projects listing is cached, so a new project is only visible once the cache is dropped
            session.clearcache()


def create_project(session, spec: dict[str, Any], form_uuid: str) -> None:
    project_id = spec["id"]
    accessibility = spec["accessibility"]
    if accessibility not in ACCESSIBILITY:
        raise ValueError(f"unknown accessibility {accessibility!r}, expected one of {ACCESSIBILITY}")

    if project_id in session.projects:
        print(f"  {project_id}: exists, reusing")
    else:
        xml = PROJECT_XML.format(
            id=escape(project_id),
            name=escape(project_name(project_id)),
            description=escape(
                f"Test project of img2catalog: {accessibility}, "
                f"{'with' if 'healthdata_catalog' in spec['keywords'] else 'without'} the opt-in keyword, "
                f"{'with' if spec['form'] else 'without'} the Health-RI form filled in."
            ),
            keywords=escape(" ".join(spec["keywords"])),
            pi_firstname=escape(spec["pi_firstname"]),
            pi_lastname=escape(spec["pi_lastname"]),
            pi_title=escape(spec["pi_title"]),
            pi_institution=escape(spec["pi_institution"]),
        )
        post_project(session, project_id, xml)
        print(f"  {project_id}: created")

    session.put(f"/data/projects/{project_id}/accessibility/{accessibility}", accepted_status=[200, 201])
    print(f"    accessibility: {accessibility}")

    if spec["form"]:
        session.put(
            f"/xapi/custom-fields/projects/{project_id}/fields",
            json={form_uuid: form_values(project_id)},
            accepted_status=[200, 201],
        )
        print("    form: filled in")


def main(xnat_url: str, username: str, password: str, fixtures_path: str, form_path: str) -> None:
    fixtures = load_fixtures(fixtures_path)

    with xnat.connect(xnat_url, user=username, password=password) as session:
        print(f"Connected to {xnat_url}")
        form_uuid = register_form(session, form_path)

        failures = []
        print("Projects:")
        for spec in fixtures["projects"]:
            try:
                create_project(session, spec, form_uuid)
            # Broad on purpose: one bad fixture should not stop the rest
            except Exception as error:  # NOSONAR
                failures.append(f"project {spec['id']}: {error}")
                print(f"  FAILED {spec['id']}: {error}")

        if failures:
            print(f"\nFinished with {len(failures)} failure(s):")
            for failure in failures:
                print(f"  - {failure}")
            raise SystemExit(1)

        print("Done.")


if __name__ == "__main__":
    try:
        main(
            os.environ["XNAT_URL"],
            os.environ["ADMIN_USERNAME"],
            os.environ["ADMIN_PASSWORD"],
            os.environ["FIXTURES"],
            os.environ["FORM"],
        )
    # Broad on purpose: a readable message in the compose log
    except Exception as error:  # NOSONAR
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
