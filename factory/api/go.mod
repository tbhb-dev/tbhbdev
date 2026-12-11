module go.tbhb.dev/tbhbdev/factory/api

go 1.27

toolchain go1.27.5

require (
	github.com/spf13/cobra v1.10.2
	go.tbhb.dev/tbhbdev/factory/config v0.0.0
	go.tbhb.dev/tbhbdev/factory/support v0.0.0
)

require (
	github.com/inconshreveable/mousetrap v1.1.0 // indirect
	github.com/pelletier/go-toml/v2 v2.4.3 // indirect
	github.com/spf13/pflag v1.1.0 // indirect
)

replace go.tbhb.dev/tbhbdev/factory/config => ../config

replace go.tbhb.dev/tbhbdev/factory/support => ../support
