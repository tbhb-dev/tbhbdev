# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Send one refusal record that names the rule and the tool, never the text."""

import json

from tbhbdev.run_telemetry import records


def send_refusal(rule: str, tool: str) -> None:
    """Send one record that RULE refused a call of TOOL."""
    endpoint, keys = records.from_environment()
    body = json.dumps({"event": "refusal", "rule": rule, "tool": tool})
    records.send(endpoint, keys, body)
