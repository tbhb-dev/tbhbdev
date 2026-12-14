workspace extends "../../../factory/docs/architecture/factory/workspace.dsl" {
    name "web"
    description "The web app of the factory: the one service that answers the root of the factory domain."

    model {
        web = softwareSystem "Web app" "Planned. Serves the pages that contributors open in a browser." {
            !docs .
            !adrs decisions
            server = container "Web server" "One HTTP service on port 3000. It answers every path that no other service claims." "HTTP service" {
                pages = component "Page renderer" "Planned. Builds each page from data that the factory API returns." "Server code"
                sessionGate = component "Session gate" "Planned. Opens the session cookie and sends a visitor without a valid session to sign-in." "factory/auth/session"
                apiClient = component "API client" "Planned. Calls the factory API with the visitor's session and returns typed results." "Generated client"
            }
        }

        proxy = softwareSystem "Traefik" "Terminates TLS and routes each request by host and path prefix." "External"
        api = softwareSystem "Factory API" "Serves the version, liveness, and readiness endpoints under /api." "External"
        auth = softwareSystem "Auth service" "Handles sign-in under /auth and seals the session cookie." "External"

        contributor -> web "Opens pages" "HTTPS"
        proxy -> pages "Forwards every other path" "HTTP"
        proxy -> api "Forwards /api" "HTTP"
        proxy -> auth "Forwards /auth" "HTTP"
        pages -> sessionGate "Asks who the visitor is" "Function call"
        pages -> apiClient "Asks for page data" "Function call"
        sessionGate -> auth "Redirects to sign-in" "HTTP"
        apiClient -> api "Calls with the session cookie" "HTTP"
    }

    views {
        systemContext web "WebContext" "The web app, the contributor, and the services around it." {
            include *
            autoLayout lr
        }

        container web "WebContainers" "The web server and its neighbors." {
            include *
            autoLayout lr
        }

        component server "WebComponents" "The planned components of the web server." {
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
