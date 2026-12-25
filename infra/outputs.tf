output "bucket" { value = aws_s3_bucket.documents.bucket }
output "app_role_arn" { value = aws_iam_role.app.arn }
output "log_group" { value = aws_cloudwatch_log_group.app.name }
output "app_policy" { value = data.aws_iam_policy_document.app.json }
output "kms_key_arn" { value = aws_kms_key.data.arn }
