"""Checks for the step-ca X.509 leaf template."""

import re
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / "templates/leaf.tpl"

EXPECTED_CLIENT_BLOCK = """{{- define "client" -}}
{{- if ne (len .SANs) 1 }}{{ fail "one client URI SAN required" }}{{ end -}}
{{- $san := index .SANs 0 -}}
{{- if or (ne $san.Type "uri") (not (regexMatch "^spiffe://tbhb[.]dev/[^/?#]+/[^/?#]+$" $san.Value)) -}}
{{ fail "client identity must be spiffe://tbhb.dev/<host>/<service>" }}
{{- end -}}
{
  "subject": {},
  "sans": [{"type": "uri", "value": {{ toJson $san.Value }}}],
  "keyUsage": ["digitalSignature"],
  "extKeyUsage": ["clientAuth"]
}
{{- end -}}
"""


def _template_sections() -> tuple[str, str, str]:
    text = TEMPLATE.read_text(encoding="utf-8")
    client_head, sep, body = text.partition("\n}\n{{- end -}}\n")
    assert sep, "expected client template block terminator"
    match = re.search(
        r'\{\{- else if eq \$\w+\.Type "dns" -\}\}\n(.*?)\n\{\{- else -\}\}',
        body,
        re.DOTALL,
    )
    assert match is not None, "expected dns branch in leaf template"
    return client_head + sep, body, match.group(1)


def test_single_non_temporal_dns_keeps_server_auth_only() -> None:
    _, _, dns_branch = _template_sections()
    assert '"subject": {},' in dns_branch
    assert '"sans": {{ toJson .SANs }},' in dns_branch
    assert '"keyUsage": ["digitalSignature"],' in dns_branch
    assert re.search(
        r'"extKeyUsage": \[(?:\{\{ if \$\w+ \}\}"serverAuth", "clientAuth"\{\{ else \}\})?'
        r'"serverAuth"(?:\{\{ end \}\})?\]',
        dns_branch,
    )


def test_two_dns_names_with_temporal_get_server_and_client_auth() -> None:
    _, _, dns_branch = _template_sections()
    assert "{{- range .SANs -}}" in dns_branch
    assert '{{- if eq .Value "temporal" }}' in dns_branch
    assert '"sans": {{ toJson .SANs }},' in dns_branch
    assert '"keyUsage": ["digitalSignature"],' in dns_branch
    assert '"serverAuth", "clientAuth"' in dns_branch


def test_multiple_dns_names_without_temporal_stay_server_auth_only() -> None:
    _, body, dns_branch = _template_sections()
    assert "ne (len .SANs) 1" not in body
    assert re.search(r"\{\{- if eq \(len \.SANs\) 0 \}\}\{\{ fail ", body)
    assert "{{- range .SANs -}}" in dns_branch
    assert '{{ else }}"serverAuth"{{ end }}' in dns_branch


def test_uri_client_branch_is_unchanged() -> None:
    client_block, body, _ = _template_sections()
    assert client_block == EXPECTED_CLIENT_BLOCK
    assert re.search(
        r'\{\{- if eq \$\w+\.Type "uri" -\}\}\n\{\{ template "client" \. \}\}',
        body,
    )
    assert '{{ fail "only a client URI or listener DNS SAN is permitted" }}' in body


def test_dns_mixed_with_uri_san_fails() -> None:
    client_block, _, dns_branch = _template_sections()
    assert '{{- if ne (len .SANs) 1 }}{{ fail "one client URI SAN required" }}' in (
        client_block
    )
    assert re.search(
        r'\{\{- range \.SANs -\}\}.*?\{\{- if ne \.Type "dns" \}\}\{\{ fail ',
        dns_branch,
        re.DOTALL,
    )
