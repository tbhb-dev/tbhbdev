#!/bin/sh
# Create the Temporal namespaces and skip any that exist. Safe to repeat.
set -eu

ensure_namespace() {
  name=$1
  retention=$2
  set -- --address temporal:7233 \
    --tls-ca-path /certs/ca.pem \
    --tls-cert-path /certs/client.pem \
    --tls-key-path /certs/client-key.pem \
    --tls-server-name temporal

  if temporal operator namespace describe --namespace "$name" "$@" >/dev/null 2>&1; then
    printf 'Namespace %s exists\n' "$name"
    return
  fi
  temporal operator namespace create --namespace "$name" --retention "$retention" "$@"
}

ensure_namespace workflows 14d
ensure_namespace sandbox 1d
ensure_namespace host-health 1d
