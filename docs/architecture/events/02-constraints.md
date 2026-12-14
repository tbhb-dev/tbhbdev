# 2. Constraints

| Constraint | Effect |
| --- | --- |
| Standalone startup | The health server starts without NATS, Postgres, or a registry connection. |
| Go package boundaries | The import contract lets command leaves call adapters and shared support. Intake policy lives behind the HTTP adapter. The public envelope package depends on the standard library. |
| Provider signature | GitHub signs the original body bytes. Intake checks those bytes before decoding JSON or projecting fields. |
| Body size | The GitHub adapter accepts at most 6 MiB. Bodies larger than 960 KiB qualify for routing projection when encoded for storage. |

[Service README](../../../factory/events/README.md) · [Go import contract](../../../factory/events/.go-arch-lint.yml)
