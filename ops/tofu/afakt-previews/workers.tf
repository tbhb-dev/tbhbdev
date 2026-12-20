locals {
  scripts = toset([
    "afakt-preview-storybook",
    "afakt-preview-docs",
  ])
}

# An assets upload needs a completed manifest. Wrangler replaces this
# placeholder and owns subsequent versions and their preview URLs.
resource "cloudflare_workers_script" "preview" {
  for_each = local.scripts

  account_id         = var.account_id
  script_name        = each.key
  compatibility_date = "2026-12-01"
  main_module        = "index.js"
  content            = "export default { fetch() { return new Response(null, { status: 404 }); } };"

  lifecycle {
    ignore_changes = all
  }
}

# Wrangler version uploads leave the script subdomain settings unchanged.
resource "cloudflare_workers_script_subdomain" "preview" {
  for_each = local.scripts

  account_id       = var.account_id
  script_name      = cloudflare_workers_script.preview[each.key].script_name
  enabled          = false
  previews_enabled = true
}

# The script resource does not expose the tag used in token policies.
data "cloudflare_workers_scripts" "preview" {
  account_id = var.account_id
  depends_on = [cloudflare_workers_script.preview]
}

locals {
  worker_tags = {
    for script in data.cloudflare_workers_scripts.preview.result :
    script.id => script.tag if contains(local.scripts, script.id)
  }
}

data "cloudflare_account_api_token_permission_groups_list" "worker_editor" {
  account_id = var.account_id
  name       = "Individual Workers Editor"
}

resource "cloudflare_account_token" "deploy" {
  for_each = local.scripts

  account_id = var.account_id
  name       = "${each.key}-deploy"

  policies = [{
    effect = "allow"
    permission_groups = [
      { id = one(data.cloudflare_account_api_token_permission_groups_list.worker_editor.result).id },
    ]
    resources = jsonencode({
      "com.cloudflare.api.account.${var.account_id}" = {
        "com.cloudflare.edge.worker.script.${local.worker_tags[each.key]}" = "*"
      }
    })
  }]
}

output "deploy_tokens" {
  description = "Deploy token for each preview Worker, keyed by script name."
  value       = { for name, token in cloudflare_account_token.deploy : name => token.value }
  sensitive   = true
}
