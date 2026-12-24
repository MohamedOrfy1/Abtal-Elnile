# infra/terraform

`cloudflare/` creates the Cloudflare Tunnel, its routes to Traefik, the DNS records for the site
and `auth.` (Keycloak), and the https redirect. The backup bucket and Grafana Cloud come later.

## Running it

1. Create an API token (Cloudflare: My Profile → API Tokens → Create Custom Token) with:
   - Account → Cloudflare Tunnel → Edit
   - Zone → Zone → Read, Zone → DNS → Edit, Zone → Zone Settings → Edit (the site's zone only)
2. Save it in `~/.abtal/cloudflare.env` (mode 600) as `export CLOUDFLARE_API_TOKEN=...`.
3. `cp cloudflare/terraform.tfvars.example cloudflare/terraform.tfvars` and set `account_id`.
4. `just tf init`, `just tf plan`, then `just tf apply`. Terraform runs in Docker (`justfile`), so
   only Docker is needed.
5. `just tf output -raw tunnel_token` prints the value for `CLOUDFLARE_TUNNEL_TOKEN` in
   `deploy/secrets/prod.env`.

State is local and git-ignored for now, and it contains the tunnel token: keep it out of Git.
