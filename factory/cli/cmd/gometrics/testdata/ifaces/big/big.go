// Package big has an interface with six methods.
package big

// Wide has too many methods.
type Wide interface {
	A()
	B()
	C()
	D()
	E()
	F()
}

type one struct{}

func (one) A() {}
func (one) B() {}
func (one) C() {}
func (one) D() {}
func (one) E() {}
func (one) F() {}

type two struct{ one }

// Use takes a wide interface.
func Use(w Wide) { w.A() }

// Both implement it.
var _, _ Wide = one{}, two{}
