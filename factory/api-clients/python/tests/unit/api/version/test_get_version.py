# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import unittest

import httpx

from factory_api_client.api.version import get_version
from factory_api_client.client import Client


class GetVersionTest(unittest.TestCase):
    def test_get_version(self) -> None:
        def respond(request: httpx.Request) -> httpx.Response:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url.path, "/v1/version")
            return httpx.Response(200, json={"version": "1.2.3"})

        with httpx.Client(
            base_url="https://api.example",
            transport=httpx.MockTransport(respond),
        ) as http:
            client = Client(base_url=str(http.base_url)).set_httpx_client(http)
            response = get_version.sync(client=client)
        if response is None:
            self.fail("Expected a version in the response")
        self.assertEqual(response.version, "1.2.3")


if __name__ == "__main__":
    unittest.main()
