# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""In-memory fake for the 1Password Connect API."""

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.support.json import JSON

# The fake Connect API's own token, which reaches every vault.
TOKEN = "fake-test-token"  # noqa: S105


@dataclass
class FakeConnect:
    """A Connect API: vaults, items, the tokens that reach them, and faults.

    `tokens` maps a token to the vault names it reaches, or None for every
    vault. `tokens_file` adds the tokens the op stub has created. `status`
    makes every request answer with that HTTP status. `fail` makes a method,
    or a "METHOD /path", answer with a status instead of doing its work, and
    `fail_after` makes a method answer with one after doing it, and `raw`
    answers every request with that body.
    """

    vaults: dict[str, str] = field(default_factory=dict)
    items: dict[str, dict[str, JSON]] = field(default_factory=dict)
    tokens: dict[str, list[str] | None] = field(default_factory=lambda: {TOKEN: None})
    tokens_file: Path | None = None
    status: int | None = None
    fail: dict[str, int] = field(default_factory=dict)
    fail_after: dict[str, int] = field(default_factory=dict)
    raw: bytes | None = None
    requests: list[tuple[str, str]] = field(default_factory=list)
    url: str = ""
    count: int = 0
    token: str = TOKEN

    def vault(self, name: str) -> str:
        vault_id = f"v{len(self.vaults) + 1}"
        self.vaults[vault_id] = name
        self.items[vault_id] = {}
        return vault_id

    def item(self, vault_id: str, title: str, **values: str) -> str:
        self.count += 1
        item_id = f"i{self.count}"
        self.items[vault_id][item_id] = {
            "id": item_id,
            "title": title,
            "category": "LOGIN",
            "vault": {"id": vault_id},
            "version": 1,
            "fields": [
                {"id": f"f{n}", "label": k, "type": "CONCEALED", "value": v}
                for n, (k, v) in enumerate(values.items())
            ],
        }
        return item_id

    def reach(self, auth: str) -> list[str]:
        tokens = dict(self.tokens)
        if self.tokens_file is not None and self.tokens_file.exists():
            tokens.update(json.loads(self.tokens_file.read_text()))
        token = auth.removeprefix("Bearer ")
        if token not in tokens:
            raise KeyError(token)
        names = tokens[token]
        if names is None:
            return list(self.vaults)
        return [i for i, n in self.vaults.items() if n in names]

    def handle(self, method: str, path: str, auth: str, body: JSON | None) -> object:
        """The answer to one request: a JSON value, or an int status."""
        self.requests.append((method, path))
        if self.status is not None:
            return self.status
        try:
            reach = self.reach(auth)
        except KeyError:
            return 401
        parts = path.strip("/").split("/")[1:]
        if parts == ["vaults"]:
            return [{"id": v, "name": self.vaults[v]} for v in reach]
        if parts[1] not in reach:
            return 403
        before = self.fail.get(f"{method} {path}", self.fail.get(method))
        if before is not None:
            return before
        answer = self.items_route(method, parts[1], parts[3:], body)
        return self.fail_after.get(method, answer)

    def items_route(
        self, method: str, vault_id: str, rest: list[str], body: JSON | None
    ) -> object:
        items = self.items[vault_id]
        if not rest:
            if method == "POST":
                self.count += 1
                item = dict(body or {})
                item["id"] = f"i{self.count}"
                items[item["id"]] = item
                return item
            return [
                {k: v for k, v in item.items() if k != "fields"}
                for item in items.values()
            ]
        if rest[0] not in items:
            return 404
        if method == "DELETE":
            del items[rest[0]]
            return None
        if method == "PUT":
            items[rest[0]] = dict(body or {})
        return items[rest[0]]
