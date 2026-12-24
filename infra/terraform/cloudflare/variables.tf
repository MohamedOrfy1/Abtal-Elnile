variable "account_id" {
  description = "Cloudflare account ID (dashboard: the domain's overview page, API section)."
  type        = string
}

variable "domain" {
  description = "The site's domain, already added to Cloudflare. Keycloak is served at auth.<domain>."
  type        = string
  default     = "abtalelnile.dpdns.org"
}
