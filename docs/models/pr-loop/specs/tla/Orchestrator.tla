\* SPDX-License-Identifier: Apache-2.0
\* Copyright Tony Burns

------------------------------ MODULE Orchestrator ------------------------------
\* The orchestrator of the autonomous pull request loop, for one pull request.
\*
\* The model starts after the authoring round's first push: the PR is at head 1
\* and its CI run is pending. From there the orchestrator reacts to CI results,
\* dispatches review and fix rounds, enqueues the PR and watches it merge.
\*
\* What the model leaves out:
\*   - There is one PR, and main moves only a bounded number of times.
\*   - A fix round pushes once and addresses every open finding.
\*   - Tier-2 reviewers run one after the other. They cannot see each other
\*     either way.
\*   - The CI watch window is folded into asynchronous CI completion.
\*
\* The constants switch design choices on and off, so that each known weakness
\* can be seeded and the checker shown to find it.
EXTENDS Naturals, FiniteSets, TLC

CONSTANTS
    MaxHead,            \* The most heads the PR branch can reach.
    MaxMain,            \* The most times main moves during the PR.
    MaxFix,             \* The most fix rounds before the PR escalates.
    MaxLost,            \* The most rounds that end without a result.
    TierGatePerHead,    \* TRUE: the tier gate counts reviews of the current head.
                        \* FALSE: the gate trusts the platform's approval list.
    DismissOnBaseMerge, \* TRUE: merging main into the branch drops approvals.
    AckGoal,            \* TRUE: someone acknowledges each escalation.
    Reconcile,          \* TRUE: a sweep recovers CI results the orchestrator missed.
    BotChecksHead,      \* TRUE: the bot approves a head it has not approved yet.
                        \* FALSE: the bot approves unless the platform lists it.
    Watchdog            \* TRUE: an idle PR with nothing to do escalates.

Heads    == 1..MaxHead
Agents   == {"r1", "r2"}
Approver == Agents \union {"bot"}
Results  == {"pass", "fail"}

VARIABLES
    head,        \* The current head of the PR branch.
    mainV,       \* How many times main has moved.
    ci,          \* The real CI state per head: none, pending, pass or fail.
    ciSeen,      \* The CI state the orchestrator knows per head. It can miss events.
    conflict,    \* Whether the branch conflicts with main now.
    tier,        \* The review tier per head. It only ratchets up.
    approvals,   \* Who the platform lists as approving. A push can clear it.
    reviewed,    \* The truth: pairs of an approver and the head they approved.
    findings,    \* Whether blocking findings are open on the current head.
    round,       \* The active round: none, fix, or the reviewer running.
    base,        \* The head the active review round started from.
    queued,      \* Whether the PR sits in the merge queue.
    ejected,     \* Whether the queue ejected the PR.
    merged,      \* Whether the PR merged.
    mergedHead,  \* The head that merged, or 0.
    fixes,       \* Fix rounds dispatched so far.
    lost,        \* Rounds that ended without a result so far.
    escalated,   \* Whether the PR escalated to a human.
    acked        \* Whether the escalation was acknowledged.

vars == <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed, findings,
          round, base, queued, ejected, merged, mergedHead, fixes, lost,
          escalated, acked>>

TypeOK ==
    /\ head \in Heads
    /\ mainV \in 0..MaxMain
    /\ ci \in [Heads -> {"none", "pending", "pass", "fail"}]
    /\ ciSeen \in [Heads -> {"none", "pass", "fail"}]
    /\ tier \in [Heads -> 0..2]
    /\ approvals \subseteq Approver
    /\ reviewed \subseteq (Approver \X Heads)
    /\ round \in {"none", "fix"} \union Agents
    /\ fixes \in 0..MaxFix
    /\ lost \in 0..MaxLost

Init ==
    /\ head = 1
    /\ mainV = 0
    /\ ci = [h \in Heads |-> IF h = 1 THEN "pending" ELSE "none"]
    /\ ciSeen = [h \in Heads |-> "none"]
    /\ conflict = FALSE
    /\ \E t \in 0..2 : tier = [h \in Heads |-> IF h = 1 THEN t ELSE 0]
    /\ approvals = {}
    /\ reviewed = {}
    /\ findings = FALSE
    /\ round = "none"
    /\ base = 0
    /\ queued = FALSE
    /\ ejected = FALSE
    /\ merged = FALSE
    /\ mergedHead = 0
    /\ fixes = 0
    /\ lost = 0
    /\ escalated = FALSE
    /\ acked = FALSE

-------------------------------------------------------------------------------
\* Definitions the actions share

Done == merged \/ escalated

\* The approvals a tier asks for: the bot at tier 0, one reviewer at tier 1,
\* both reviewers at tier 2.
SatisfiedBy(S, t) ==
    CASE t = 0 -> "bot" \in S
      [] t = 1 -> S \cap Agents # {}
      [] OTHER -> Agents \subseteq S

ReviewedAt(h) == {a \in Approver : <<a, h>> \in reviewed}

\* Whether head h has the approvals its tier asks for, judged by the reviews
\* that really happened on h.
TruthOK(h) == SatisfiedBy(ReviewedAt(h), tier[h])

\* The tier gate as built. Per head, it counts reviews of the current head.
\* Otherwise it counts the platform's approval list.
Gate ==
    IF TierGatePerHead
        THEN TruthOK(head)
        ELSE SatisfiedBy(approvals, tier[head])

Green    == ciSeen[head] = "pass" /\ ~conflict
NeedsFix == ciSeen[head] = "fail" \/ conflict \/ findings \/ ejected
Idle     == ~Done /\ round = "none" /\ ~queued

-------------------------------------------------------------------------------
\* The environment: CI, main and the platform

\* CI finishes on head h. The orchestrator may never hear of it.
CIDone(h) ==
    /\ ci[h] = "pending"
    /\ \E res \in Results :
        /\ ci' = [ci EXCEPT ![h] = res]
        /\ \/ ciSeen' = [ciSeen EXCEPT ![h] = res]
           \/ UNCHANGED ciSeen
    /\ UNCHANGED <<head, mainV, conflict, tier, approvals, reviewed, findings,
                   round, base, queued, ejected, merged, mergedHead, fixes,
                   lost, escalated, acked>>

\* Main moves. The platform recomputes mergeability but does not rerun CI.
MainMoves ==
    /\ ~Done
    /\ mainV < MaxMain
    /\ mainV' = mainV + 1
    /\ conflict' \in {conflict, TRUE}
    /\ UNCHANGED <<head, ci, ciSeen, tier, approvals, reviewed, findings,
                   round, base, queued, ejected, merged, mergedHead, fixes,
                   lost, escalated, acked>>

\* The active round dies without reporting.
RoundLost ==
    /\ round # "none"
    /\ lost < MaxLost
    /\ round' = "none"
    /\ lost' = lost + 1
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, base, queued, ejected, merged, mergedHead, fixes,
                   escalated, acked>>

-------------------------------------------------------------------------------
\* The orchestrator and its rounds

\* The sweep that recovers a CI result the orchestrator never saw.
ReconcileStuck(h) ==
    /\ Reconcile
    /\ ci[h] \in Results
    /\ ciSeen[h] # ci[h]
    /\ ciSeen' = [ciSeen EXCEPT ![h] = ci[h]]
    /\ UNCHANGED <<head, mainV, ci, conflict, tier, approvals, reviewed,
                   findings, round, base, queued, ejected, merged, mergedHead,
                   fixes, lost, escalated, acked>>

\* Start a review round by agent r on the current head. Tier 1 uses r1 only.
DispatchReview(r) ==
    /\ Idle
    /\ Green
    /\ ~findings
    /\ tier[head] >= 1
    /\ <<r, head>> \notin reviewed
    /\ (tier[head] = 1 => r = "r1")
    /\ round' = r
    /\ base' = head
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, queued, ejected, merged, mergedHead, fixes, lost,
                   escalated, acked>>

\* The review round reports. It either approves or opens findings. If the head
\* moved while it ran, its output is dropped.
ReviewDone ==
    /\ round \in Agents
    /\ IF head = base
        THEN \/ /\ approvals' = approvals \union {round}
                /\ reviewed' = reviewed \union {<<round, head>>}
                /\ UNCHANGED findings
             \/ /\ findings' = TRUE
                /\ UNCHANGED <<approvals, reviewed>>
        ELSE UNCHANGED <<approvals, reviewed, findings>>
    /\ round' = "none"
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, base, queued,
                   ejected, merged, mergedHead, fixes, lost, escalated, acked>>

\* The bot approves a green tier-0 head.
AutoApprove ==
    /\ Idle
    /\ Green
    /\ tier[head] = 0
    /\ IF BotChecksHead
        THEN <<"bot", head>> \notin reviewed
        ELSE "bot" \notin approvals
    /\ approvals' = approvals \union {"bot"}
    /\ reviewed' = reviewed \union {<<"bot", head>>}
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, findings, round,
                   base, queued, ejected, merged, mergedHead, fixes, lost,
                   escalated, acked>>

\* Start a fix round for whatever needs fixing, while budget remains.
DispatchFix ==
    /\ Idle
    /\ NeedsFix
    /\ fixes < MaxFix
    /\ head < MaxHead
    /\ round' = "fix"
    /\ fixes' = fixes + 1
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, base, queued, ejected, merged, mergedHead, lost,
                   escalated, acked>>

\* The fix round pushes a new head. The tier may rise, never fall. A push
\* clears the approval list, except after a conflict fix when merging main
\* does not dismiss approvals.
FixPush ==
    /\ round = "fix"
    /\ head < MaxHead
    /\ head' = head + 1
    /\ \E t \in tier[head]..2 : tier' = [tier EXCEPT ![head + 1] = t]
    /\ ci' = [ci EXCEPT ![head + 1] = "pending"]
    /\ conflict' = FALSE
    /\ approvals' = IF conflict /\ ~DismissOnBaseMerge THEN approvals ELSE {}
    /\ findings' = FALSE
    /\ ejected' = FALSE
    /\ round' = "none"
    /\ UNCHANGED <<mainV, ciSeen, reviewed, base, queued, merged, mergedHead,
                   fixes, lost, escalated, acked>>

\* A PR that needs a fix but has no budget left goes to a human.
Escalate ==
    /\ Idle
    /\ NeedsFix
    /\ fixes >= MaxFix \/ head >= MaxHead
    /\ escalated' = TRUE
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, round, base, queued, ejected, merged, mergedHead,
                   fixes, lost, acked>>

\* Put a green, reviewed head into the merge queue.
Enqueue ==
    /\ Idle
    /\ Green
    /\ ~findings
    /\ ~ejected
    /\ Gate
    /\ queued' = TRUE
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, round, base, ejected, merged, mergedHead, fixes,
                   lost, escalated, acked>>

\* The queue either merges the PR or ejects it, because queue CI failed or the
\* branch conflicts at its position.
QueueRun ==
    /\ queued
    /\ \/ /\ ~conflict
          /\ merged' = TRUE
          /\ mergedHead' = head
          /\ queued' = FALSE
          /\ UNCHANGED ejected
       \/ /\ queued' = FALSE
          /\ ejected' = TRUE
          /\ UNCHANGED <<merged, mergedHead>>
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, round, base, fixes, lost, escalated, acked>>

\* An owner acknowledges the escalation.
Ack ==
    /\ AckGoal
    /\ escalated
    /\ ~acked
    /\ acked' = TRUE
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, round, base, queued, ejected, merged, mergedHead,
                   fixes, lost, escalated>>

\* Whether the orchestrator has any action left for the PR, apart from waiting
\* for main.
CanAct ==
    \/ \E h \in Heads : CIDone(h) \/ ReconcileStuck(h)
    \/ \E r \in Agents : DispatchReview(r)
    \/ AutoApprove
    \/ DispatchFix
    \/ Escalate
    \/ Enqueue

\* A PR that is idle and has no action available escalates. This generalizes
\* the sweep for stuck PRs.
WatchdogFires ==
    /\ Watchdog
    /\ Idle
    /\ ~ENABLED CanAct
    /\ escalated' = TRUE
    /\ UNCHANGED <<head, mainV, ci, ciSeen, conflict, tier, approvals, reviewed,
                   findings, round, base, queued, ejected, merged, mergedHead,
                   fixes, lost, acked>>

\* The steps the system takes on its own, which fairness applies to.
Progress ==
    \/ \E h \in Heads : CIDone(h) \/ ReconcileStuck(h)
    \/ \E r \in Agents : DispatchReview(r)
    \/ ReviewDone
    \/ AutoApprove
    \/ DispatchFix
    \/ FixPush
    \/ Escalate
    \/ Enqueue
    \/ QueueRun
    \/ Ack
    \/ WatchdogFires

Next == Progress \/ MainMoves \/ RoundLost

Spec == Init /\ [][Next]_vars /\ WF_vars(Progress)

-------------------------------------------------------------------------------
\* What the goal-function tree asks for

\* A merged head met its tier with reviews of that very head.
MergeSatisfiesTier == merged => TruthOK(mergedHead)

\* A merged head passed CI.
MergeWasGreen == merged => ci[mergedHead] = "pass"

\* Only green heads get reviewed.
ReviewOnlyOnGreen == \A e \in reviewed : ci[e[2]] = "pass"

\* One round at a time, and none while the PR is queued.
OneRoundAtATime == round # "none" => ~queued

\* Every PR ends merged or escalated.
Terminates == <>(merged \/ escalated)

\* Every escalation is acknowledged.
EscalationsAcknowledged == escalated ~> acked
===============================================================================
