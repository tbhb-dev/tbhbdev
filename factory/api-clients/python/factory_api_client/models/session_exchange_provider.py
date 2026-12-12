from enum import StrEnum


class SessionExchangeProvider(StrEnum):
    GITHUB = "github"

    def __str__(self) -> str:
        return str(self.value)
