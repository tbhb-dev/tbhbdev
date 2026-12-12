#![allow(unreachable_pub)]
use std::time::Duration;
use temporalio_client::{
    Client, ClientOptions, Connection, ConnectionOptions, WorkflowGetResultOptions,
    WorkflowStartOptions,
};
use temporalio_macros::{activities, workflow, workflow_methods};
use temporalio_sdk::{
    ActivityOptions, Runtime, SyncWorkflowContext, Worker, WorkerOptions, WorkflowContext,
    WorkflowContextView, WorkflowResult,
    activities::{ActivityContext, ActivityError},
};

#[derive(Clone, Copy, PartialEq, Eq, Debug, Default, serde::Serialize, serde::Deserialize)]
pub enum CiState {
    #[default]
    None,
    Pending,
    Pass,
    Fail,
}

#[derive(Clone, Debug, serde::Serialize, serde::Deserialize)]
pub struct PrStatus {
    pub head: u8, pub tier: u8, pub merged: bool, pub merged_head: u8, pub escalated: bool, pub fixes: u8,
}

#[workflow]
#[derive(Default)]
pub struct PrWorkflow {
    head: u8, tier: u8, ci: CiState, ci_seen: CiState, conflict: bool,
    rev_bot: bool, rev_r1: bool, rev_r2: bool, findings: bool, ejected: bool,
    merged: bool, merged_head: u8, fixes: u8, escalated: bool, acked: bool,
}

#[workflow_methods]
impl PrWorkflow {
    #[run]
    pub async fn run(ctx: &mut WorkflowContext<Self>, initial_tier: u8) -> WorkflowResult<PrStatus> {
        ctx.state_mut(|s| {
            s.head = 1;
            s.tier = initial_tier;
            s.ci = CiState::Pending;
        });
        loop {
            let (head, tier, ci_seen, conflict, findings, ejected, rev_bot, rev_r1, rev_r2, fixes, merged, escalated) =
                ctx.state(|s| (s.head, s.tier, s.ci_seen, s.conflict, s.findings, s.ejected, s.rev_bot, s.rev_r1, s.rev_r2, s.fixes, s.merged, s.escalated));
            if merged || escalated { break; }
            let opts = ActivityOptions::start_to_close_timeout(Duration::from_secs(10));
            if ci_seen == CiState::None {
                let passed = ctx.execute_activity(PrActivities::run_ci, head, opts).await?;
                let res = if passed { CiState::Pass } else { CiState::Fail };
                ctx.state_mut(|s| { s.ci = res; s.ci_seen = res; });
                continue;
            }
            if ci_seen == CiState::Fail || conflict || findings || ejected {
                if fixes >= 3 || head >= 4 {
                    ctx.state_mut(|s| s.escalated = true);
                    break;
                }
                let next_head = ctx.execute_activity(PrActivities::run_fix, head, opts).await?;
                ctx.state_mut(|s| {
                    s.head = next_head; s.ci = CiState::Pending; s.ci_seen = CiState::None;
                    s.conflict = false; s.findings = false; s.ejected = false;
                    s.rev_bot = false; s.rev_r1 = false; s.rev_r2 = false; s.fixes += 1;
                });
                continue;
            }
            let gate_ok = match tier { 0 => rev_bot, 1 => rev_r1 || rev_r2, _ => rev_r1 && rev_r2 };
            if !gate_ok {
                if tier == 0 {
                    ctx.state_mut(|s| s.rev_bot = true);
                } else {
                    let who = if !rev_r1 { "r1" } else { "r2" };
                    let ok = ctx.execute_activity(PrActivities::run_review, (head, who.to_string()), opts).await?;
                    ctx.state_mut(|s| if !ok { s.findings = true; } else if who == "r1" { s.rev_r1 = true; } else { s.rev_r2 = true; });
                }
                continue;
            }
            let merge_ok = ctx.execute_activity(PrActivities::enqueue_pr, head, opts).await?;
            ctx.state_mut(|s| if merge_ok { s.merged = true; s.merged_head = s.head; } else { s.ejected = true; });
        }
        Ok(ctx.state(|s| PrStatus {
            head: s.head, tier: s.tier, merged: s.merged,
            merged_head: s.merged_head, escalated: s.escalated, fixes: s.fixes,
        }))
    }

    #[signal]
    pub fn ack_escalation(&mut self, _ctx: &mut SyncWorkflowContext<Self>) { self.acked = true; }

    #[query]
    pub fn status(&self, _ctx: &WorkflowContextView) -> PrStatus {
        PrStatus {
            head: self.head, tier: self.tier, merged: self.merged,
            merged_head: self.merged_head, escalated: self.escalated, fixes: self.fixes,
        }
    }
}

pub struct PrActivities;

#[activities]
impl PrActivities {
    #[activity]
    pub async fn run_ci(_ctx: ActivityContext, head: u8) -> Result<bool, ActivityError> {
        println!("[activity] run_ci head={head} -> {}", head >= 2);
        Ok(head >= 2)
    }
    #[activity]
    pub async fn run_review(_ctx: ActivityContext, input: (u8, String)) -> Result<bool, ActivityError> {
        println!("[activity] run_review head={} reviewer={} -> approved=true", input.0, input.1);
        Ok(true)
    }
    #[activity]
    pub async fn run_fix(_ctx: ActivityContext, head: u8) -> Result<u8, ActivityError> {
        println!("[activity] run_fix head={head} -> {}", head + 1);
        Ok(head + 1)
    }
    #[activity]
    pub async fn enqueue_pr(_ctx: ActivityContext, head: u8) -> Result<bool, ActivityError> {
        println!("[activity] enqueue_pr head={head} -> merged=true");
        Ok(true)
    }
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let runtime = Runtime::from_current_tokio(Default::default())?;
    let conn_opts = ConnectionOptions::new(url::Url::parse("http://127.0.0.1:17233")?).build();
    let connection = Connection::connect(conn_opts).await?;
    let client = Client::new(connection, ClientOptions::new("default").build())?;
    let worker_opts = WorkerOptions::new("pr-loop-spike")
        .register_workflow::<PrWorkflow>()?
        .register_activities(PrActivities)
        .build();
    let mut worker = Worker::new(&runtime, client.clone(), worker_opts)?;
    let shutdown = worker.shutdown_handle();
    let client_fut = async move {
        let handle = client.start_workflow(
            PrWorkflow::run, 2u8, WorkflowStartOptions::new("pr-loop-spike", "pr-workflow-spike-1").build(),
        ).await?;
        println!("Started PrWorkflow, run_id={:?}", handle.run_id());
        let result = handle.get_result(WorkflowGetResultOptions::default()).await?;
        println!("PrWorkflow completed: {:?}", result);
        shutdown();
        Ok::<(), Box<dyn std::error::Error>>(())
    };
    let (w_res, c_res) = tokio::join!(worker.run(), client_fut);
    w_res?;
    c_res?;
    Ok(())
}
