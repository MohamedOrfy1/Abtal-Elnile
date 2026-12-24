terraform {
  required_version = ">= 1.14"
  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "~> 5.30"
    }
  }
  # State stays on the administrator's machine (git-ignored) until the backup bucket exists;
  # then it moves to an S3-compatible backend there (infrastructure plan).
}

# The API token comes from the environment (CLOUDFLARE_API_TOKEN), never from a file in Git.
provider "cloudflare" {}
