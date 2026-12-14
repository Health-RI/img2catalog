#!/usr/bin/env python3
"""Write the img2catalog configuration of the XNAT test setup, with the UUID of the Health-RI custom form.

XNAT gives the form its UUID when xnat-populate registers it, so the UUID is looked up by the form title and filled in
for @DATASET_FORM_ID@ in img2catalog-test-config.toml. The result is written to dev-setup/.state/xnat-config.toml.

Usage:
    python dev-setup/xnat/render_config.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import requests

XNAT_URL = "http://localhost:8080"
XNAT_AUTH = ("admin", "admin")
REQUEST_TIMEOUT_SECONDS = 30

HERE = Path(__file__).parent
REPO = HERE.parents[1]
TEMPLATE = HERE / "img2catalog-test-config.toml"
FORM = REPO / "ext" / "xnat_custom_forms" / "health-ri-v2.0.2-dataset.json"
OUTPUT = REPO / "dev-setup" / ".state" / "xnat-config.toml"


def form_uuid(title: str) -> str:
    try:
        response = requests.get(f"{XNAT_URL}/xapi/customforms", auth=XNAT_AUTH, timeout=REQUEST_TIMEOUT_SECONDS)
        response.raise_for_status()
    except requests.RequestException as e:
        msg = f"Cannot list the custom forms of XNAT at {XNAT_URL}; is it running and populated? ({e})"
        raise SystemExit(msg) from e
    # The listing holds the form definition as a JSON string, in `contents`
    for form in response.json():
        if json.loads(form.get("contents") or "{}").get("title") == title:
            return form["formUUID"]
    msg = f"XNAT at {XNAT_URL} has no custom form {title!r}; check `docker compose ... logs xnat-populate`"
    raise SystemExit(msg)


def main() -> None:
    title = json.loads(FORM.read_text(encoding="utf-8"))["title"]
    uuid = form_uuid(title)
    OUTPUT.parent.mkdir(exist_ok=True)
    OUTPUT.write_text(TEMPLATE.read_text(encoding="utf-8").replace("@DATASET_FORM_ID@", uuid), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(REPO)} with form {title!r} ({uuid})", file=sys.stderr)


if __name__ == "__main__":
    main()
