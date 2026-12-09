"""The secret values the credential tests read, and a reader over them."""

lazy from collections.abc import Callable

VALUES = {
    "example/gh/value": "example-gh-credential",
    "example/docker/value": (
        '{"auths":{"example.com":{"auth":"example-docker-credential"}}}'
    ),
    "example/signing/key": "example-signing",
    "example/primary/token": "example-claude",
    "example/app/client": "example-client",
}


def reader(values: dict[str, str], calls: list[str]) -> Callable[..., str]:
    """A secrets reader that records each reference it reads in CALLS."""

    def read(reference: str, **_kwargs: object) -> str:
        calls.append(reference)
        return values[reference]

    return read
