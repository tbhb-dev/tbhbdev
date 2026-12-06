\* SPDX-License-Identifier: Apache-2.0
\* Copyright Tony Burns

---- MODULE IncidentReplay ----
EXTENDS Orchestrator

TierOneInit == Init /\ tier[head] = 1

\* Follow the success path for head CI and tier-one approval in each replay.
ApproveHead ==
    \/ (CIDone(head) /\ ciSeen'[head] = "pass")
    \/ DispatchReview("r1")
    \/ (ReviewDone /\ <<"r1", head>> \in reviewed')

EnqueueReplay == ApproveHead \/ Enqueue

\* The incident starts with an unresolved platform thread after approval.
\* The replay leaves findings FALSE, since the model only uses that flag
\* for blocking findings reported by ReviewDone.
ThreadsBlockEnqueue == ~queued

\* Select the ejection branch to supply the failed merge-group result.
QueueFailureReplay ==
    \/ EnqueueReplay
    \/ (QueueRun /\ ejected')
    \/ DispatchFix

QueueFailureRoutesToFix ==
    /\ ~merged
    /\ ((ejected /\ round = "none") => ENABLED DispatchFix)

\* Move main after each approval to exercise re-review on a new head.
RereviewReplay ==
    \/ ApproveHead
    \/ (Gate /\ MainMoves /\ ~conflict /\ conflict')
    \/ DispatchFix
    \/ (FixPush /\ tier'[head'] = 1)

ReviewBudgetHolds == Cardinality({h \in Heads : <<"r1", h>> \in reviewed}) <= 3
====
