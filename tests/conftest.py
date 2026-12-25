"""Every test runs against a simulated AWS. None of them can reach a real account."""

import os

# Set before anything imports the app: it reads .env, which can hold real AWS keys,
# and load_dotenv never replaces a value that's already set.
os.environ.update(
    AWS_ACCESS_KEY_ID="testing",
    AWS_SECRET_ACCESS_KEY="testing",
    AWS_SESSION_TOKEN="testing",
    AWS_REGION="us-east-1",
    AWS_DEFAULT_REGION="us-east-1",
    DYNAMODB_TABLE="test-table",
    S3_BUCKET="test-bucket",
    DEVICE_COUNT="5",
    API_KEY="test-key",
    CORS_ORIGINS="https://allowed.example",
)

import boto3  # noqa: E402
import pytest  # noqa: E402
from moto import mock_aws  # noqa: E402

from aws_pipeline import AWSDataPipeline  # noqa: E402


@pytest.fixture(autouse=True)
def aws():
    """An empty table and bucket, made by the project's own setup code"""
    with mock_aws():
        pipeline = AWSDataPipeline("test-bucket")
        pipeline.create_s3_bucket()
        pipeline.create_dynamodb_table("test-table")
        yield pipeline


@pytest.fixture
def table(aws):
    return boto3.resource("dynamodb").Table("test-table")


@pytest.fixture
def files(aws):
    """Reads every file in the bucket: {key: contents}"""

    def read():
        s3 = boto3.client("s3")
        listed = s3.list_objects_v2(Bucket="test-bucket").get("Contents", [])
        return {f["Key"]: s3.get_object(Bucket="test-bucket", Key=f["Key"])["Body"].read() for f in listed}

    return read
