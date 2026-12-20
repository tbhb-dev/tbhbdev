mock_provider "cloudflare" {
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
