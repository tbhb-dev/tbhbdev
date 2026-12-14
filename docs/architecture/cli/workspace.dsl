workspace extends "../factory/workspace.dsl" {
    name "tbhbdev-next"
    description "The Go command-line tool and the components its architecture check allows to import each other."

    model {
        tool = softwareSystem "tbhbdev-next" "The Go command-line tool of the monorepo." {
            cliModule = container "factory/cli" "The Go module of the tool. The architecture check in .go-arch-lint.yml allows only the edges below." "Go" {
                main = component "main" "The entry point of tbhbdev-next." "cmd/tbhbdev-next"
                e2eMain = component "e2e_main" "The entry point that registers the hook fixture command." "cmd/tbhbdev-next-e2e"
                gometrics = component "gometrics" "The Go source metrics tool." "cmd/gometrics"
                releaseverify = component "releaseverify" "The release verification tool." "cmd/releaseverify"
                cli = component "cli" "Parses the root command line and dispatches subcommands." "internal/cli"
                repo = component "repo" "Repository use cases." "internal/domain/repo"
                githubrepo = component "githubrepo" "Reads one repository through the GitHub API client." "internal/adapters/githubrepo"
                credential = component "credential" "Resolves the real gh executable and reads session GitHub tokens." "internal/adapters/credential"
                pendingstore = component "pendingstore" "Writes pending memory records as JSON files in the user's home." "internal/adapters/pendingstore"
                worktree = component "worktree" "Discovers Git worktrees from filesystem metadata." "internal/adapters/worktree"
                e2e = component "e2e" "The end-to-end tests that run the commands with testscript." "internal/e2e"
            }

            configModule = container "factory/config" "The shared configuration module. No factory/cli package imports it yet." "Go" {
                config = component "config" "The root package of the module." "."
                configtest = component "configtest" "Test helpers for configuration." "configtest"
                load = component "load" "Loads configuration from TOML." "load"
            }

            supportModule = container "factory/support" "Shared Go packages for factory commands." "Go" {
                telemetry = component "telemetry" "Resolves OpenTelemetry settings and exports command logs and spans." "telemetry"
            }

            sharedModule = container "factory/x" "The shared support module. No factory/cli package imports it yet." "Go" {
                x = component "x" "The root package of the module." "."
                errs = component "errs" "Error helpers." "errs"
                process = component "process" "Process helpers." "process"
                testkit = component "testkit" "Test helpers for commands." "testkit"
                output = component "output" "Output helpers." "output"
                processtest = component "processtest" "Test helpers for processes." "process/processtest"
            }
        }

        contributor -> tool "Runs" "Command line"

        main -> cli "Imports" "Go import"
        e2eMain -> cli "Imports" "Go import"
        cli -> pendingstore "Imports" "Go import"
        cli -> worktree "Imports" "Go import"
        githubrepo -> repo "Imports" "Go import"
        configtest -> config "Imports" "Go import"
        load -> config "Imports" "Go import"
        output -> errs "Imports" "Go import"
        processtest -> process "Imports" "Go import"
    }

    views {
        systemContext tool "Context" "The tool and the contributor who runs it." {
            include *
            autoLayout lr
        }

        container tool "Containers" "The Go modules of the tool." {
            include *
            autoLayout lr
        }

        component cliModule "CliComponents" "The components of factory/cli and their allowed edges." {
            include *
            autoLayout lr
        }

        component configModule "ConfigComponents" "The components of factory/config and their allowed edges." {
            include *
            autoLayout lr
        }

        component supportModule "SupportComponents" "The shared command telemetry component." {
            include *
            autoLayout lr
        }

        component sharedModule "SharedComponents" "The components of factory/x and their allowed edges." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
