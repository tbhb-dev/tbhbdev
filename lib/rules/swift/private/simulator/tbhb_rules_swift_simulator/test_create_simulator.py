# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Use stdlib unittest so the smoke needs no third-party test packages.

import contextlib
import io
import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from tbhb_rules_swift_simulator import create_simulator

RUNTIMES = Path(__file__).with_name("testdata").joinpath("runtimes.json")


class CreateSimulatorTest(unittest.TestCase):  # noqa: TID251
    def setUp(self) -> None:
        self.simctl_calls: list[list[str]] = []
        self.created: list[tuple[tuple[str, ...], dict[str, bool]]] = []
        self.runtime_requests: list[tuple[None, str]] = []
        self.output = "UDID\n"
        self.replace(create_simulator, "simctl", self.simctl)
        self.replace(
            create_simulator, "create_and_boot_simulator", self.create_and_boot
        )
        self.replace(
            create_simulator, "selected_simulator_runtime", self.selected_runtime
        )

    def replace(self, target: object, name: str, value: object) -> None:
        original = getattr(target, name)
        setattr(target, name, value)
        self.addCleanup(setattr, target, name, original)

    def run_main(self, environ: dict[str, str], argv: list[str]) -> tuple[str, str]:
        saved = dict(os.environ)
        os.environ.clear()
        os.environ.update(environ)
        self.addCleanup(os.environ.update, saved)
        self.addCleanup(os.environ.clear)
        self.replace(sys, "argv", ["create_simulator", *argv])
        with (
            contextlib.redirect_stdout(io.StringIO()) as stdout,
            contextlib.redirect_stderr(io.StringIO()) as stderr,
        ):
            create_simulator.main()
        return stdout.getvalue(), stderr.getvalue()

    def simctl(self, args: list[str]) -> str:
        self.simctl_calls.append(args)
        return RUNTIMES.read_text()

    def create_and_boot(self, *args: str, **kwargs: bool) -> str:
        self.created.append((args, kwargs))
        return self.output

    def selected_runtime(self, runtime: None, sdk: str) -> SimpleNamespace:
        self.runtime_requests.append((runtime, sdk))
        return SimpleNamespace(version="27.2")

    def test_runner_environment_and_stdout(self) -> None:
        for reuse_value, expected in [("1", True), ("true", True), ("", False)]:
            with self.subTest(reuse_value=reuse_value):
                self.simctl_calls.clear()
                self.created.clear()
                stdout, stderr = self.run_main(
                    {
                        "SIMULATOR_DEVICE_TYPE": "iPhone 17",
                        "SIMULATOR_OS_VERSION": "27.2",
                        "SIMULATOR_SDK_VERSION": "27.2",
                        "SIMULATOR_REUSE_SIMULATOR": reuse_value,
                    },
                    [],
                )
                assert self.simctl_calls == [["list", "runtimes", "-j"]]
                assert self.created == [
                    (
                        (
                            "BAZEL_TEST_iPhone 17_27.2",
                            "iPhone 17",
                            "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
                        ),
                        {"reuse_simulator": expected},
                    )
                ]
                assert stdout == "UDID\n"
                assert "Selected simulator runtime" in stderr

    def test_sdk_fallback_and_cli_overrides(self) -> None:
        self.output = "UDID"
        self.run_main(
            {"SIMULATOR_SDK_VERSION": "27.2"},
            [
                "--device-type",
                "iPhone 17",
                "--name",
                "custom simulator",
                "--no-reuse-simulator",
            ],
        )
        assert self.runtime_requests == [(None, "27.2")]
        assert self.created == [
            (
                (
                    "custom simulator",
                    "iPhone 17",
                    "com.apple.CoreSimulator.SimRuntime.iOS-27-2",
                ),
                {"reuse_simulator": False},
            )
        ]


if __name__ == "__main__":
    unittest.main(verbosity=2)
