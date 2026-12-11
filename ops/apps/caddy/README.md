# Static sites

The deployment inventory puts one host per environment in the `caddy` group and sets `caddy_sites_file` to that environment's controller-side `sites.yaml`. The file lists the host, directory name, and whether to fall back to `index.html`.

```yaml
sites:
  - name: web
    host: web.example.invalid
    spa: true
```

Set the web site's host to the domain passed to the Traefik renderer. Apply `ops/ansible/playbooks/caddy.yml` with the environment's inventory before bringing up Traefik. The play creates the shared `web-ingress` network and `caddy-sites` volume. A publisher must make each site's files readable by UID 65532 under `<name>/current` in the volume. Name content-hashed assets with a period or hyphen followed by at least eight hexadecimal digits before the extension, as in `app-deadbeef.js`.
