package app

import "fixture/core"

type App struct{ store core.Store }

func Run(store core.Store) App { return App{store: store} }
