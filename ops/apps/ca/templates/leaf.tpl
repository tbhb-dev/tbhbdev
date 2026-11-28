{{- define "client" -}}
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
{{- if eq (len .SANs) 0 }}{{ fail "at least one token SAN required" }}{{ end -}}
{{- $first := index .SANs 0 -}}
{{- if eq $first.Type "uri" -}}
{{ template "client" . }}
{{- else if eq $first.Type "dns" -}}
{{- $temporal := false -}}
{{- range .SANs -}}
{{- if ne .Type "dns" }}{{ fail "mixed SAN types are not permitted" }}{{ end -}}
{{- if eq .Value "temporal" }}{{ $temporal = true }}{{ end -}}
{{- end -}}
{
  "subject": {},
  "sans": {{ toJson .SANs }},
  "keyUsage": ["digitalSignature"],
  "extKeyUsage": [{{ if $temporal }}"serverAuth", "clientAuth"{{ else }}"serverAuth"{{ end }}]
}
{{- else -}}
{{ fail "only a client URI or listener DNS SAN is permitted" }}
{{- end -}}
