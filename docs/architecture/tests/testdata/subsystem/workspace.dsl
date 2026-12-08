workspace extends "../../../workspace.dsl" {
    name "Example subsystem"
    description "A subsystem that extends the repository workspace."
    model {
        subsystem = softwareSystem "Example subsystem" "Provides an example subsystem."
        contributor -> subsystem "Uses the subsystem" "HTTPS"
    }
    views {
        systemContext subsystem "context" "Example subsystem context." {
            include *
            autoLayout lr
        }
    }
    configuration {
        scope softwaresystem
    }
}
