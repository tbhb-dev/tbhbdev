// Package generated has an interface whose double is generated.
package generated

// Sender is used by Use.
type Sender interface{ Send(string) }

type mail struct{}

func (mail) Send(string) {}

// Use sends.
func Use(s Sender) { s.Send("a") }

// New returns the one implementation.
func New() Sender { return mail{} }
