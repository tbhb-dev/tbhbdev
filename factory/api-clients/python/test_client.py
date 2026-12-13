# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import unittest

import httpx2

from factory_api_client.api.health import get_health, get_readiness
from factory_api_client.api.schema import get_schema
from factory_api_client.api.version import get_version
from factory_api_client.client import Client
from factory_api_client.models.schema import Schema
from factory_api_client.models.version import Version


def _client(handler: httpx2.MockTransport) -> Client:
    return Client(base_url="http://factory.test", httpx_args={"transport": handler})


class GetVersionTest(unittest.TestCase):
    def test_reports_the_build_version(self) -> None:
        paths: list[str] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            paths.append(f"{request.method} {request.url.path}")
            return httpx2.Response(200, json={"version": "dev"})

        parsed = get_version.sync(client=_client(httpx2.MockTransport(handle)))

        self.assertEqual(paths, ["GET /v1/version"])
        self.assertEqual(parsed, Version(version="dev"))


class GetSchemaTest(unittest.TestCase):
    def test_reports_the_migration_version(self) -> None:
        paths: list[str] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            paths.append(f"{request.method} {request.url.path}")
            return httpx2.Response(200, json={"version": "7"})

        parsed = get_schema.sync(client=_client(httpx2.MockTransport(handle)))

        self.assertEqual(paths, ["GET /v1/schema"])
        self.assertEqual(parsed, Schema(version="7"))

    def test_an_unready_database_has_no_parsed_body(self) -> None:
        transport = httpx2.MockTransport(lambda _: httpx2.Response(503))

        response = get_schema.sync_detailed(client=_client(transport))

        self.assertEqual(response.status_code, 503)
        self.assertIsNone(response.parsed)


class GetHealthTest(unittest.TestCase):
    def test_reports_liveness(self) -> None:
        paths: list[str] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            paths.append(f"{request.method} {request.url.path}")
            return httpx2.Response(200)

        response = get_health.sync_detailed(client=_client(httpx2.MockTransport(handle)))

        self.assertEqual(paths, ["GET /healthz"])
        self.assertEqual(response.status_code, 200)


class GetReadinessTest(unittest.TestCase):
    def test_reports_ready(self) -> None:
        paths: list[str] = []

        def handle(request: httpx2.Request) -> httpx2.Response:
            paths.append(f"{request.method} {request.url.path}")
            return httpx2.Response(200)

        response = get_readiness.sync_detailed(client=_client(httpx2.MockTransport(handle)))

        self.assertEqual(paths, ["GET /readyz"])
        self.assertEqual(response.status_code, 200)

    def test_reports_unready(self) -> None:
        transport = httpx2.MockTransport(lambda _: httpx2.Response(503))

        response = get_readiness.sync_detailed(client=_client(transport))

        self.assertEqual(response.status_code, 503)


if __name__ == "__main__":
    unittest.main()
