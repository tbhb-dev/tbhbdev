workspace extends "../factory/workspace.dsl" {
    name "web"
    description "The browser app of the factory and the components it builds on."

    model {
        web = softwareSystem "Web app" "The planned browser app that shows contributors the state of the factory. No code exists yet." "Planned"
        api = softwareSystem "Factory API" "The HTTP API of the factory. It serves the version, liveness, and readiness endpoints today." "factory/api"
        session = softwareSystem "Session library" "Seals and opens the host-only session cookie." "factory/auth"
        tokens = softwareSystem "Design tokens" "Colors, type, and spacing from the shared design system." "lib/design"

        contributor -> web "Opens in a browser" "HTTPS"
        web -> api "Reads factory state" "HTTPS, OpenAPI"
        web -> session "Seals and opens sessions with" "Go import"
        web -> tokens "Styles pages with" "CSS and JavaScript packages"
    }

    views {
        systemContext web "Context" "The web app, its contributor, and the factory API." {
            include contributor web api
            autoLayout lr
        }

        systemLandscape "Components" "The web app and the components it builds on." {
            include *
            autoLayout lr
        }
    }

    configuration {
        scope softwaresystem
    }
}
