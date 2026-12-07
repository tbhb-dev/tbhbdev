"""Tests for the Markdown code fence tracker."""

import pytest

from tbhbdev.support.fence import next_fence


@pytest.mark.parametrize(
    ("marker", "line", "expected"),
    [
        ("", "plain text", ""),
        ("", "```", "```"),
        ("", "~~~~ info", "~~~~"),
        ("", "   ```py", "```"),
        ("", "    ```", ""),
        ("```", "x", "```"),
        ("```", "```", ""),
        ("```", "  ```  ", ""),
        ("```", "`````", ""),
        ("```", "``` info", "```"),
        ("````", "```", "````"),
        ("````", "`````", ""),
        ("```", "~~~", "```"),
        ("~~~", "```", "~~~"),
        ("~~~", "~~~~", ""),
        ("```", "    ```", "```"),
    ],
)
def test_next_fence(marker: str, line: str, expected: str) -> None:
    assert next_fence(marker, line) == expected
