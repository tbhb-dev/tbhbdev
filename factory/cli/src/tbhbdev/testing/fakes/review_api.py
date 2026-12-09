"""A fake GitHub REST client that replays canned review responses."""


class FakeAPI:
    def __init__(self, *responses: object) -> None:
        self.responses = iter(responses)
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []

    def request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> object:
        self.calls.append((method, path, payload))
        return next(self.responses)
