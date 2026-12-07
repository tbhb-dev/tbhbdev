package core

type Store interface{ Get() string }

type Memory struct{}

func (Memory) Get() string { return "" }
