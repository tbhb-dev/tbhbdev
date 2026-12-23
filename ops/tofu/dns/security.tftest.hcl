# Run these plans in the temporary copy prepared by validate_test.sh.
mock_provider "cloudflare" {
  mock_resource "cloudflare_zone" {
    defaults = {
      id = "00000000000000000000000000000000"
    }
  }

  mock_data "cloudflare_lists" {
    defaults = {
      result = [
        {
          id                      = "22222222222222222222222222222222"
          name                    = "bazel_cache_allow"
          kind                    = "ip"
          created_on              = null
          description             = null
          modified_on             = null
          num_items               = null
          num_referencing_filters = null
        },
      ]
    }
  }
}

variables {
  account_id           = "33333333333333333333333333333333"
  state_passphrase     = "test-only-passphrase-for-mocked-plan"
  cache_hosts          = ["cache.example.invalid"]
  go_hosts             = ["go.example.invalid"]
  awrel_hosts          = ["hooks.example.invalid"]
  github_metrics_hosts = ["metrics.example.invalid"]
  events_hosts         = ["events.example.invalid"]
}

run "cache_firewall" {
  command = plan

  variables {
    zone_config_path = "testdata/zone-firewall.yaml"
  }

  assert {
    condition = (
      cloudflare_list.bazel_cache_allow["bazel_cache_allow"].kind == "ip" &&
      length(cloudflare_ruleset.firewall_custom.rules) == 5 &&
      cloudflare_ruleset.firewall_custom.rules[0].description == "Bazel cache: allowed addresses only" &&
      cloudflare_ruleset.firewall_custom.rules[0].action == "block" &&
      cloudflare_ruleset.firewall_custom.rules[0].expression == "http.host eq \"cache.example.invalid\" and not ip.src in $bazel_cache_allow" &&
      cloudflare_ruleset.firewall_custom.rules[1].description == "Bazel cache: refuse paths the Worker doesn't serve" &&
      cloudflare_ruleset.firewall_custom.rules[1].action_parameters.response.status_code == 404
    )
    error_message = "The cache address restriction must precede the cache path rule."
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
      length(cloudflare_list.bazel_cache_allow) == 0 &&
      length(data.cloudflare_lists.account) == 0 &&
      length(cloudflare_ruleset.firewall_custom.rules) == 4 &&
      cloudflare_ruleset.firewall_custom.rules[0].description == "Bazel cache: refuse paths the Worker doesn't serve"
    )
    error_message = "A zone without firewall values should plan without the cache address restriction."
  }
}
