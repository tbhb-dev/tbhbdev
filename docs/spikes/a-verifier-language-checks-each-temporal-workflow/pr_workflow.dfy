// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Dafny specification of the PR orchestrator workflow, mirroring
// docs/models/pr-loop/specs/tla/Orchestrator.tla.
module PrWorkflow {
  datatype CiState = CiNone | CiPending | CiPass | CiFail
  datatype Approver = Bot | R1 | R2
  datatype Round = NoRound | FixRound | ReviewRound(r: Approver)

  datatype Config = Config(
    tierGatePerHead: bool,
    dismissOnBaseMerge: bool,
    ackGoal: bool,
    reconcile: bool,
    botChecksHead: bool,
    watchdog: bool,
    maxFix: nat
  )

  datatype State = State(
    head: nat,
    ci: map<nat, CiState>,
    ciSeen: map<nat, CiState>,
    conflict: bool,
    tier: map<nat, nat>,
    approvals: set<Approver>,
    reviewed: set<(Approver, nat)>,
    findings: bool,
    round: Round,
    base: nat,
    queued: bool,
    ejected: bool,
    merged: bool,
    mergedHead: nat,
    fixes: nat,
    escalated: bool,
    acked: bool
  )

  predicate Done(s: State) {
    s.merged || s.escalated
  }

  function CiOf(m: map<nat, CiState>, h: nat): CiState {
    if h in m then m[h] else CiNone
  }

  function TierOf(m: map<nat, nat>, h: nat): nat {
    if h in m then m[h] else 0
  }

  predicate SatisfiedBy(s: set<Approver>, t: nat) {
    if t == 0 then Bot in s
    else if t == 1 then R1 in s || R2 in s
    else R1 in s && R2 in s
  }

  function ReviewedAt(reviewed: set<(Approver, nat)>, h: nat): set<Approver> {
    set a | a in {Bot, R1, R2} && (a, h) in reviewed
  }

  predicate TruthOK(s: State, h: nat) {
    SatisfiedBy(ReviewedAt(s.reviewed, h), TierOf(s.tier, h))
  }

  predicate Gate(c: Config, s: State) {
    if c.tierGatePerHead then TruthOK(s, s.head)
    else SatisfiedBy(s.approvals, TierOf(s.tier, s.head))
  }

  predicate Green(s: State) {
    CiOf(s.ciSeen, s.head) == CiPass && !s.conflict
  }

  predicate NeedsFix(s: State) {
    CiOf(s.ciSeen, s.head) == CiFail || s.conflict || s.findings || s.ejected
  }

  predicate Idle(s: State) {
    !Done(s) && s.round == NoRound && !s.queued
  }

  // Safety invariants from Orchestrator.tla
  ghost predicate MergeSatisfiesTier(s: State) {
    s.merged ==> TruthOK(s, s.mergedHead)
  }

  ghost predicate MergeWasGreen(s: State) {
    s.merged ==> CiOf(s.ci, s.mergedHead) == CiPass
  }

  ghost predicate ReviewOnlyOnGreen(s: State) {
    forall e :: e in s.reviewed ==> CiOf(s.ci, e.1) == CiPass
  }

  ghost predicate OneRoundAtATime(s: State) {
    s.round != NoRound ==> !s.queued
  }

  // Inductive state invariant linking ciSeen to ci and approvals to reviewed.
  ghost predicate StateOK(c: Config, s: State) {
    s.head >= 1 &&
    (forall h :: h > s.head ==> CiOf(s.ci, h) == CiNone && CiOf(s.ciSeen, h) == CiNone) &&
    (forall h :: CiOf(s.ciSeen, h) != CiNone ==> CiOf(s.ciSeen, h) == CiOf(s.ci, h)) &&
    (forall e :: e in s.reviewed ==> e.1 <= s.head && TierOf(s.tier, e.1) <= 2) &&
    TierOf(s.tier, s.head) <= 2 &&
    (s.merged ==> s.mergedHead == s.head && !s.queued) &&
    (c.dismissOnBaseMerge ==> forall a :: a in s.approvals ==> (a, s.head) in s.reviewed) &&
    MergeSatisfiesTier(s) &&
    MergeWasGreen(s) &&
    ReviewOnlyOnGreen(s) &&
    OneRoundAtATime(s)
  }

  // Enabledness of progress actions (for deadlock/stall checks)
  predicate CanAutoApprove(c: Config, s: State) {
    Idle(s) && Green(s) && TierOf(s.tier, s.head) == 0 &&
    (if c.botChecksHead then (Bot, s.head) !in s.reviewed else Bot !in s.approvals)
  }

  predicate CanEnqueue(c: Config, s: State) {
    Idle(s) && Green(s) && !s.findings && !s.ejected && Gate(c, s)
  }

  predicate CanDispatchReview(s: State, r: Approver) {
    (r == R1 || r == R2) &&
    Idle(s) && Green(s) && !s.findings && TierOf(s.tier, s.head) >= 1 &&
    (r, s.head) !in s.reviewed && (TierOf(s.tier, s.head) == 1 ==> r == R1)
  }

  predicate CanDispatchFix(c: Config, s: State) {
    Idle(s) && NeedsFix(s) && s.fixes < c.maxFix
  }

  predicate CanEscalate(c: Config, s: State) {
    Idle(s) && NeedsFix(s) && s.fixes >= c.maxFix
  }

  predicate CanReconcile(c: Config, s: State) {
    c.reconcile &&
    (CiOf(s.ci, s.head) == CiPass || CiOf(s.ci, s.head) == CiFail) &&
    CiOf(s.ciSeen, s.head) != CiOf(s.ci, s.head)
  }

  predicate CanAct(c: Config, s: State) {
    CiOf(s.ci, s.head) == CiPending ||
    CanReconcile(c, s) ||
    CanDispatchReview(s, R1) || CanDispatchReview(s, R2) ||
    CanAutoApprove(c, s) ||
    CanDispatchFix(c, s) ||
    CanEscalate(c, s) ||
    CanEnqueue(c, s)
  }

  ghost predicate ProgressInvariant(c: Config, s: State) {
    !Done(s) ==> (
      CanAct(c, s) ||
      s.round != NoRound ||
      s.queued ||
      c.watchdog
    )
  }

  ghost predicate AckInvariant(c: Config, s: State) {
    s.escalated && !s.acked ==> c.ackGoal
  }

  // Deterministic orchestrator decision function (for Go/Temporal adapter)
  datatype Action =
    | ActReconcile
    | ActAutoApprove
    | ActDispatchReview(r: Approver)
    | ActEnqueue
    | ActDispatchFix
    | ActEscalate
    | ActWatchdog
    | ActWait

  function DecideNextAction(c: Config, s: State): Action {
    if Done(s) then ActWait
    else if CanReconcile(c, s) then ActReconcile
    else if CanAutoApprove(c, s) then ActAutoApprove
    else if CanDispatchReview(s, R1) then ActDispatchReview(R1)
    else if CanDispatchReview(s, R2) then ActDispatchReview(R2)
    else if CanEnqueue(c, s) then ActEnqueue
    else if CanDispatchFix(c, s) then ActDispatchFix
    else if CanEscalate(c, s) then ActEscalate
    else if c.watchdog && Idle(s) && !CanAct(c, s) then ActWatchdog
    else ActWait
  }

  method StepAutoApprove(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires CanAutoApprove(c, s)
    requires CiOf(s.ci, s.head) == CiPass
    ensures StateOK(c, s')
  {
    s' := s.(
      approvals := s.approvals + {Bot},
      reviewed := s.reviewed + {(Bot, s.head)}
    );
  }

  method StepEnqueueAndMerge(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires CanEnqueue(c, s)
    requires CiOf(s.ci, s.head) == CiPass
    requires c.tierGatePerHead || c.dismissOnBaseMerge
    ensures StateOK(c, s')
    ensures s'.merged
  {
    var q := s.(queued := true);
    s' := q.(merged := true, mergedHead := q.head, queued := false);
  }

  method StepFixPush(c: Config, s: State, newTier: nat) returns (s': State)
    requires StateOK(c, s)
    requires !Done(s)
    requires s.round == FixRound
    requires TierOf(s.tier, s.head) <= newTier <= 2
    ensures StateOK(c, s')
  {
    var h' := s.head + 1;
    var nextApprovals := if s.conflict && !c.dismissOnBaseMerge then s.approvals else {};
    s' := s.(
      head := h',
      tier := s.tier[h' := newTier],
      ci := s.ci[h' := CiPending],
      conflict := false,
      approvals := nextApprovals,
      findings := false,
      ejected := false,
      round := NoRound
    );
    forall h: nat | h > h'
      ensures CiOf(s'.ci, h) == CiNone && CiOf(s'.ciSeen, h) == CiNone
    {
      assert h > s.head && h != h';
      assert CiOf(s.ci, h) == CiNone;
      assert CiOf(s.ciSeen, h) == CiNone;
    }
  }

  method StepReconcile(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires CanReconcile(c, s)
    ensures StateOK(c, s')
  {
    s' := s.(ciSeen := s.ciSeen[s.head := CiOf(s.ci, s.head)]);
  }

  method StepDispatchReview(c: Config, s: State, r: Approver) returns (s': State)
    requires StateOK(c, s)
    requires CanDispatchReview(s, r)
    ensures StateOK(c, s')
  {
    s' := s.(round := ReviewRound(r), base := s.head);
  }

  method StepReviewDone(c: Config, s: State, approved: bool) returns (s': State)
    requires StateOK(c, s)
    requires s.round.ReviewRound?
    requires s.head == s.base ==> CiOf(s.ci, s.head) == CiPass
    requires TierOf(s.tier, s.base) <= 2
    ensures StateOK(c, s')
  {
    var r := s.round.r;
    if s.head == s.base {
      if approved {
        s' := s.(
          approvals := s.approvals + {r},
          reviewed := s.reviewed + {(r, s.head)},
          round := NoRound
        );
      } else {
        s' := s.(findings := true, round := NoRound);
      }
    } else {
      s' := s.(round := NoRound);
    }
  }

  method StepDispatchFix(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires CanDispatchFix(c, s)
    ensures StateOK(c, s')
  {
    s' := s.(round := FixRound, fixes := s.fixes + 1);
  }

  method StepEscalate(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires CanEscalate(c, s)
    ensures StateOK(c, s')
  {
    s' := s.(escalated := true);
  }

  method StepWatchdog(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires c.watchdog && Idle(s) && !CanAct(c, s)
    ensures StateOK(c, s')
  {
    s' := s.(escalated := true);
  }

  method StepAck(c: Config, s: State) returns (s': State)
    requires StateOK(c, s)
    requires c.ackGoal && s.escalated && !s.acked
    ensures StateOK(c, s')
  {
    s' := s.(acked := true);
  }

  // Verification of design configuration
  lemma DesignAlwaysHasProgress(c: Config, s: State)
    requires c.tierGatePerHead && c.ackGoal && c.reconcile && c.botChecksHead && c.watchdog
    ensures ProgressInvariant(c, s)
  {}
}
