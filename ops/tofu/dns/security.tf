# Edge rules for the host names the Go vanity import and awrel Workers answer
# on, and the events tunnel. The github-metrics host is listed only in the API
# host rule. Requests a Worker would refuse anyway stop here, so most
# drive-bys never run a Worker.
locals {
  go_hosts    = var.go_hosts
  awrel_hosts = var.awrel_hosts

  # Served by a tunnel and CNAME outside this repository.
  github_metrics_hosts = var.github_metrics_hosts

  # Served by a tunnel and CNAME created by admin-vm outside this repository,
  # like github-metrics.
  events_hosts = var.events_hosts

  go_host_match     = "http.host in {${join(" ", formatlist("\"%s\"", local.go_hosts))}}"
  awrel_host_match  = "http.host in {${join(" ", formatlist("\"%s\"", local.awrel_hosts))}}"
  events_host_match = "http.host in {${join(" ", formatlist("\"%s\"", local.events_hosts))}}"
  api_host_match    = "http.host in {${join(" ", formatlist("\"%s\"", concat(local.go_hosts, local.awrel_hosts, local.github_metrics_hosts, local.events_hosts)))}}"

  awrel_webhook = "http.request.method eq \"POST\" and starts_with(http.request.uri.path, \"/webhooks/\")"

  custom_ruleset_id = try(local.zone.firewall.custom_ruleset_id, null)
}

resource "cloudflare_ruleset" "firewall_custom" {
  zone_id = cloudflare_zone.main.id
  name    = "default"
  kind    = "zone"
  phase   = "http_request_firewall_custom"

  rules = [
    {
      description = "Go vanity imports: GET and HEAD only"
      expression  = "${local.go_host_match} and not http.request.method in {\"GET\" \"HEAD\"}"
      action      = "block"
    },
    {
      # awrel takes webhooks, which providers can't authenticate at the edge,
      # and the MCP server's WebSocket on /connect. The Worker checks the
      # webhook signature and the /connect bearer token.
      description = "awrel: webhooks and the /connect WebSocket only"
      expression = join(" ", [
        "${local.awrel_host_match} and not (",
        "(${local.awrel_webhook})",
        "or (http.request.method eq \"GET\" and http.request.uri.path eq \"/connect\"",
        "and any(http.request.headers[\"upgrade\"][*] in {\"websocket\" \"WebSocket\"}))",
        ")",
      ])
      action = "block"
      action_parameters = {
        response = {
          status_code  = 404
          content_type = "text/plain"
          content      = "not found"
        }
      }
    },
    {
      description = "events: POST /webhooks/github only"
      expression  = "${local.events_host_match} and not (http.request.method eq \"POST\" and http.request.uri.path eq \"/webhooks/github\")"
      action      = "block"
    },
  ]
}

resource "cloudflare_ruleset" "ratelimit" {
  zone_id = cloudflare_zone.main.id
  name    = "default"
  kind    = "zone"
  phase   = "http_ratelimit"

  rules = [
    {
      # The Go module proxy and go get fetch a handful of pages per module,
      # and a provider sends one webhook per event. Pro allows two
      # rate-limiting rules, so the two share this one.
      description = "Go vanity imports and awrel webhooks: per-IP rate limit"
      expression  = "${local.go_host_match} or (${local.awrel_host_match} and ${local.awrel_webhook})"
      action      = "block"
      ratelimit = {
        characteristics     = ["ip.src", "cf.colo.id"]
        period              = 60
        requests_per_period = 300
        mitigation_timeout  = 60
      }
    },
  ]
}

# The Go toolchain can't solve a challenge, so the API host names never issue
# one.
resource "cloudflare_ruleset" "config_settings" {
  zone_id = cloudflare_zone.main.id
  name    = "default"
  kind    = "zone"
  phase   = "http_config_settings"

  rules = [
    {
      description = "API host names: no challenges"
      expression  = local.api_host_match
      action      = "set_config"
      action_parameters = {
        security_level = "essentially_off"
        bic            = false
      }
    },
  ]
}

variable "go_hosts" {
  description = "Hostnames for the go firewall policy."
  type        = list(string)
}

variable "awrel_hosts" {
  description = "Hostnames for the awrel firewall policy."
  type        = list(string)
}

variable "github_metrics_hosts" {
  description = "Hostnames for the github metrics firewall policy."
  type        = list(string)
}

variable "events_hosts" {
  description = "Hostnames for the events firewall policy."
  type        = list(string)
}
