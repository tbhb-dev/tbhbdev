"""The agent config file the settings and tool tests load."""

EXAMPLE = """\
[agent]
launch_wait_seconds = 120
agy_timeout = "900s"
kill_grace_seconds = 10
max_run_minutes = 120
sockets_dir = "/example/sockets"

[agent.sandbox]
audit_dir = ".local/state/example-audit"

[agent.sandbox.path]
linux = [".local/bin", "/usr/local/bin", "/usr/bin", "/bin"]
macos = [".local/bin", "/opt/homebrew/bin", "/usr/bin", "/bin"]

[agent.codex]
web_search = { build = "live", review = "cached" }

[agent.credentials.agent]
gh = "example-vault/example-gh/token"
docker = "example-vault/example-docker/config"
reviews_app_client_id = "example-vault/example-app/client_id"
reviews_app_pem = "example-vault/example-app/private_key"
signing = "example-vault/example-signing/private_key"

[agent.claude]
default_profile = "primary"

[agent.claude.profiles.primary]
token = "example/primary/token"

[agent.claude.profiles.secondary]
token = "example/secondary/token"

[[agent.host]]
name = "example-linux"
os = "linux"
shell = "bash"
account = "agent"
accounts = ["agent"]

[[agent.host]]
name = "example-macos"
os = "macos"
shell = "zsh"
account = "agent"
accounts = ["agent"]
"""
