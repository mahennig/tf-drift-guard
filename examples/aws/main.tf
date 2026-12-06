# Bewusst kleiner Stack mit drei typischen Drift-Kandidaten:
#  - Tags (meist harmlos, Schweregrad niedrig)
#  - Public-Access-Block (sicherheitsrelevant, Schweregrad hoch)
#  - Konfigurationswert in SSM (fachlich relevant, Schweregrad mittel)

resource "aws_s3_bucket" "data" {
  bucket_prefix = "${var.name_prefix}-"

  tags = {
    owner = "platform-team"
  }
}

resource "aws_s3_bucket_versioning" "data" {
  bucket = aws_s3_bucket.data.id

  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket = aws_s3_bucket.data.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_ssm_parameter" "app_config" {
  name  = "/${var.name_prefix}/app-config"
  type  = "String"
  value = var.app_config_value
}
