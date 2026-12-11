module go.tbhb.dev/tbhbdev/factory/bff

go 1.27

toolchain go1.27.5

require (
	github.com/tbhb-dev/tbhbdev/factory/auth v0.0.0
	go.tbhb.dev/tbhbdev/factory/api-clients/go v0.0.0
)

replace go.tbhb.dev/tbhbdev/factory/api-clients/go => ../api-clients/go
replace github.com/tbhb-dev/tbhbdev/factory/auth => ../auth
