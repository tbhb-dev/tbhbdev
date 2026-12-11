"""Repository path patterns shared by the admin policy modules."""

import re

PART = r"[a-z0-9_.-]+"
REPO = rf"/repos/{PART}/{PART}"
ORG_PACKAGES = rf"/orgs/{PART}/packages"


def query(method: str, target: str) -> str:
    """GitHub needs a package type on the org listing; only containers are read."""
    listing = method == "GET" and re.fullmatch(ORG_PACKAGES, target)
    return "?package_type=container" if listing else ""
