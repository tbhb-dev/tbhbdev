# 4. Solution strategy

Operators can deploy and probe the binary on its own. Commands parse flags and map errors to exit status, while the HTTP server runs the listener. The health domain uses a flag to track service readiness.

At the webhook boundary, the adapter checks the path and limits the body. Intake verifies the signature and builds an envelope before it calls the store. Publishers and consumers use the envelope package to derive the same NATS subject and delivery key.

[HTTP server](../../../factory/events/internal/adapters/httpserver/httpserver.go) · [GitHub intake](../../../factory/events/internal/domain/intake/github.go)
