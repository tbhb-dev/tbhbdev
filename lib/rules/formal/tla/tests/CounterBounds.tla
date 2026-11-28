\* SPDX-License-Identifier: Apache-2.0
\* Copyright Tony Burns

---- MODULE CounterBounds ----
EXTENDS Naturals

\* A counter value n lies within 0..max.
InBounds(n, max) == n <= max
====
