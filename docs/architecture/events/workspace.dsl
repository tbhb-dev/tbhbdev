workspace extends "../../../factory/docs/architecture/factory/workspace.dsl" {
    name "Events service"
    description "The tbhbdev-events GitHub webhook intake, JetStream store, and Postgres archive."

    model {
        github = softwareSystem "GitHub" "Sends signed webhook deliveries." "External"
        nats = softwareSystem "NATS JetStream" "Stores and delivers event envelopes." "External"
        gatewaydb = softwareSystem "Gateway database" "Archives event deliveries." "External"

        events = softwareSystem "Events service" "Accepts and archives GitHub deliveries and provides service health checks." {
            !docs .
            !adrs decisions

            server = container "Events server" "Runs the HTTP listener and the archive consumer." "Go" {
                cli = component "Command line" "Binds serve, healthcheck, and version to the process." "Go"
                health = component "Health endpoints" "Serves health probes and drains the HTTP listener on shutdown." "net/http"
                readiness = component "Readiness state" "Tracks when the listener is ready to accept traffic." "Go"
                webhook = component "GitHub webhook adapter" "Authenticates and bounds incoming requests." "net/http"
                intake = component "GitHub intake" "Validates authenticated deliveries and passes event envelopes to an injected store." "Go"
                envelope = component "Event envelope" "Defines the encoded event, subject, delivery key, and body hash." "Go"
                archive = component "Postgres archive" "Copies event deliveries from a durable consumer to Postgres." "Go"
            }
        }

        contributor -> cli "Starts and probes the service" "CLI"
        cli -> health "Starts the listener and probes liveness" "Go"
        health -> readiness "Reads and updates readiness" "Go"
        github -> webhook "Delivers signed webhooks" "HTTP"
        webhook -> intake "Passes verified deliveries" "Go"
        intake -> envelope "Creates event envelopes" "Go"
        intake -> nats "Publishes event envelopes" "NATS"
        archive -> nats "Consumes stored deliveries" "NATS"
        archive -> gatewaydb "Inserts event rows" "Postgres"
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
