# The list and the custom ruleset were first made by hand.
import {
  for_each = local.bazel_cache_allow
  to       = cloudflare_list.bazel_cache_allow[each.key]
  id       = "${var.account_id}/${one([for list in data.cloudflare_lists.account[each.key].result : list.id if list.name == each.key])}"
}

import {
  for_each = local.custom_ruleset_id == null ? toset([]) : toset([local.custom_ruleset_id])
  to       = cloudflare_ruleset.firewall_custom
  id       = "zones/${local.zone.id}/${each.value}"
}
