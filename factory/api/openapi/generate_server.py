# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Generate a strict Go server for the factory OpenAPI contract."""

import json
import sys
from pathlib import Path

import yaml


def exported(name: str) -> str:
    return name[0].upper() + name[1:]


def generate(contract: dict) -> str:
    operations = [
        (
            exported(operation["operationId"]),
            f"{verb.upper()} {path}",
            operation["responses"],
        )
        for path, methods in contract["paths"].items()
        for verb, operation in methods.items()
    ]
    lines = [
        "// SPDX-License-Identifier: Apache-2.0",
        "// Copyright Tony Burns",
        "",
        # Split the marker so source counters recognize only the output as generated.
        "// Code generated from the factory OpenAPI contract. DO" + " NOT EDIT.",
        "package gen",
        "",
        "import (",
        '\t"context"',
        '\t"encoding/json"',
        '\t"net/http"',
        ")",
        "",
    ]

    for name, schema in contract["components"]["schemas"].items():
        properties = schema["properties"]
        if set(schema["required"]) != set(properties):
            msg = f"{name} must contain only required fields"
            raise ValueError(msg)
        lines.append(f"type {name} struct {{")
        for field, spec in properties.items():
            go_type = {"string": "string"}[spec["type"]]
            lines.append(f"\t{exported(field)} {go_type} `json:{json.dumps(field)}`")
        lines.extend(["}", ""])

    lines.append("type StrictServerInterface interface {")
    lines.extend(
        f"\t{name}(context.Context) {name}Response" for name, _, _ in operations
    )
    lines.extend(["}", ""])

    for name, _, responses in operations:
        response_type = f"{name}Response"
        if len(responses) > 1:
            if any("content" in response for response in responses.values()):
                msg = (
                    f"{name} must have bodyless responses when it has multiple statuses"
                )
                raise ValueError(msg)
            lines.extend([f"type {response_type} int", "", "const ("])
            lines.extend(
                f"\t{name}{status}Response {response_type} = {status}"
                for status in responses
            )
            lines.append(")")
            write = ["\tw.WriteHeader(int(resp))"]
        else:
            status, response = next(iter(responses.items()))
            content = response.get("content")
            if content is None:
                lines.append(f"type {response_type} struct{{}}")
                write = [f"\tw.WriteHeader({status})"]
            else:
                model = content["application/json"]["schema"]["$ref"].removeprefix(
                    "#/components/schemas/"
                )
                lines.append(f"type {response_type} {model}")
                write = [
                    '\tw.Header().Set("Content-Type", "application/json")',
                    f"\tw.WriteHeader({status})",
                    "\t_ = json.NewEncoder(w).Encode(resp)",
                ]
        lines.extend(
            [
                "",
                f"func (resp {response_type}) write(w http.ResponseWriter) {{",
                *write,
                "}",
                "",
            ]
        )

    lines.extend(
        [
            "func NewStrictHandler(server StrictServerInterface) http.Handler {",
            "\tmux := http.NewServeMux()",
        ]
    )
    for name, route, _ in operations:
        lines.extend(
            [
                f"\tmux.HandleFunc({json.dumps(route)}, func(w http.ResponseWriter, r *http.Request) {{",
                f"\t\tserver.{name}(r.Context()).write(w)",
                "\t})",
            ]
        )
    return "\n".join([*lines, "\treturn mux", "}", ""])


if __name__ == "__main__":
    contract = yaml.safe_load(Path(sys.argv[1]).read_text(encoding="utf-8"))
    Path(sys.argv[2]).write_text(generate(contract), encoding="utf-8")
