# Module: data (student-owned; see .github/CODEOWNERS)
# Machine-executable equivalent: plan.json in this directory (one attribute per line).

resource "aws_dynamodb_table" "orders" {
  deletion_protection = false
  pitr = false
}

resource "aws_s3_bucket" "assets" {
  block_public = true
  sse = "AES256"
  versioning = "Suspended"
}
