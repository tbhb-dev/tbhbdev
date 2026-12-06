// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// A counter that is either at its lower or its upper bound.
abstract sig Bound {}
one sig Low, High extends Bound {}

sig Counter {
  at: one Bound
}

// Every counter has a bound: no counterexample exists.
assert EveryCounterBounded {
  all c: Counter | some c.at
}

// A counter can sit at the upper bound: a counterexample exists.
assert NeverHigh {
  all c: Counter | c.at != High
}

check EveryCounterBounded for 3
check NeverHigh for 3
run CounterAtHigh {
  some c: Counter | c.at = High
} for 3
