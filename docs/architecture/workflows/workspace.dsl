workspace extends "../../../factory/docs/architecture/factory/workspace.dsl" {
    name "workflows"
    description "The worker that runs the Temporal workflows of the factory."

    model {
        workflows = softwareSystem "workflows" "Runs the workflows of the factory on a Temporal task queue." {
            !docs .
            !adrs decisions
            worker = container "Workflow worker" "The serve command of tbhbdev-workflows. It polls a task queue, runs the workflows and activities registered in it, and answers health and version requests over HTTP." "Go" {
                run = component "Run loop" "Serves HTTP, dials Temporal with retries, starts the poller, and drains both when the process gets a signal." "internal/cmd/serve"
                tls = component "Security settings" "Builds the client certificate settings from the TLS flags. Without a flag the connection is plaintext." "internal/cmd/serve"
                health = component "HTTP handler" "Answers GET /healthz with 200 while the worker polls and GET /version with the build version." "internal/cmd/serve"
                registry = component "Registry" "Holds the workflows and activities the worker runs. It is empty today." "internal/cmd/serve"
            }
        }

        temporal = softwareSystem "Temporal" "Stores workflow histories and dispatches tasks to the worker." "External"

        contributor -> workflows "Starts workflows and reads their results" "Temporal client"
        run -> tls "Builds connection settings" "Go call"
        run -> health "Serves" "Go call"
        run -> registry "Registers" "Go call"
        run -> temporal "Polls the task queue" "gRPC"
    }

    views {
        systemContext workflows "Context" "The workflows system, Temporal, and the contributor." {
            include *
            autoLayout lr
        }

        container workflows "Containers" "The worker and the Temporal server it polls." {
            include *
            autoLayout lr
        }

        component worker "Components" "The parts of the worker and the registry of its workflows and activities." {
            include *
            autoLayout lr
        }

        styles {
            element "External" {
                background #999999
                color #ffffff
            }
        }
    }

    configuration {
        scope softwaresystem
    }
}
