// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

include "pr_workflow.dfy"

// Tests the 6 seeded configurations from docs/models/pr-loop/specs/tla/*.cfg.
module SeededBugs {
  import opened PrWorkflow

  // 1. platform_gate: TierGatePerHead=false, DismissOnBaseMerge=false
  // Expected: FAILS MergeSatisfiesTier (stale approval lets head merge unreviewed).
  method CheckPlatformGate(c: Config, s: State) returns (s': State)
    requires !c.tierGatePerHead && !c.dismissOnBaseMerge
    requires StateOK(c, s)
    requires CanEnqueue(c, s) && CiOf(s.ci, s.head) == CiPass
    ensures StateOK(c, s')
  {
    var q := s.(queued := true);
    s' := q.(merged := true, mergedHead := q.head, queued := false);
  }

  // 2. platform_gate_dismiss: TierGatePerHead=false, DismissOnBaseMerge=true
  // Expected: HOLDS.
  method CheckPlatformGateDismiss(c: Config, s: State) returns (s': State)
    requires !c.tierGatePerHead && c.dismissOnBaseMerge
    requires StateOK(c, s)
    requires CanEnqueue(c, s) && CiOf(s.ci, s.head) == CiPass
    ensures StateOK(c, s')
  {
    s' := StepEnqueueAndMerge(c, s);
  }

  // 3. bot_bug: BotChecksHead=false, Watchdog=false
  // Expected: FAILS ProgressInvariant (deadlock on green tier-0 head with stale bot approval).
  lemma CheckBotBug(c: Config, s: State)
    requires c.tierGatePerHead && c.ackGoal && c.reconcile && !c.botChecksHead && !c.watchdog
    requires StateOK(c, s)
    ensures ProgressInvariant(c, s)
  {}

  // 4. bot_bug_watchdog: BotChecksHead=false, Watchdog=true
  // Expected: HOLDS (watchdog escalates the stuck PR).
  lemma CheckBotBugWatchdog(c: Config, s: State)
    requires c.tierGatePerHead && c.ackGoal && c.reconcile && !c.botChecksHead && c.watchdog
    requires StateOK(c, s)
    ensures ProgressInvariant(c, s)
  {}

  // 5. no_reconcile: Reconcile=false, Watchdog=false
  // Expected: FAILS ProgressInvariant (missed CI event stalls PR).
  lemma CheckNoReconcile(c: Config, s: State)
    requires c.tierGatePerHead && c.ackGoal && !c.reconcile && c.botChecksHead && !c.watchdog
    requires StateOK(c, s)
    ensures ProgressInvariant(c, s)
  {}

  // 6. no_ack: AckGoal=false, Watchdog=false
  // Expected: FAILS AckInvariant (escalation cannot be acknowledged).
  lemma CheckNoAck(c: Config, s: State)
    requires c.tierGatePerHead && !c.ackGoal && c.reconcile && c.botChecksHead && !c.watchdog
    requires StateOK(c, s)
    ensures AckInvariant(c, s)
  {}
}
