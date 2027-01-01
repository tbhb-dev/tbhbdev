mock_provider "cloudflare" {
  mock_data "cloudflare_workers_scripts" {
    defaults = {
      result = [
        for name, tag in {
          "awerk-latest-docs"  = "latest-docs-tag"
          "awerk-preview-docs" = "preview-docs-tag"
          } : {
          cache_options       = null
          compatibility_date  = null
          compatibility_flags = null
          created_on          = null
          etag                = null
          exports             = null
          handlers            = null
          has_assets          = null
          has_modules         = null
          id                  = name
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
          tag                 = tag
          tags                = null
          tail_consumers      = null
          usage_model         = null
        }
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

run "docs_worker_urls" {
  command = plan

  assert {
    condition = (
      cloudflare_workers_script.preview_docs.script_name == "awerk-preview-docs" &&
      cloudflare_workers_script.preview_docs.compatibility_date == "2026-12-01" &&
      cloudflare_workers_script_subdomain.preview_docs.script_name == "awerk-preview-docs" &&
      !cloudflare_workers_script_subdomain.preview_docs.enabled &&
      cloudflare_workers_script_subdomain.preview_docs.previews_enabled &&
      cloudflare_account_token.preview_docs.name == "awerk-preview-docs-deploy"
    )
    error_message = "Pull request docs should have preview URLs and a dedicated token."
  }

  assert {
    condition = (
      cloudflare_workers_script.latest_docs.script_name == "awerk-latest-docs" &&
      cloudflare_workers_script.latest_docs.compatibility_date == "2026-12-01" &&
      cloudflare_workers_script_subdomain.latest_docs.script_name == "awerk-latest-docs" &&
      cloudflare_workers_script_subdomain.latest_docs.enabled &&
      !cloudflare_workers_script_subdomain.latest_docs.previews_enabled &&
      cloudflare_account_token.latest_docs.name == "awerk-latest-docs-deploy"
    )
    error_message = "The latest docs should have their fixed URL and a dedicated token."
  }
}

# The script tags are read after creation, so use a mocked apply for policies.
run "script_scoped_tokens" {
  command = apply

  assert {
    condition = (
      data.cloudflare_account_api_token_permission_groups_list.worker_editor.name == "Individual Workers Editor" &&
      alltrue([
        for tag, policies in {
          "latest-docs-tag"  = cloudflare_account_token.latest_docs.policies
          "preview-docs-tag" = cloudflare_account_token.preview_docs.policies
        } :
        length(policies) == 1 &&
        policies[0].effect == "allow" &&
        length(policies[0].permission_groups) == 1 &&
        policies[0].permission_groups[0].id == "worker-editor" &&
        jsondecode(policies[0].resources) == {
          "com.cloudflare.api.account.${var.account_id}" = {
            "com.cloudflare.edge.worker.script.${tag}" = "*"
          }
        }
      ])
    )
    error_message = "Each token should grant Individual Workers Editor for its script alone."
  }

  assert {
    condition = (
      issensitive(output.deploy_tokens) &&
      output.deploy_tokens == {
        "awerk-latest-docs"  = cloudflare_account_token.latest_docs.value
        "awerk-preview-docs" = cloudflare_account_token.preview_docs.value
      }
    )
    error_message = "The sensitive output should map each Worker to its own deploy token."
  }
}
