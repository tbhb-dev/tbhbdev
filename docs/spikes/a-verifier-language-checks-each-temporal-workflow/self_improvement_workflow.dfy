// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Dafny specification of the self-improvement Temporal workflow
// (domain of docs/models/loop-self-improvement/).
module SelfImprovementWorkflow {
  datatype Phase = Observing | Proposed | Verifying | Applied | Escalated

  datatype State = State(
    phase: Phase,
    attempts: nat,
    maxAttempts: nat,
    verified: bool,
    appliedCount: nat
  )

  datatype Command = CmdPropose | CmdVerify | CmdApply | CmdRetry | CmdEscalate | CmdDone

  predicate Terminal(s: State) {
    s.phase == Applied || s.phase == Escalated
  }

  ghost predicate Valid(s: State) {
    s.attempts <= s.maxAttempts &&
    s.appliedCount <= 1 &&
    (s.phase == Applied ==> s.verified && s.appliedCount == 1) &&
    (s.phase != Applied ==> s.appliedCount == 0)
  }

  function DecideCommand(s: State): Command {
    if Terminal(s) then CmdDone
    else if s.phase == Observing then
      if s.attempts < s.maxAttempts then CmdPropose else CmdEscalate
    else if s.phase == Proposed then CmdVerify
    else if s.phase == Verifying then
      if s.verified then CmdApply
      else if s.attempts + 1 < s.maxAttempts then CmdRetry
      else CmdEscalate
    else CmdDone
  }

  method StepPropose(s: State) returns (s': State)
    requires Valid(s) && s.phase == Observing && s.attempts < s.maxAttempts
    ensures Valid(s') && s'.phase == Proposed && s'.attempts == s.attempts && s'.maxAttempts == s.maxAttempts
  {
    s' := s.(phase := Proposed, verified := false);
  }

  method StepVerify(s: State, passed: bool) returns (s': State)
    requires Valid(s) && s.phase == Proposed
    ensures Valid(s') && s'.phase == Verifying && s'.verified == passed && s'.attempts == s.attempts && s'.maxAttempts == s.maxAttempts
  {
    s' := s.(phase := Verifying, verified := passed);
  }

  method StepApply(s: State) returns (s': State)
    requires Valid(s) && s.phase == Verifying && s.verified
    ensures Valid(s') && s'.phase == Applied && s'.appliedCount == 1 && s'.attempts == s.attempts && s'.maxAttempts == s.maxAttempts
  {
    s' := s.(phase := Applied, appliedCount := s.appliedCount + 1);
  }

  method StepRetryOrEscalate(s: State) returns (s': State)
    requires Valid(s) && s.phase == Verifying && !s.verified
    ensures Valid(s') && (s'.phase == Observing || s'.phase == Escalated) && s'.maxAttempts == s.maxAttempts
    ensures s'.phase == Observing ==> s'.attempts == s.attempts + 1
    ensures s'.phase == Escalated ==> s'.attempts == s.attempts
  {
    if s.attempts + 1 < s.maxAttempts {
      s' := s.(phase := Observing, attempts := s.attempts + 1);
    } else {
      s' := s.(phase := Escalated);
    }
  }

  function PhaseRank(p: Phase): nat {
    match p
    case Observing => 3
    case Proposed => 2
    case Verifying => 1
    case Applied => 0
    case Escalated => 0
  }

  // Proves bounded termination of the workflow loop.
  method RunBounded(init: State, results: seq<bool>) returns (final: State)
    requires Valid(init) && init.phase == Observing && init.attempts == 0
    requires |results| >= init.maxAttempts + 1
    ensures Valid(final) && Terminal(final)
  {
    var s := init;
    var i := 0;
    while !Terminal(s)
      invariant Valid(s)
      invariant s.maxAttempts == init.maxAttempts
      invariant !Terminal(s) ==> i == s.attempts + (if s.phase == Verifying then 1 else 0)
      invariant i <= s.maxAttempts + 1
      invariant s.phase == Proposed ==> s.attempts < s.maxAttempts
      decreases s.maxAttempts - s.attempts, PhaseRank(s.phase)
    {
      if s.phase == Observing {
        if s.attempts < s.maxAttempts {
          s := StepPropose(s);
        } else {
          s := s.(phase := Escalated);
        }
      } else if s.phase == Proposed {
        s := StepVerify(s, results[i]);
        i := i + 1;
      } else if s.phase == Verifying {
        if s.verified {
          s := StepApply(s);
        } else {
          s := StepRetryOrEscalate(s);
        }
      }
    }
    final := s;
  }
}
