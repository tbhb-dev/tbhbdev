// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

workspace extends "../../../factory/docs/architecture/factory/workspace.dsl" {
    name "Factory API"
    description "The factory service that reports build version, liveness, and readiness."

    model {
        client = softwareSystem "HTTP client" "Reads the build version or probes service health." "External"

        api = softwareSystem "Factory API" "Serves the version and health contract." {
            !docs .
            !adrs decisions

            server = container "API server" "Runs the tbhbdev-api executable." "Go" {
                entry = component "Process entry" "Sets up signal cancellation and returns the command exit status." "Go"
                cli = component "Command line" "Loads listener settings and dispatches serve, healthcheck, and version." "Go"
                http = component "HTTP adapter" "Owns the listener and shutdown and implements the typed operations." "net/http"
                router = component "Generated router" "Dispatches requests and encodes responses from the OpenAPI contract." "net/http"
                probe = component "Liveness probe" "Calls the running listener and requires HTTP 200." "net/http"
            }
        }

        contributor -> entry "Runs API commands" "CLI"
        client -> router "Requests version or health" "HTTP"
        entry -> cli "Runs with the signal context" "Go"
        cli -> http "Starts the listener" "Go"
        cli -> probe "Checks liveness" "Go"
        http -> router "Installs the generated handler" "Go"
        router -> http "Calls typed operations" "Go"
        probe -> router "Requests liveness from the serve process" "HTTP"
    }

    views {
        systemContext api "SystemContext" "The factory API, contributors, and HTTP clients." {
            include *
            autoLayout lr
        }

        container api "Containers" "The Go service and its callers." {
            include *
            autoLayout lr
        }

        component server "Components" "Command wiring, listener, generated routes, and liveness probe." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
