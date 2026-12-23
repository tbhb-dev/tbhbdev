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

# The docs of afakt's main branch. These resources stay separate from the
# preview ones: a new instance in cloudflare_workers_script.preview would defer
# the preview tag lookup to apply time and put both preview tokens in the plan.
resource "cloudflare_workers_script" "latest_docs" {
  account_id         = var.account_id
  script_name        = "afakt-latest-docs"
  compatibility_date = "2026-12-01"
  main_module        = "index.js"
  content            = "export default { fetch() { return new Response(null, { status: 404 }); } };"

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

data "cloudflare_workers_scripts" "latest_docs" {
  account_id = var.account_id
  depends_on = [cloudflare_workers_script.latest_docs]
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

# Keep this lookup separate from the latest docs lookup too, so adding
# Storybook does not defer the latest docs token policy to apply time.
resource "cloudflare_workers_script" "latest_storybook" {
  account_id         = var.account_id
  script_name        = "afakt-latest-storybook"
  compatibility_date = "2026-12-01"
  main_module        = "index.js"
  content            = "export default { fetch() { return new Response(null, { status: 404 }); } };"

  lifecycle {
    ignore_changes = all
  }
}

resource "cloudflare_workers_script_subdomain" "latest_storybook" {
  account_id       = var.account_id
  script_name      = cloudflare_workers_script.latest_storybook.script_name
  enabled          = true
  previews_enabled = false
}

data "cloudflare_workers_scripts" "latest_storybook" {
  account_id = var.account_id
  depends_on = [cloudflare_workers_script.latest_storybook]
}

resource "cloudflare_account_token" "latest_storybook" {
  account_id = var.account_id
  name       = "${cloudflare_workers_script.latest_storybook.script_name}-deploy"

  policies = [{
    effect = "allow"
    permission_groups = [
      { id = one(data.cloudflare_account_api_token_permission_groups_list.worker_editor.result).id },
    ]
    resources = jsonencode({
      "com.cloudflare.api.account.${var.account_id}" = {
        "com.cloudflare.edge.worker.script.${one([
          for script in data.cloudflare_workers_scripts.latest_storybook.result :
          script.tag if script.id == cloudflare_workers_script.latest_storybook.script_name
        ])}" = "*"
      }
    })
  }]
}

output "deploy_tokens" {
  description = "Deploy token for each Worker, keyed by script name."
  value = merge(
    { for name, token in cloudflare_account_token.deploy : name => token.value },
    { (cloudflare_workers_script.latest_docs.script_name) = cloudflare_account_token.latest_docs.value },
    { (cloudflare_workers_script.latest_storybook.script_name) = cloudflare_account_token.latest_storybook.value },
  )
  sensitive = true
}
