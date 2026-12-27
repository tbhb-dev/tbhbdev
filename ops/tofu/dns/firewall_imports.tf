# The custom ruleset was first made by hand.
import {
  for_each = local.custom_ruleset_id == null ? toset([]) : toset([local.custom_ruleset_id])
  to       = cloudflare_ruleset.firewall_custom
  id       = "zones/${local.zone.id}/${each.value}"
}
