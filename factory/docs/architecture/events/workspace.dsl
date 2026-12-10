workspace extends "../factory/workspace.dsl" {
    name "Events service"
    description "The events command and the Go packages for health, webhook intake, and event envelopes."

    model {
        events = softwareSystem "Events service" "Serves health probes and defines the GitHub intake and event envelope contracts." {
            !docs .
            !adrs decisions

            eventModule = container "tbhbdev-events" "The factory/events Go module, including the executable and the standalone intake and envelope packages." "Go" {
                entrypoint = component "Process entry point" "Turns termination signals into context cancellation." "cmd/tbhbdev-events"
                cli = component "Command dispatch" "Resolves the listen address, calls a command, and maps the result to an exit code." "internal/cli"
                serve = component "Serve command" "Parses the listen flag and starts the health server." "internal/cmd/serve"
                check = component "Healthcheck command" "Parses the listen flag and probes the health server." "internal/cmd/healthcheck"
                version = component "Version command" "Prints the build version." "internal/cmd/version"
                healthServer = component "Health server" "Serves liveness and readiness probes and drains on cancellation." "internal/adapters/httpserver"
                readiness = component "Readiness state" "Holds the concurrent readiness flag." "internal/domain/health"
                webhook = component "GitHub webhook adapter" "Authenticates deliveries and maps intake outcomes to HTTP statuses. Exercised through handler tests." "internal/adapters/httpin"
                intake = component "GitHub intake" "Validates metadata and payloads, projects large bodies, and calls a supplied store." "internal/domain/intake"
                envelope = component "Event envelope" "Defines the shared event format, subject, delivery key, and body hash." "envelope"
            }
        }

        contributor -> eventModule "Runs the command and probes the service" "Command line, HTTP"
        entrypoint -> cli "Dispatches the invocation" "Go import"
        cli -> serve "Runs serve" "Go import"
        cli -> check "Runs healthcheck" "Go import"
        cli -> version "Runs version" "Go import"
        serve -> healthServer "Starts the server" "Go import"
        check -> healthServer "Calls the HTTP probe client" "Go import"
        healthServer -> readiness "Reads and updates readiness" "Go import"
        webhook -> intake "Verifies and normalizes deliveries" "Go import"
        intake -> envelope "Builds the envelope" "Go import"
    }

    views {
        systemContext events "Context" "The events service and the contributor who runs it." {
            include *
            autoLayout lr
        }

        container events "Containers" "The events service and its Go module." {
            include *
            autoLayout lr
        }

        component eventModule "Components" "The Go packages and their import relationships." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
