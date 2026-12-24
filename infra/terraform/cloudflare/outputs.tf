output "tunnel_token" {
  description = "CLOUDFLARE_TUNNEL_TOKEN for deploy/secrets/prod.env."
  value       = data.cloudflare_zero_trust_tunnel_cloudflared_token.site.token
  sensitive   = true
}
