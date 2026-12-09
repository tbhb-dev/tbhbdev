"""Receipt HTTP double shared by the o11y CLI tests."""

import json
from dataclasses import dataclass, field

lazy from tbhbops.o11y.validate import Document

RUN = "01" * 8
VALUE = 16843009


@dataclass
class Http:
    calls: list[tuple[str, str, bytes | None, dict[str, str], int]] = field(
        default_factory=list
    )
    overrides: dict[str, tuple[int, bytes] | Exception] = field(default_factory=dict)
    pending: int = 0

    def request(
        self,
        method: str,
        url: str,
        body: bytes | None,
        headers: dict[str, str],
        timeout: int,
    ) -> tuple[int, bytes]:
        self.calls.append((method, url, body, headers, timeout))
        for match, answer in self.overrides.items():
            if match in url:
                if isinstance(answer, Exception):
                    raise answer
                return answer
        if method == "POST":
            return 200, b"x" * 37
        if self.pending:
            self.pending -= 1
            return 503, b"sensitive"
        data: Document
        if "/api/traces/" in url:
            data = {
                "batches": [
                    {
                        "resource": {
                            "attributes": [
                                {
                                    "key": "service.name",
                                    "value": {"stringValue": f"o11y-check-{RUN}"},
                                }
                            ]
                        }
                    }
                ]
            }
        elif "/loki/" in url:
            data = {
                "status": "success",
                "data": {
                    "result": [{"values": [["1000000000000", f"o11y-check {RUN}"]]}]
                },
            }
        elif "/api/search?" in url:
            data = {"traces": [{}]}
        elif "timestamp(" in url:
            data = {"data": {"result": [{"value": [0, "1000"]}]}}
        elif "query_range?" in url:
            data = {"data": {"result": [{"values": [[0, str(VALUE)]]}]}}
        else:
            data = {"data": {"result": [{"value": [0, str(VALUE)]}]}}
        return 200, json.dumps(data).encode()
