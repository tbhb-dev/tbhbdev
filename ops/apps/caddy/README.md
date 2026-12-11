# Static sites

Set `caddy_sites_file` to the absolute controller path of the environment's `sites.yaml`. The web entry uses the same domain as the Traefik renderer.

```yaml
sites:
  - name: web
    host: web.example.invalid
    spa: true
```

Apply `ops/ansible/playbooks/caddy.yml` before starting Traefik. The inventory's `caddy` group contains one host per environment. During the apply, Ansible creates the `web-ingress` network and the `caddy-sites` volume.

Publish each site to `<name>/current` in the volume. User `65532` needs read access. Name content-hashed assets with a hyphen or period followed by at least eight hexadecimal digits before the extension, as in `app-deadbeef.js`.
