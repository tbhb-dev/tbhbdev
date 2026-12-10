import argparse
from typing import TYPE_CHECKING, NoReturn, override

from tbhbdev.support import arguments

if TYPE_CHECKING:
    import pytest


class _ExitsWithAMessage(argparse.ArgumentParser):
    @override
    def error(self, message: str) -> NoReturn:
        raise SystemExit(message)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--name", default="x")
    return parser


def test_parse_returns_the_namespace() -> None:
    result = arguments.parse(_parser(), ["--name", "y"])

    assert isinstance(result, argparse.Namespace)
    assert result.name == "y"


def test_bad_usage_returns_the_code_argparse_chose(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert arguments.parse(_parser(), ["--nope"]) == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert arguments.parse(_parser(), ["--help"]) == 0
    assert "usage: tool" in capsys.readouterr().out


def test_an_exit_with_a_message_returns_the_error_code() -> None:
    parser = _ExitsWithAMessage(prog="tool")

    assert arguments.parse(parser, ["--nope"]) == 2
