// Package ok has an interface with one implementation and a hand fake.
package ok

// Store is read by Use.
type Store interface {
	Get(key string) string
	Put(key, value string)
}

type disk struct{}

func (disk) Get(string) string  { return "" }
func (disk) Put(string, string) {}

// Use reads from a store.
func Use(s Store) string { return s.Get("a") }

// New returns the one implementation.
func New() Store { return disk{} }
