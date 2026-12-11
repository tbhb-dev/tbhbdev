# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import unittest
from pathlib import Path

import yaml


class OpenAPIContractTest(unittest.TestCase):
    def test_factory_endpoints(self) -> None:
        source = Path(__file__).with_name("api.yaml")
        contract = yaml.safe_load(source.read_text(encoding="utf-8"))
        self.assertEqual(contract["openapi"], "3.0.3")

        endpoints = (
            ("/v1/version", "getVersion", {"200"}),
            ("/v1/schema", "getSchema", {"200", "503"}),
            ("/healthz", "getHealth", {"200"}),
            ("/readyz", "getReadiness", {"200", "503"}),
        )
        for path, operation_id, statuses in endpoints:
            with self.subTest(path=path):
                operation = contract["paths"][path]["get"]
                self.assertEqual(operation["operationId"], operation_id)
                self.assertEqual(set(operation["responses"]), statuses)

        response = contract["paths"]["/v1/version"]["get"]["responses"]["200"]
        self.assertEqual(
            response["content"]["application/json"]["schema"]["$ref"],
            "#/components/schemas/Version",
        )
        version = contract["components"]["schemas"]["Version"]
        self.assertIn("version", version["required"])
        self.assertEqual(version["properties"]["version"]["type"], "string")


if __name__ == "__main__":
    unittest.main()
