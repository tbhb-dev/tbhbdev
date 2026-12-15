# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Stub plugin entry points for plugin loader tests."""

from dataclasses import dataclass, field

from tbhbdev import plugins


@dataclass
class StubPlugin:
    """A plugin object that supplies config files by name."""

    files: dict[str, str] = field(default_factory=dict)

    def config(self, name: str) -> str | None:
        return self.files.get(name)


@dataclass
class StubEntryPoint:
    """An entry point that loads TARGET, or raises it when it's an exception."""

    name: str
    target: object

    def load(self) -> object:
        if isinstance(self.target, BaseException):
            raise self.target
        return self.target


@dataclass
class Installed:
    """The entry points the fake `entry_points` returns, in order."""

    points: list[object] = field(default_factory=list)

    def add(self, name: str, target: object) -> None:
        self.points.append(StubEntryPoint(name, target))
        plugins.load.cache_clear()

    def stub(
        self,
        name: str,
        *,
        files: dict[str, str] | None = None,
    ) -> None:
        """Add a plugin with the config FILES, by name."""
        self.add(name, StubPlugin(files or {}))
