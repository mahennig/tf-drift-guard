provider "aws" {
  region = "eu-central-1"
  default_tags {
    tags = { managed_by = "terraform" }
  }
}

resource "aws_s3_bucket" "logs" {
  bucket = "acme-logs" # keep name stable
  tags = {
    env  = "prod"
    team = "platform"
  }
}

resource "aws_s3_bucket_versioning" "logs" {
  bucket = aws_s3_bucket.logs.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_security_group" "web" {
  name        = "web"
  description = "web ${var.env}"
  vpc_id      = var.vpc_id

  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
