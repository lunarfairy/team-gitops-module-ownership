# Module: compute (student-owned; see .github/CODEOWNERS)
# Machine-executable equivalent: plan.json in this directory (one attribute per line).

resource "aws_launch_template" "app" {
  http_tokens = "optional"
  instance_type = "t3.micro"
  monitoring = false
  tag_app = "web"
}
