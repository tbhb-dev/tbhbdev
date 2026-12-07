package ok

type fakeStore struct{ values map[string]string }

func (f fakeStore) Get(key string) string { return f.values[key] }
func (f fakeStore) Put(key, value string) { f.values[key] = value }
