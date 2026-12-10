workspace extends "../factory/workspace.dsl" {
    name "Events service"
    description "The tbhbdev-events health server and its GitHub webhook intake code."

    model {
        github = softwareSystem "GitHub" "Sends signed webhook deliveries." "External"

        events = softwareSystem "Events service" "Provides service health checks and defines how GitHub deliveries become event envelopes." {
            !docs .
            !adrs decisions

            server = container "Events server" "Runs the health listener. The GitHub intake code awaits listener and store wiring." "Go" {
                cli = component "Command line" "Binds serve, healthcheck, and version to the process." "Go"
                health = component "Health endpoints" "Serves health probes and drains the HTTP listener on shutdown." "net/http"
                readiness = component "Readiness state" "Tracks when the listener is ready to accept traffic." "Go"
                webhook = component "GitHub webhook adapter" "Authenticates and bounds incoming requests. The serve command does not mount this handler yet." "net/http"
                intake = component "GitHub intake" "Validates authenticated deliveries and passes event envelopes to an injected store." "Go"
                envelope = component "Event envelope" "Defines the encoded event, subject, delivery key, and body hash." "Go"
            }
        }

        contributor -> cli "Starts and probes the service" "CLI"
        cli -> health "Starts the listener and probes liveness" "Go"
        health -> readiness "Reads and updates readiness" "Go"
        github -> webhook "Delivers signed webhooks once ingress is wired" "HTTP"
        webhook -> intake "Passes verified deliveries" "Go"
        intake -> envelope "Creates event envelopes" "Go"
    }

    views {
        systemContext events "SystemContext" "The events service, its operators, and the intended GitHub ingress." {
            include *
            autoLayout lr
        }

        container events "Containers" "The events server is the only service container." {
            include *
            autoLayout lr
        }

        component server "Components" "The health server and the GitHub intake path are separate inside the service." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
