"""Pure checks on the state of an existing GitHub environment."""

from typing import NamedTuple

from tbhbdev.admin.policy import deployment


class Environment(NamedTuple):
    """What a write to an existing environment could undo."""

    reviewers: frozenset[tuple[str, int]]
    branches: object
    wait_timer: int


def whole_number(value: object) -> int:
    """A JSON integer; a bool, float or string would truncate or convert."""
    if isinstance(value, bool) or not isinstance(value, int):
        # The caller maps any ValueError to a refusal and drops its text.
        raise ValueError(value)  # noqa: TRY004  # pragma: no mutate
    return value


def json_list[T](value: T) -> T:
    """VALUE itself once it is a JSON array; an object or string would be misread."""
    if not isinstance(value, list):
        raise ValueError(value)  # noqa: TRY004  # pragma: no mutate
    return value


def weakens_environment(
    current: Environment,
    wanted: frozenset[tuple[str, int]],
    *,
    check_branches: bool,
    custom: bool,
) -> bool:
    """Whether the update would drop a reviewer, branch guard or wait timer."""
    if current.reviewers and current.reviewers != wanted:
        return True
    if (check_branches or current.branches is not None) and not (
        deployment.safe_branch_policy(current.branches, custom=custom)
    ):
        return True
    return current.wait_timer > 0
