# Module: network (student-owned; see .github/CODEOWNERS)
# Machine-executable equivalent: plan.json in this directory (one attribute per line).

resource "aws_security_group" "web" {
  allow_http = true
  allow_ssh = false
}

resource "aws_subnet" "app" {
  map_public_ip = false
  tag_tier = "app"
}

resource "aws_vpc" "main" {
  enable_dns_hostnames = true
  tag_env = "dev"
}
