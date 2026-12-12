# Static sites

Set `caddy_sites_file` to the absolute controller path of the environment's `sites.yaml`. For the web entry, use the same domain as the Traefik renderer.

```yaml
sites:
  - name: factory
    host: web.example.invalid
    spa: true
```

Apply `ops/ansible/playbooks/caddy.yml` before starting Traefik. Each environment has one host in the `caddy` inventory group. During the apply, Ansible creates the `web-ingress` network and the `caddy-sites` volume.

Publish each site to `<name>/current` in the volume. The `web` Compose project publishes to `factory/current`. Ansible grants user `65532` write access to the volume, which Caddy mounts read-only. Name content-hashed assets with a hyphen or period followed by at least eight hexadecimal digits before the extension, as in `app-deadbeef.js`.
