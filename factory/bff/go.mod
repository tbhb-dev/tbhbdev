module go.tbhb.dev/tbhbdev/factory/bff

go 1.27

toolchain go1.27.5

require (
	github.com/tbhb-dev/tbhbdev/factory/auth v0.0.0
	go.tbhb.dev/tbhbdev/factory/api-clients/go v0.0.0
)

require (
	github.com/google/go-github/v93 v93.0.0 // indirect
	github.com/google/go-querystring v1.2.0 // indirect
)

replace go.tbhb.dev/tbhbdev/factory/api-clients/go => ../api-clients/go

replace github.com/tbhb-dev/tbhbdev/factory/auth => ../auth
