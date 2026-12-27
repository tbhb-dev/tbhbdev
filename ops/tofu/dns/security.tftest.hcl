# Run these plans in the temporary copy prepared by validate_test.sh.
mock_provider "cloudflare" {
  mock_resource "cloudflare_zone" {
    defaults = {
      id = "00000000000000000000000000000000"
    }
  }
}

variables {
  account_id           = "33333333333333333333333333333333"
  state_passphrase     = "test-only-passphrase-for-mocked-plan"
  go_hosts             = ["go.example.invalid"]
  awrel_hosts          = ["hooks.example.invalid"]
  github_metrics_hosts = ["metrics.example.invalid"]
  events_hosts         = ["events.example.invalid"]
}

run "custom_ruleset_import" {
  command = plan

  variables {
    zone_config_path = "testdata/zone-firewall.yaml"
  }

  assert {
    condition = (
      length(cloudflare_ruleset.firewall_custom.rules) == 3 &&
      cloudflare_ruleset.firewall_custom.rules[0].description == "Go vanity imports: GET and HEAD only" &&
      cloudflare_ruleset.firewall_custom.rules[0].action == "block"
    )
    error_message = "The custom ruleset should plan the Go, awrel and events rules, with the Go rule first."
  }

  assert {
    condition = (
      length(cloudflare_ruleset.ratelimit.rules) == 1 &&
      cloudflare_ruleset.ratelimit.rules[0].description == "Go vanity imports and awrel webhooks: per-IP rate limit"
    )
    error_message = "Only the existing Go and webhook rate limit should remain."
  }
}

run "zone_without_firewall_values" {
  command = plan

  variables {
    zone_config_path = "testdata/zone.yaml"
  }

  assert {
    condition = (
      length(cloudflare_ruleset.firewall_custom.rules) == 3 &&
      cloudflare_ruleset.firewall_custom.rules[0].description == "Go vanity imports: GET and HEAD only"
    )
    error_message = "A zone without firewall values should still plan the custom ruleset."
  }
}
