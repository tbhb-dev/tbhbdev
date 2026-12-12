use vstd::prelude::*;

verus! {

pub open spec fn no_stuck_idle(
    tier: u8, ci_pending: bool, ci_pass: bool, ci_fail: bool,
    conflict: bool, findings: bool, ejected: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, app_bot: bool,
    reconcile: bool, bot_checks_head: bool, watchdog: bool,
) -> bool {
    let green = ci_pass && !conflict;
    let needs_fix = ci_fail || conflict || findings || ejected;
    let reconcile_en = reconcile && !ci_pending && !ci_pass && !ci_fail;
    let dispatch_r1 = green && !findings && tier >= 1 && !rev_r1;
    let dispatch_r2 = green && !findings && tier == 2 && !rev_r2;
    let auto_approve = green && tier == 0 && (if bot_checks_head { !rev_bot } else { !app_bot });
    let gate = if tier == 0 { rev_bot } else if tier == 1 { rev_r1 || rev_r2 } else { rev_r1 && rev_r2 };
    let enqueue = green && !findings && !ejected && gate;
    ci_pending || reconcile_en || dispatch_r1 || dispatch_r2 || auto_approve || needs_fix || enqueue || watchdog
}

proof fn check_design(
    tier: u8, ci_pending: bool, ci_pass: bool, ci_fail: bool,
    conflict: bool, findings: bool, ejected: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, app_bot: bool,
)
    requires tier <= 2, !(ci_pass && ci_fail),
    ensures no_stuck_idle(tier, ci_pending, ci_pass, ci_fail, conflict, findings, ejected, rev_bot, rev_r1, rev_r2, app_bot, true, true, true),
{}

proof fn check_bot_bug(
    tier: u8, ci_pending: bool, ci_pass: bool, ci_fail: bool,
    conflict: bool, findings: bool, ejected: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, app_bot: bool,
)
    requires tier <= 2, !(ci_pass && ci_fail),
    ensures no_stuck_idle(tier, ci_pending, ci_pass, ci_fail, conflict, findings, ejected, rev_bot, rev_r1, rev_r2, app_bot, true, false, false),
{}

proof fn check_bot_bug_watchdog(
    tier: u8, ci_pending: bool, ci_pass: bool, ci_fail: bool,
    conflict: bool, findings: bool, ejected: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, app_bot: bool,
)
    requires tier <= 2, !(ci_pass && ci_fail),
    ensures no_stuck_idle(tier, ci_pending, ci_pass, ci_fail, conflict, findings, ejected, rev_bot, rev_r1, rev_r2, app_bot, true, false, true),
{}

proof fn check_no_reconcile(
    tier: u8, ci_pending: bool, ci_pass: bool, ci_fail: bool,
    conflict: bool, findings: bool, ejected: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, app_bot: bool,
)
    requires tier <= 2, !(ci_pass && ci_fail),
    ensures no_stuck_idle(tier, ci_pending, ci_pass, ci_fail, conflict, findings, ejected, rev_bot, rev_r1, rev_r2, app_bot, false, true, false),
{}

} // verus!
fn main() {}
