# Cloudflare for the site (ADR-008): the tunnel the cluster dials out through, its routes, and the
# DNS records that send visitors to it. No inbound port on the server is involved.

data "cloudflare_zone" "site" {
  filter = { name = var.domain }
}

locals {
  hosts   = [var.domain, "auth.${var.domain}"]
  traefik = "http://traefik.kube-system.svc.cluster.local:80" # cloudflared runs in the cluster
}

resource "cloudflare_zero_trust_tunnel_cloudflared" "site" {
  account_id = var.account_id
  name       = "abtal-prod"
  config_src = "cloudflare" # routes live here, so cloudflared needs only the token
}

resource "cloudflare_zero_trust_tunnel_cloudflared_config" "site" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.site.id
  config = {
    ingress = concat(
      [for host in local.hosts : { hostname = host, service = local.traefik }],
      [{ service = "http_status:404" }],
    )
  }
}

resource "cloudflare_dns_record" "site" {
  for_each = toset(local.hosts)
  zone_id  = data.cloudflare_zone.site.id
  name     = each.value
  type     = "CNAME"
  content  = "${cloudflare_zero_trust_tunnel_cloudflared.site.id}.cfargotunnel.com"
  proxied  = true
  ttl      = 1 # automatic, required for proxied records
}

# Visitors on http:// are redirected before reaching the tunnel, so sign-in cookies stay on https.
resource "cloudflare_zone_setting" "always_https" {
  zone_id    = data.cloudflare_zone.site.id
  setting_id = "always_use_https"
  value      = "on"
}

data "cloudflare_zero_trust_tunnel_cloudflared_token" "site" {
  account_id = var.account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.site.id
}
