workspace extends "../factory/workspace.dsl" {
    name "workflows"
    description "The worker that runs the Temporal workflows of the factory."

    model {
        workflows = softwareSystem "workflows" "Runs the workflows of the factory on a Temporal task queue." {
            !docs .
            !adrs decisions
            worker = container "Workflow worker" "One Go binary that polls a task queue and runs the workflows and activities registered in it." "Go" {
                run = component "Run loop" "Parses the flags, dials Temporal, registers the workflow and activity, and polls until the process gets a signal." "cmd/tbhbdev-workflow-worker"
                tls = component "Security settings" "Builds the client certificate settings from the TLS flags. Without a flag the connection is plaintext." "cmd/tbhbdev-workflow-worker"
                ping = component "ping workflow" "Returns its input by running the echo activity with a 10 second timeout." "go.temporal.io/sdk/workflow"
                echo = component "echo activity" "Returns its input." "go.temporal.io/sdk/activity"
            }
        }

        temporal = softwareSystem "Temporal" "Stores workflow histories and dispatches tasks to the worker." "External"

        contributor -> workflows "Starts workflows and reads their results" "Temporal client"
        run -> tls "Builds connection settings" "Go call"
        run -> ping "Registers" "Go call"
        run -> echo "Registers" "Go call"
        ping -> echo "Runs as an activity" "Temporal activity"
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

        component worker "Components" "The parts of the worker and the workflow and activity it registers." {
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
