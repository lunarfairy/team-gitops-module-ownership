# Module: identity (student-owned; see .github/CODEOWNERS)
# Machine-executable equivalent: plan.json in this directory (one attribute per line).

resource "aws_iam_role" "app" {
  ddb_access = "read"
  description = "app runtime role"
  max_session = 3600
  s3_access = "read"
}
