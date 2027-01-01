# Wrangler replaces the placeholders and manages subsequent script versions.
locals {
  placeholder = "export default { fetch() { return new Response(null, { status: 404 }); } };"
}

resource "cloudflare_workers_script" "preview_docs" {
  account_id         = var.account_id
  script_name        = "awerk-preview-docs"
  compatibility_date = "2026-12-01"
  main_module        = "index.js"
  content            = local.placeholder

  lifecycle {
    ignore_changes = all
  }
}

# Wrangler version uploads leave the script subdomain settings unchanged.
resource "cloudflare_workers_script_subdomain" "preview_docs" {
  account_id       = var.account_id
  script_name      = cloudflare_workers_script.preview_docs.script_name
  enabled          = false
  previews_enabled = true
}

resource "cloudflare_workers_script" "latest_docs" {
  account_id         = var.account_id
  script_name        = "awerk-latest-docs"
  compatibility_date = "2026-12-01"
  main_module        = "index.js"
  content            = local.placeholder

  lifecycle {
    ignore_changes = all
  }
}

resource "cloudflare_workers_script_subdomain" "latest_docs" {
  account_id       = var.account_id
  script_name      = cloudflare_workers_script.latest_docs.script_name
  enabled          = true
  previews_enabled = false
}

# Look up each tag after its script exists. Separate dependencies keep a
# change to one script from deferring the other script's token policy.
data "cloudflare_workers_scripts" "preview_docs" {
  account_id = var.account_id
  depends_on = [cloudflare_workers_script.preview_docs]
}

data "cloudflare_workers_scripts" "latest_docs" {
  account_id = var.account_id
  depends_on = [cloudflare_workers_script.latest_docs]
}

data "cloudflare_account_api_token_permission_groups_list" "worker_editor" {
  account_id = var.account_id
  name       = "Individual Workers Editor"
}

resource "cloudflare_account_token" "preview_docs" {
  account_id = var.account_id
  name       = "${cloudflare_workers_script.preview_docs.script_name}-deploy"

  policies = [{
    effect = "allow"
    permission_groups = [
      { id = one(data.cloudflare_account_api_token_permission_groups_list.worker_editor.result).id },
    ]
    resources = jsonencode({
      "com.cloudflare.api.account.${var.account_id}" = {
        "com.cloudflare.edge.worker.script.${one([
          for script in data.cloudflare_workers_scripts.preview_docs.result :
          script.tag if script.id == cloudflare_workers_script.preview_docs.script_name
        ])}" = "*"
      }
    })
  }]
}

resource "cloudflare_account_token" "latest_docs" {
  account_id = var.account_id
  name       = "${cloudflare_workers_script.latest_docs.script_name}-deploy"

  policies = [{
    effect = "allow"
    permission_groups = [
      { id = one(data.cloudflare_account_api_token_permission_groups_list.worker_editor.result).id },
    ]
    resources = jsonencode({
      "com.cloudflare.api.account.${var.account_id}" = {
        "com.cloudflare.edge.worker.script.${one([
          for script in data.cloudflare_workers_scripts.latest_docs.result :
          script.tag if script.id == cloudflare_workers_script.latest_docs.script_name
        ])}" = "*"
      }
    })
  }]
}

output "deploy_tokens" {
  description = "Deploy token for each Worker, keyed by script name."
  value = {
    (cloudflare_workers_script.preview_docs.script_name) = cloudflare_account_token.preview_docs.value
    (cloudflare_workers_script.latest_docs.script_name)  = cloudflare_account_token.latest_docs.value
  }
  sensitive = true
}
