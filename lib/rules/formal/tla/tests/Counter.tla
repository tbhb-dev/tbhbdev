\* SPDX-License-Identifier: Apache-2.0
\* Copyright Tony Burns

---- MODULE Counter ----
\* A counter that climbs from 0 to Max and then stays there.
EXTENDS Naturals, CounterBounds

CONSTANT Max
VARIABLE count

vars == << count >>

Init == count = 0
Next == count' = IF count < Max THEN count + 1 ELSE count

\* With fairness the counter reaches Max; without it, it may stay at 0.
FairSpec == Init /\ [][Next]_vars /\ WF_vars(Next)
LooseSpec == Init /\ [][Next]_vars

Bounded == InBounds(count, Max)
BelowMax == count < Max
ReachesMax == <>(count = Max)
====
