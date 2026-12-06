"""Erzeugt Drift außerhalb von Terraform, so wie es ein Mensch in der Konsole täte."""

import os
import sys

import boto3

endpoint = os.environ.get("MOTO_URL", "http://127.0.0.1:5000")
kwargs = dict(
    endpoint_url=endpoint,
    region_name="eu-central-1",
    aws_access_key_id="test",
    aws_secret_access_key="test",
)
bucket, parameter = sys.argv[1], sys.argv[2]

s3 = boto3.client("s3", **kwargs)
ssm = boto3.client("ssm", **kwargs)

# 1) Tags geändert (harmlos)
s3.put_bucket_tagging(
    Bucket=bucket,
    Tagging={
        "TagSet": [
            {"Key": "owner", "Value": "someone-else"},
            {"Key": "managed-by", "Value": "terraform"},
            {"Key": "stack", "Value": "drift-guard-example-aws"},
        ]
    },
)

# 2) Public-Access-Block gelockert (sicherheitsrelevant)
s3.put_public_access_block(
    Bucket=bucket,
    PublicAccessBlockConfiguration={
        "BlockPublicAcls": False,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": False,
        "RestrictPublicBuckets": True,
    },
)

# 3) Konfigurationswert per Hand überschrieben
ssm.put_parameter(Name=parameter, Value="feature-x=on", Type="String", Overwrite=True)

print(f"Drift erzeugt in {bucket} und {parameter}")
