# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Generate the strict Go router for the factory API contract."""

from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined


def main() -> None:
    """Render typed handlers and method-specific routes from the contract."""
    source = Path(__file__).parent
    contract = yaml.safe_load((source / "api.yaml").read_text(encoding="utf-8"))
    routes = []
    models = {}

    for path, path_item in contract["paths"].items():
        for method, operation in path_item.items():
            name = operation["operationId"]
            route = {
                "name": name[0].upper() + name[1:],
                "pattern": f"{method.upper()} {path}",
                "body": "requestBody" in operation,
            }
            routes.append(route)
            if route["body"]:
                continue
            responses = operation["responses"]
            status, *other = sorted(responses)
            media = responses[status].get("content", {})
            model = ""
            if media:
                reference = media["application/json"]["schema"]["$ref"]
                model = reference.rsplit("/", 1)[1]
                fields = contract["components"]["schemas"][model]["properties"]
                models[model] = list(fields)
            (failure,) = other or [""]
            route.update(model=model, status=status, failure=failure)

    environment = Environment(
        loader=FileSystemLoader(source),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    template = environment.get_template("server.go.j2")
    print(template.render(routes=routes, models=models), end="")


if __name__ == "__main__":
    main()
