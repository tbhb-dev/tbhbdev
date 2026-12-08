module example.test/app

go 1.27

require (
	example.test/direct v1.0.0
	example.test/lib v0.0.0
)

require example.test/indirect v1.0.0 // indirect

replace (
	example.test/direct => ../direct
	example.test/indirect => ../indirect
	example.test/lib => ../lib
)
