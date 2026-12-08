// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package consumer

type five interface {
	A()
	B()
	C()
	D()
	E()
}

type Wide interface {
	five
	F()
}

type Request struct{}

type (
	Good      interface{ Send(Request) }
	Missing   interface{ Store(Request) }
	Generated interface{ Generate() }
	Either    interface{ Pick() }
)

type real struct{}

func (*real) Send(Request) {}
func (*real) Generate()    {}
func (*real) Pick()        {}

type other struct{}

func (other) Pick() {}
