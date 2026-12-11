module go.tbhb.dev/tbhbdev/factory/db

go 1.27

toolchain go1.27.5

require (
	github.com/fergusstrange/embedded-postgres v1.34.0
	github.com/golang-migrate/migrate/v4 v4.20.1
	github.com/lib/pq v1.12.3
	github.com/spf13/cobra v1.10.2
	go.tbhb.dev/tbhbdev/factory/support v0.0.0
)

require (
	github.com/inconshreveable/mousetrap v1.1.0 // indirect
	github.com/spf13/pflag v1.1.0 // indirect
	github.com/xi2/xz v0.0.0-20171230120015-48954b6210f8 // indirect
)

replace go.tbhb.dev/tbhbdev/factory/support => ../support
