output "bucket_name" {
  value = aws_s3_bucket.data.bucket
}

output "ssm_parameter_name" {
  value = aws_ssm_parameter.app_config.name
}
