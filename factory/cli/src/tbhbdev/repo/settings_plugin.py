# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""The settings plugin: supplies ``repo-settings.toml`` to ``repo bootstrap``.

The ``tbhbdev.plugins`` entry point in ``pyproject.toml`` names this module, so
an installed build has a provider for the organization's standard repository
settings. The standard is merge commits only, delete the branch on merge, and
no wiki or projects. A change to it is a pull request that edits ``SETTINGS``.
"""

SETTINGS = """\
[defaults]
allow_squash_merge = false
allow_merge_commit = true
allow_rebase_merge = false
delete_branch_on_merge = true
has_wiki = false
has_projects = false
"""

FILES = {"repo-settings.toml": SETTINGS}


def config(name: str) -> str | None:
    """The text of the config file NAME this plugin supplies, or None."""
    return FILES.get(name)
