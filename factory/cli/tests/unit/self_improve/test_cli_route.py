lazy import pytest

from tbhbdev import cli


def test_factory_routes_loop_self_improve_to_the_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["factory", "loop", "self-improve", "--bogus"]) == 64
    assert "loop self-improve" in capsys.readouterr().err


def test_factory_still_routes_loop_conform(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["factory", "loop", "conform"]) == 64
    assert "loop conform LOOP" in capsys.readouterr().err
