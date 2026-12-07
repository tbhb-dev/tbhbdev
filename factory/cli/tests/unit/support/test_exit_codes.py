from tbhbdev.support import exit_codes


def test_exit_code_values() -> None:
    assert exit_codes.EXIT_OK == 0
    assert exit_codes.EXIT_FAILURE == 1
    assert exit_codes.EXIT_ERROR == 2
    assert exit_codes.EXIT_USAGE == 64
    assert exit_codes.EXIT_TEMPFAIL == 75
