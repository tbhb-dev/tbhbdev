module go.tbhb.dev/tbhbdev/factory/cli

go 1.27

toolchain go1.27.5

require (
	github.com/google/go-github/v93 v93.0.0
	github.com/rogpeppe/go-internal v1.16.0
	github.com/spf13/cobra v1.10.2
	go.tbhb.dev/tbhbdev/factory/content v0.0.0
	go.tbhb.dev/tbhbdev/factory/support v0.1.6
	golang.org/x/tools v0.53.0
	pgregory.net/rapid v1.3.0
)

require (
	github.com/google/go-querystring v1.2.0 // indirect
	github.com/inconshreveable/mousetrap v1.1.0 // indirect
	github.com/spf13/pflag v1.1.0 // indirect
	golang.org/x/mod v0.43.0 // indirect
	golang.org/x/sync v0.25.0 // indirect
	golang.org/x/sys v0.50.0 // indirect
)

replace go.tbhb.dev/tbhbdev/factory/content => ../content

replace go.tbhb.dev/tbhbdev/factory/support => ../support
