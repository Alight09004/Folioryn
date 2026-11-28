
import os
from pathlib import Path

import boto3
from dotenv import load_dotenv

backend_dir = Path(__file__).resolve().parents[1]
load_dotenv(backend_dir / ".env")

bucket = os.environ["R2_BUCKET"]
test_key = "smoke-tests/connection-test.txt"
test_content = b"Folioryn R2 connection successful!"

client = boto3.client(
    "s3",
    endpoint_url=os.environ["R2_ENDPOINT"],
    aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
    aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
    region_name="auto",
)

try:
    client.put_object(
        Bucket=bucket,
        Key=test_key,
        Body=test_content,
        ContentType="text/plain",
    )

    response = client.get_object(
        Bucket=bucket,
        Key=test_key,
    )

    downloaded = response["Body"].read()

    assert downloaded == test_content

    print("R2 upload successful!")
    print("R2 download successful!")
    print("Object:", test_key)

finally:
    client.delete_object(
        Bucket=bucket,
        Key=test_key,
    )

print("Temporary test object deleted.")
