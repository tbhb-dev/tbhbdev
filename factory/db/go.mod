module go.tbhb.dev/tbhbdev/factory/db

go 1.27

toolchain go1.27.5

require (
	github.com/fergusstrange/embedded-postgres/v2 v2.0.1
	github.com/golang-migrate/migrate/v4 v4.20.1
	github.com/lib/pq v1.12.3
	github.com/rogpeppe/go-internal v1.16.0
	github.com/spf13/cobra v1.10.2
	go.tbhb.dev/tbhbdev/factory/support v0.0.0
)

require (
	github.com/inconshreveable/mousetrap v1.1.0 // indirect
	github.com/spf13/pflag v1.1.0 // indirect
	golang.org/x/sys v0.50.0 // indirect
	golang.org/x/tools v0.52.0 // indirect
)

replace go.tbhb.dev/tbhbdev/factory/support => ../support
