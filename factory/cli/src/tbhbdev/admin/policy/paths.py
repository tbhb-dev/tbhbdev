"""Repository path patterns shared by the admin policy modules."""

PART = r"[a-z0-9_.-]+"
REPO = rf"/repos/{PART}/{PART}"
SELF_REPOSITORY = "tbhb-dev/tbhbdev"
ORG = rf"/orgs/{PART}"
