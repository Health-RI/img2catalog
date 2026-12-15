"""Create the img2catalog test users and projects in XNAT, with the Health-RI custom form.

Reads fixtures.yaml and creates its users, with their enabled and verified flags. Then, for every project:
- creates it, with a name, description, keywords and, when given, a PI;
- gives its members their access level (owner, member or collaborator);
- sets its accessibility (public, protected or private), when given;
- fills in the Health-RI custom form when the fixture says `form: true`.

Based on setup/populate.py of XNAT-Maintenance-Monitoring-scripts, which creates the users and members.

The custom form (ext/xnat_custom_forms/health-ri-v2.0.2-dataset.json) is registered site-wide for projects first.
XNAT gives the form its UUID; img2catalog finds the form data of a project by that UUID (dataset_form_id), so look it
up in XNAT (Administer > Custom Forms) and put it in your img2catalog configuration.

Safe to rerun: existing users, projects and the existing form are reused. Changes to the name, description, PI or
keywords of a fixture need a fresh XNAT (`docker compose ... down -v`). Runs as the xnat-populate compose service.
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
# XNAT's project user groups
ACCESS_LEVELS = ("owner", "member", "collaborator")
CREATE_ATTEMPTS = 30
CREATE_RETRY_SECONDS = 5

PROJECT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<xnat:Project ID="{id}" xmlns:xnat="http://nrg.wustl.edu/xnat"
              xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <xnat:name>{name}</xnat:name>
  <xnat:description>{description}</xnat:description>
  <xnat:keywords>{keywords}</xnat:keywords>
{pi}</xnat:Project>
"""

PI_XML = """  <xnat:PI>
    <xnat:firstname>{pi_firstname}</xnat:firstname>
    <xnat:lastname>{pi_lastname}</xnat:lastname>
    <xnat:title>{pi_title}</xnat:title>
    <xnat:institution>{pi_institution}</xnat:institution>
  </xnat:PI>
"""


def project_name(project_id: str) -> str:
    """The name of a test project, which img2catalog uses as the title of its dataset."""
    return f"img2catalog test {project_id}"


def form_values(project_id: str) -> dict[str, Any]:
    """The values filled in on the Health-RI form of a project, derived from its ID."""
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


def existing_logins(session) -> list[str]:
    """All login names known to XNAT.

    From /xapi/users rather than session.users: the latter is backed by /data/users, which leaves out disabled
    accounts, so they would be created again.
    """
    return session.get_json("/xapi/users")


def create_user(session, spec: dict[str, Any], password: str, existing: list[str]) -> None:
    """Create a user, then apply its enabled and verified flags."""
    login = spec["login"]

    if login in existing:
        print(f"  {login}: exists, updating flags only")
    else:
        payload = {
            "username": login,
            "firstName": spec["first_name"],
            "lastName": spec["last_name"],
            "email": spec["email"],
            "password": password,
            "admin": spec.get("admin", False),
            # Every account is created active; the flags are applied below, also on a rerun
            "enabled": True,
            "verified": True,
        }
        session.post("/xapi/users", json=payload, accepted_status=[200, 201])
        print(f"  {login}: created")

    # Applied separately: XNAT ignores these fields on creation
    for flag in ("enabled", "verified"):
        value = spec.get(flag, True)
        session.put(f"/xapi/users/{login}/{flag}/{str(value).lower()}", accepted_status=[200, 201, 204])
    print(f"    enabled={spec.get('enabled', True)} verified={spec.get('verified', True)}")


def project_description(spec: dict[str, Any]) -> str:
    """The default description of a test project, from its accessibility, keywords and form."""
    optin = "with" if "healthdata_catalog" in spec.get("keywords", []) else "without"
    form = "with" if spec.get("form") else "without"
    return (
        f"Test project of img2catalog: {spec.get('accessibility', 'private')}, {optin} the opt-in keyword, "
        f"{form} the Health-RI form filled in."
    )


def build_project_xml(spec: dict[str, Any]) -> str:
    pi = ""
    if spec.get("pi_lastname"):
        pi = PI_XML.format(
            pi_firstname=escape(spec.get("pi_firstname", "")),
            pi_lastname=escape(spec["pi_lastname"]),
            pi_title=escape(spec.get("pi_title", "")),
            pi_institution=escape(spec.get("pi_institution", "")),
        )
    return PROJECT_XML.format(
        id=escape(spec["id"]),
        name=escape(spec.get("name") or project_name(spec["id"])),
        description=escape(spec.get("description") or project_description(spec)),
        keywords=escape(" ".join(spec.get("keywords", []))),
        pi=pi,
    )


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
    accessibility = spec.get("accessibility")
    if accessibility is not None and accessibility not in ACCESSIBILITY:
        raise ValueError(f"unknown accessibility {accessibility!r}, expected one of {ACCESSIBILITY}")

    if project_id in session.projects:
        print(f"  {project_id}: exists, reusing")
    else:
        post_project(session, project_id, build_project_xml(spec))
        print(f"  {project_id}: created")

    project = session.projects[project_id]
    for login, level in spec.get("members", {}).items():
        if level not in ACCESS_LEVELS:
            raise ValueError(f"{login}: unknown access level {level!r}, expected one of {ACCESS_LEVELS}")
        project.set_access(login, level)
        print(f"    {login} -> {level}")

    if accessibility is not None:
        session.put(f"/data/projects/{project_id}/accessibility/{accessibility}", accepted_status=[200, 201])
        print(f"    accessibility: {accessibility}")

    if spec.get("form"):
        session.put(
            f"/xapi/custom-fields/projects/{project_id}/fields",
            json={form_uuid: form_values(project_id)},
            accepted_status=[200, 201],
        )
        print("    form: filled in")


def main(xnat_url: str, username: str, password: str, fixtures_path: str, form_path: str, user_password: str) -> None:
    fixtures = load_fixtures(fixtures_path)

    with xnat.connect(xnat_url, user=username, password=password) as session:
        print(f"Connected to {xnat_url}")
        form_uuid = register_form(session, form_path)

        failures = []
        existing = existing_logins(session)
        print("Users:")
        for spec in fixtures.get("users", []):
            try:
                create_user(session, spec, user_password, existing)
            # Broad on purpose: one bad fixture should not stop the rest
            except Exception as error:  # NOSONAR
                failures.append(f"user {spec['login']}: {error}")
                print(f"  FAILED {spec['login']}: {error}")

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
            os.environ["USER_PASSWORD"],
        )
    # Broad on purpose: a readable message in the compose log
    except Exception as error:  # NOSONAR
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
