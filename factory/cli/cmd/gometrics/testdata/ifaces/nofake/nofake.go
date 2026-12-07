// Package nofake has an interface with one implementation and no double.
package nofake

// Reader is read by Use.
type Reader interface{ Read() string }

type file struct{}

func (file) Read() string { return "" }

// Use reads.
func Use(r Reader) string { return r.Read() }

// New returns the one implementation.
func New() Reader { return file{} }
