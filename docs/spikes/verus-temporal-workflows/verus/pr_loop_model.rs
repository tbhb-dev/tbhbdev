use vstd::prelude::*;

verus! {

#[derive(PartialEq, Eq, Clone, Copy)]
pub enum CiState { None, Pending, Pass, Fail }

#[derive(PartialEq, Eq, Clone, Copy)]
pub enum Round { None, Fix, R1, R2 }

pub struct Config {
    pub max_head: u8,
    pub max_fix: u8,
    pub tier_gate_per_head: bool,
    pub dismiss_on_base_merge: bool,
    pub ack_goal: bool,
    pub reconcile: bool,
    pub bot_checks_head: bool,
    pub watchdog: bool,
}

impl Config {
    pub open spec fn valid(&self) -> bool {
        1 <= self.max_head <= 4 && self.max_fix <= 3
            && (self.tier_gate_per_head || self.dismiss_on_base_merge)
    }
}

pub struct PrState {
    pub head: u8,
    pub ci: [CiState; 5],
    pub ci_seen: [CiState; 5],
    pub conflict: bool,
    pub tier: [u8; 5],
    pub app_bot: bool,
    pub app_r1: bool,
    pub app_r2: bool,
    pub rev_bot: [bool; 5],
    pub rev_r1: [bool; 5],
    pub rev_r2: [bool; 5],
    pub findings: bool,
    pub round: Round,
    pub base: u8,
    pub queued: bool,
    pub ejected: bool,
    pub merged: bool,
    pub merged_head: u8,
    pub fixes: u8,
    pub escalated: bool,
    pub acked: bool,
}

impl PrState {
    pub open spec fn type_ok(&self, cfg: Config) -> bool {
        cfg.valid() && 1 <= self.head <= cfg.max_head && self.fixes <= cfg.max_fix
            && self.tier[self.head as int] <= 2
            && (self.merged ==> (1 <= self.merged_head <= cfg.max_head))
            && ((self.round == Round::R1 || self.round == Round::R2) ==> (1 <= self.base <= self.head))
            && self.ci[self.head as int] != CiState::None
            && self.ci_seen[self.head as int] != CiState::Pending
            && (forall|h: int| (self.head as int) < h <= 4 ==> (
                self.ci[h] == CiState::None && self.ci_seen[h] == CiState::None
                && !self.rev_bot[h] && !self.rev_r1[h] && !self.rev_r2[h]
            ))
    }

    pub open spec fn truth_ok(&self, h: int) -> bool recommends 1 <= h <= 4 {
        let t = self.tier[h];
        if t == 0 { self.rev_bot[h] }
        else if t == 1 { self.rev_r1[h] || self.rev_r2[h] }
        else { self.rev_r1[h] && self.rev_r2[h] }
    }

    pub open spec fn platform_ok(&self) -> bool {
        let t = self.tier[self.head as int];
        if t == 0 { self.app_bot }
        else if t == 1 { self.app_r1 || self.app_r2 }
        else { self.app_r1 && self.app_r2 }
    }

    pub open spec fn gate(&self, cfg: Config) -> bool recommends self.type_ok(cfg) {
        if cfg.tier_gate_per_head { self.truth_ok(self.head as int) } else { self.platform_ok() }
    }

    pub open spec fn done(&self) -> bool { self.merged || self.escalated }
    pub open spec fn green(&self) -> bool recommends 1 <= self.head <= 4 {
        self.ci_seen[self.head as int] == CiState::Pass && !self.conflict
    }
    pub open spec fn needs_fix(&self) -> bool recommends 1 <= self.head <= 4 {
        self.ci_seen[self.head as int] == CiState::Fail || self.conflict || self.findings || self.ejected
    }
    pub open spec fn idle(&self) -> bool { !self.done() && self.round == Round::None && !self.queued }

    pub open spec fn merge_satisfies_tier(&self) -> bool {
        self.merged ==> (1 <= self.merged_head <= 4 && self.truth_ok(self.merged_head as int))
    }
    pub open spec fn merge_was_green(&self) -> bool {
        self.merged ==> (1 <= self.merged_head <= 4 && self.ci[self.merged_head as int] == CiState::Pass)
    }
    pub open spec fn review_only_on_green(&self) -> bool {
        forall|h: int| 1 <= h <= 4 ==> ((self.rev_bot[h] || self.rev_r1[h] || self.rev_r2[h]) ==> self.ci[h] == CiState::Pass)
    }
    pub open spec fn one_round_at_a_time(&self) -> bool { self.round != Round::None ==> !self.queued }

    pub open spec fn safety_inv(&self, cfg: Config) -> bool {
        self.type_ok(cfg) && self.merge_satisfies_tier() && self.merge_was_green()
            && self.review_only_on_green() && self.one_round_at_a_time()
            && (forall|h: int| 1 <= h <= 4 ==> (
                (self.ci_seen[h] == CiState::Pass ==> self.ci[h] == CiState::Pass)
                && (self.ci_seen[h] == CiState::Fail ==> self.ci[h] == CiState::Fail)
            ))
            && (self.queued ==> (!self.done() && self.truth_ok(self.head as int) && self.ci[self.head as int] == CiState::Pass))
            && ((!cfg.tier_gate_per_head && cfg.dismiss_on_base_merge) ==> (
                (self.app_bot ==> self.rev_bot[self.head as int])
                && (self.app_r1 ==> self.rev_r1[self.head as int])
                && (self.app_r2 ==> self.rev_r2[self.head as int])
            ))
    }
}

pub fn init(cfg: &Config, initial_tier: u8) -> (s: PrState)
    requires cfg.valid(), initial_tier <= 2,
    ensures s.safety_inv(*cfg),
{
    PrState {
        head: 1, ci: [CiState::None, CiState::Pending, CiState::None, CiState::None, CiState::None],
        ci_seen: [CiState::None; 5], conflict: false, tier: [0, initial_tier, 0, 0, 0],
        app_bot: false, app_r1: false, app_r2: false,
        rev_bot: [false; 5], rev_r1: [false; 5], rev_r2: [false; 5],
        findings: false, round: Round::None, base: 0, queued: false, ejected: false,
        merged: false, merged_head: 0, fixes: 0, escalated: false, acked: false,
    }
}

pub fn ci_done(s: &mut PrState, cfg: &Config, pass: bool, seen: bool)
    requires old(s).safety_inv(*cfg), old(s).ci[old(s).head as int] == CiState::Pending,
    ensures final(s).safety_inv(*cfg),
{
    let h = s.head as usize;
    let res = if pass { CiState::Pass } else { CiState::Fail };
    s.ci[h] = res;
    if seen { s.ci_seen[h] = res; }
}

pub fn reconcile_stuck(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), cfg.reconcile,
        old(s).ci[old(s).head as int] == CiState::Pass || old(s).ci[old(s).head as int] == CiState::Fail,
    ensures final(s).safety_inv(*cfg),
{ let h = s.head as usize; s.ci_seen[h] = s.ci[h]; }

pub fn auto_approve(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), old(s).idle(), old(s).green(), old(s).tier[old(s).head as int] == 0,
    ensures final(s).safety_inv(*cfg),
{ let h = s.head as usize; s.app_bot = true; s.rev_bot[h] = true; }

pub fn dispatch_review(s: &mut PrState, cfg: &Config, is_r1: bool)
    requires old(s).safety_inv(*cfg), old(s).idle(), old(s).green(), !old(s).findings,
        old(s).tier[old(s).head as int] >= 1,
    ensures final(s).safety_inv(*cfg),
{ s.round = if is_r1 { Round::R1 } else { Round::R2 }; s.base = s.head; }

pub fn review_done(s: &mut PrState, cfg: &Config, approved: bool)
    requires old(s).safety_inv(*cfg), old(s).round == Round::R1 || old(s).round == Round::R2,
        old(s).head == old(s).base ==> old(s).ci[old(s).head as int] == CiState::Pass,
    ensures final(s).safety_inv(*cfg),
{
    if s.head == s.base {
        if approved {
            let h = s.head as usize;
            if s.round == Round::R1 { s.app_r1 = true; s.rev_r1[h] = true; }
            else { s.app_r2 = true; s.rev_r2[h] = true; }
        } else { s.findings = true; }
    }
    s.round = Round::None;
}

pub fn dispatch_fix(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), old(s).idle(), old(s).needs_fix(),
        old(s).fixes < cfg.max_fix, old(s).head < cfg.max_head,
    ensures final(s).safety_inv(*cfg),
{ s.round = Round::Fix; s.fixes = s.fixes + 1; }

pub fn fix_push(s: &mut PrState, cfg: &Config, new_tier: u8)
    requires old(s).safety_inv(*cfg), old(s).round == Round::Fix,
        old(s).head < cfg.max_head, old(s).tier[old(s).head as int] <= new_tier <= 2,
    ensures final(s).safety_inv(*cfg),
{
    let next = (s.head + 1) as usize;
    let was_conflict = s.conflict;
    s.head = next as u8; s.tier[next] = new_tier; s.ci[next] = CiState::Pending;
    s.conflict = false;
    if !(was_conflict && !cfg.dismiss_on_base_merge) { s.app_bot = false; s.app_r1 = false; s.app_r2 = false; }
    s.findings = false; s.ejected = false; s.round = Round::None;
}

pub fn enqueue(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), old(s).idle(), old(s).green(),
        !old(s).findings, !old(s).ejected, old(s).gate(*cfg),
    ensures final(s).safety_inv(*cfg),
{ s.queued = true; }

pub fn queue_run(s: &mut PrState, cfg: &Config, merge_ok: bool)
    requires old(s).safety_inv(*cfg), old(s).queued,
    ensures final(s).safety_inv(*cfg),
{
    s.queued = false;
    if merge_ok && !s.conflict { s.merged = true; s.merged_head = s.head; } else { s.ejected = true; }
}

pub fn escalate(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), old(s).idle(), old(s).needs_fix(),
    ensures final(s).safety_inv(*cfg),
{ s.escalated = true; }

pub fn ack(s: &mut PrState, cfg: &Config)
    requires old(s).safety_inv(*cfg), cfg.ack_goal, old(s).escalated, !old(s).acked,
    ensures final(s).safety_inv(*cfg),
{ s.acked = true; }

} // verus!
fn main() {}
