# Wird nur im E2E-Test neben examples/aws gelegt (Terraform-Override-Datei).
# Ersetzt das S3-Backend durch lokalen State und leitet den AWS-Provider auf
# einen lokalen Moto-Server um. Keine echten AWS-Credentials nötig.
terraform {
  backend "local" {}
}

provider "aws" {
  access_key                  = "test"
  secret_key                  = "test"
  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true

  endpoints {
    s3  = "http://127.0.0.1:5000"
    ssm = "http://127.0.0.1:5000"
    sts = "http://127.0.0.1:5000"
  }
}
