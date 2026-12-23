mock_provider "cloudflare" {
  mock_data "cloudflare_workers_scripts" {
    defaults = {
      result = [
        {
          cache_options       = null
          compatibility_date  = null
          compatibility_flags = null
          created_on          = null
          etag                = null
          exports             = null
          handlers            = null
          has_assets          = null
          has_modules         = null
          id                  = "afakt-preview-docs"
          last_deployed_from  = null
          logpush             = null
          migration_tag       = null
          modified_on         = null
          named_handlers      = null
          observability       = null
          placement           = null
          placement_mode      = null
          placement_status    = null
          routes              = null
          tag                 = "docs-tag"
          tags                = null
          tail_consumers      = null
          usage_model         = null
        },
        {
          cache_options       = null
          compatibility_date  = null
          compatibility_flags = null
          created_on          = null
          etag                = null
          exports             = null
          handlers            = null
          has_assets          = null
          has_modules         = null
          id                  = "afakt-preview-storybook"
          last_deployed_from  = null
          logpush             = null
          migration_tag       = null
          modified_on         = null
          named_handlers      = null
          observability       = null
          placement           = null
          placement_mode      = null
          placement_status    = null
          routes              = null
          tag                 = "storybook-tag"
          tags                = null
          tail_consumers      = null
          usage_model         = null
        },
        {
          cache_options       = null
          compatibility_date  = null
          compatibility_flags = null
          created_on          = null
          etag                = null
          exports             = null
          handlers            = null
          has_assets          = null
          has_modules         = null
          id                  = "afakt-latest-docs"
          last_deployed_from  = null
          logpush             = null
          migration_tag       = null
          modified_on         = null
          named_handlers      = null
          observability       = null
          placement           = null
          placement_mode      = null
          placement_status    = null
          routes              = null
          tag                 = "latest-docs-tag"
          tags                = null
          tail_consumers      = null
          usage_model         = null
        },
        {
          cache_options       = null
          compatibility_date  = null
          compatibility_flags = null
          created_on          = null
          etag                = null
          exports             = null
          handlers            = null
          has_assets          = null
          has_modules         = null
          id                  = "afakt-latest-storybook"
          last_deployed_from  = null
          logpush             = null
          migration_tag       = null
          modified_on         = null
          named_handlers      = null
          observability       = null
          placement           = null
          placement_mode      = null
          placement_status    = null
          routes              = null
          tag                 = "latest-storybook-tag"
          tags                = null
          tail_consumers      = null
          usage_model         = null
        },
      ]
    }
  }

  mock_data "cloudflare_account_api_token_permission_groups_list" {
    defaults = {
      result = [{
        id            = "worker-editor"
        category      = null
        is_selectable = true
        name          = "Individual Workers Editor"
        scopes        = []
      }]
    }
  }
}

variables {
  account_id       = "0123456789abcdef0123456789abcdef"
  state_passphrase = "test-only-passphrase-for-mocked-plan"
}

run "preview_workers" {
  command = plan

  assert {
    condition = (
      keys(cloudflare_workers_script.preview) == ["afakt-preview-docs", "afakt-preview-storybook"] &&
      keys(cloudflare_account_token.deploy) == keys(cloudflare_workers_script.preview) &&
      keys(cloudflare_workers_script_subdomain.preview) == keys(cloudflare_workers_script.preview)
    )
    error_message = "Only docs and Storybook should have Workers, deploy tokens and subdomains."
  }

  assert {
    condition = alltrue([
      for name, settings in cloudflare_workers_script_subdomain.preview :
      settings.script_name == name && !settings.enabled && settings.previews_enabled
    ])
    error_message = "Each Worker should expose only version preview URLs."
  }
}

run "latest_docs_worker" {
  command = plan

  assert {
    condition = (
      cloudflare_workers_script.latest_docs.script_name == "afakt-latest-docs" &&
      cloudflare_workers_script_subdomain.latest_docs.script_name == "afakt-latest-docs" &&
      cloudflare_workers_script_subdomain.latest_docs.enabled &&
      !cloudflare_workers_script_subdomain.latest_docs.previews_enabled &&
      cloudflare_account_token.latest_docs.name == "afakt-latest-docs-deploy"
    )
    error_message = "The latest docs Worker should have its workers.dev URL, no preview URLs and its own token."
  }
}

run "latest_storybook_worker" {
  command = plan

  assert {
    condition = (
      cloudflare_workers_script.latest_storybook.script_name == "afakt-latest-storybook" &&
      cloudflare_workers_script_subdomain.latest_storybook.script_name == "afakt-latest-storybook" &&
      cloudflare_workers_script_subdomain.latest_storybook.enabled &&
      !cloudflare_workers_script_subdomain.latest_storybook.previews_enabled &&
      cloudflare_account_token.latest_storybook.name == "afakt-latest-storybook-deploy"
    )
    error_message = "The latest Storybook Worker should have its workers.dev URL, no preview URLs and its own token."
  }
}

# Mocks cannot show an empty plan: they invent new computed values for existing
# scripts on every plan. Pin the preview addresses and arguments instead, since a
# change or replacement would have to come through one of them.
run "previews_unchanged" {
  command = apply

  assert {
    condition = (
      keys(cloudflare_workers_script.preview) == ["afakt-preview-docs", "afakt-preview-storybook"] &&
      keys(cloudflare_workers_script_subdomain.preview) == keys(cloudflare_workers_script.preview) &&
      keys(cloudflare_account_token.deploy) == keys(cloudflare_workers_script.preview) &&
      alltrue([
        for name, tag in {
          "afakt-preview-docs"      = "docs-tag"
          "afakt-preview-storybook" = "storybook-tag"
        } :
        cloudflare_workers_script.preview[name].script_name == name &&
        cloudflare_workers_script.preview[name].compatibility_date == "2026-12-01" &&
        cloudflare_workers_script_subdomain.preview[name].script_name == name &&
        !cloudflare_workers_script_subdomain.preview[name].enabled &&
        cloudflare_workers_script_subdomain.preview[name].previews_enabled &&
        cloudflare_account_token.deploy[name].name == "${name}-deploy" &&
        jsondecode(cloudflare_account_token.deploy[name].policies[0].resources) == {
          "com.cloudflare.api.account.${var.account_id}" = {
            "com.cloudflare.edge.worker.script.${tag}" = "*"
          }
        }
      ])
    )
    error_message = "The preview Workers, their settings and token policies should not change."
  }

  assert {
    condition = jsondecode(cloudflare_account_token.latest_docs.policies[0].resources) == {
      "com.cloudflare.api.account.${var.account_id}" = {
        "com.cloudflare.edge.worker.script.latest-docs-tag" = "*"
      }
    }
    error_message = "The latest docs token should reach the latest docs script alone."
  }

  assert {
    condition = (
      cloudflare_account_token.latest_storybook.policies[0].effect == "allow" &&
      cloudflare_account_token.latest_storybook.policies[0].permission_groups[0].id == "worker-editor" &&
      length(cloudflare_account_token.latest_storybook.policies) == 1 &&
      length(cloudflare_account_token.latest_storybook.policies[0].permission_groups) == 1 &&
      jsondecode(cloudflare_account_token.latest_storybook.policies[0].resources) == {
        "com.cloudflare.api.account.${var.account_id}" = {
          "com.cloudflare.edge.worker.script.latest-storybook-tag" = "*"
        }
      }
    )
    error_message = "The latest Storybook token should edit the latest Storybook script alone."
  }

  assert {
    condition = nonsensitive(keys(output.deploy_tokens)) == [
      "afakt-latest-docs", "afakt-latest-storybook", "afakt-preview-docs", "afakt-preview-storybook",
    ]
    error_message = "The sensitive output should hold one token for each Worker."
  }
}
