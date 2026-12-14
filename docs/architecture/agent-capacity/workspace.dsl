workspace extends "../../../factory/docs/architecture/factory/workspace.dsl" {
    name "agent-capacity"
    description "The agent-capacity packages and the import edges its architecture check allows."

    model {
        agents = softwareSystem "Agent tools" "Claude Code, Codex, and Antigravity write the usage data that agent-capacity reads." "External"
        collector = softwareSystem "OpenTelemetry collector" "Receives the exported metrics and logs over OTLP." "External"

        capacityService = softwareSystem "agent-capacity" "Reads plan usage windows from local sources and exports them as OpenTelemetry metrics." {
            !docs .
            !adrs decisions

            binary = container "agent-capacity" "The single static binary. The architecture check in .go-arch-lint.yml allows only the edges below." "Go" {
                main = component "cmd" "The process entry point." "cmd/agent-capacity"
                cli = component "cli" "Parses the command line, reads settings, and wires the commands." "internal/cli"
                capacity = component "capacity" "The window model and its aging rules." "internal/capacity"
                probe = component "probe" "The probe policy." "internal/domain/probe"
                spool = component "spool" "The snapshot format and its atomic writes." "internal/spool"
                claude = component "claude" "Reads Claude status-line snapshots and transcripts." "internal/source/claude"
                agy = component "agy" "Reads Antigravity quota snapshots." "internal/source/agy"
                codex = component "codex" "Reads Codex probe snapshots and rollout files." "internal/source/codex"
                session = component "session" "Runs agent sessions under a fixed permission floor." "internal/session"
                export = component "export" "Exports gauges and logs over OTLP." "internal/export"
            }
        }

        contributor -> main "Runs serve, probe, and the hooks" "Command line"
        agents -> main "Pipes status-line JSON to" "Hook"
        export -> collector "Exports metrics and logs to" "OTLP"

        main -> cli "Imports" "Go import"
        cli -> capacity "Imports" "Go import"
        cli -> probe "Imports" "Go import"
        cli -> spool "Imports" "Go import"
        cli -> claude "Imports" "Go import"
        cli -> agy "Imports" "Go import"
        cli -> codex "Imports" "Go import"
        cli -> session "Imports" "Go import"
        cli -> export "Imports" "Go import"
        probe -> capacity "Imports" "Go import"
        spool -> capacity "Imports" "Go import"
        claude -> spool "Imports" "Go import"
        claude -> capacity "Imports" "Go import"
        agy -> spool "Imports" "Go import"
        agy -> capacity "Imports" "Go import"
        codex -> spool "Imports" "Go import"
        codex -> capacity "Imports" "Go import"
        session -> spool "Imports" "Go import"
        session -> capacity "Imports" "Go import"
        export -> capacity "Imports" "Go import"
    }

    views {
        systemContext capacityService "Context" "agent-capacity, the agent tools it reads, and the collector it exports to." {
            include *
            autoLayout lr
        }

        container capacityService "Containers" "The binary is the only container." {
            include *
            autoLayout lr
        }

        component binary "Components" "The packages of agent-capacity and their allowed import edges." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
