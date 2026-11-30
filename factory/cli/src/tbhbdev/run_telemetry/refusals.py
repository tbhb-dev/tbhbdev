# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Send one refusal record that names the rule and the tool, never the text."""

import json
import os

from tbhbdev.run_telemetry import records


def send_refusal(rule: str, tool: str, hook: str = "unnamed") -> None:
    """Send one record that RULE refused a call of TOOL, made by HOOK.

    The record carries the run id (from the resource attributes, else
    `TBHB_RUN_ID`, else `_none` outside a run) and HOOK as resource
    attributes, so a hook failure belongs to its own run.
    """
    endpoint, keys = records.from_environment()
    if not keys.get("tbhb.run.id"):
        keys["tbhb.run.id"] = os.environ.get("TBHB_RUN_ID") or "_none"
    keys["tbhb.hook.name"] = hook
    body = json.dumps({"event": "refusal", "rule": rule, "tool": tool})
    records.send(endpoint, keys, body)
