"""A fake GitHub REST client that replays canned review responses."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


class FakeAPI:
    def __init__(self, *responses: object) -> None:
        self.responses = iter(responses)
        self.calls: list[tuple[str, str, JSON | None]] = []

    def request(self, method: str, path: str, payload: JSON | None = None) -> object:
        self.calls.append((method, path, payload))
        return next(self.responses)
