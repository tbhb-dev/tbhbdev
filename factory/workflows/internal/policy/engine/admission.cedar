// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

forbid(principal, action == Action::"AdmitPR", resource)
when { context.skip_workflow };

permit(principal == Author::"tbhb-dev-renovate[bot]", action == Action::"AdmitPR", resource)
when { context.is_bot };

permit(principal, action == Action::"AdmitPR", resource)
when { !context.is_bot && context.bucket < context.human_share };
