"""Tests for terminal text."""

from tbhbdev.support import terminal


def test_terminal_text_keeps_printable_text_newlines_and_tabs() -> None:
    assert terminal.terminal_text("a\tb\nc é") == "a\tb\nc é"


def test_terminal_text_drops_control_and_format_characters() -> None:
    assert terminal.terminal_text("a\x1b[31mb\x07\u202ec") == "a[31mbc"
