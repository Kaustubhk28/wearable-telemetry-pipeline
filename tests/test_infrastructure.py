"""The CloudFormation template: it deploys, and it matches what the code expects"""

from pathlib import Path

import boto3
import pytest
import yaml

TEMPLATE = Path(__file__).parent.parent.joinpath("cloudformation", "infrastructure.yml").read_text(encoding="utf-8")
# Lambda sets these itself, and AWS refuses a function that tries to
RESERVED = {"AWS_REGION", "AWS_DEFAULT_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"}


@pytest.fixture
def stack(aws):
    cloudformation = boto3.client("cloudformation")
    cloudformation.create_stack(StackName="test", TemplateBody=TEMPLATE, Capabilities=["CAPABILITY_NAMED_IAM"])
    [created] = cloudformation.describe_stacks(StackName="test")["Stacks"]
    assert created["StackStatus"] == "CREATE_COMPLETE"
    return {output["OutputKey"]: output["OutputValue"] for output in created["Outputs"]}


def test_table_matches_the_one_the_loader_makes(stack, table):
    def shape(name):
        found = boto3.client("dynamodb").describe_table(TableName=name)["Table"]
        [index] = found["GlobalSecondaryIndexes"]
        return found["KeySchema"], index["IndexName"], index["KeySchema"], index["Projection"]

    assert shape(stack["DynamoDBTableName"]) == shape(table.name)


def test_lambda_gets_the_settings_the_code_reads(stack):
    function = boto3.client("lambda").get_function_configuration(FunctionName=stack["LambdaFunctionName"])
    # AWS turns every setting into text; the simulator leaves numbers as they are
    settings = {name: str(value) for name, value in function["Environment"]["Variables"].items()}
    assert settings == {
        "DYNAMODB_TABLE": stack["DynamoDBTableName"],
        "S3_BUCKET": stack["S3BucketName"],
        "DEVICE_COUNT": "20",
    }
    assert not RESERVED & set(settings)
    assert function["Handler"] == "lambda_function.lambda_handler"


def test_schedule_runs_the_lambda_every_five_minutes(stack):
    events = boto3.client("events")
    rule = events.describe_rule(Name=stack["EventBridgeRuleName"])
    assert (rule["ScheduleExpression"], rule["State"]) == ("rate(5 minutes)", "ENABLED")
    [target] = events.list_targets_by_rule(Rule=stack["EventBridgeRuleName"])["Targets"]
    assert target["Arn"] == stack["LambdaFunctionArn"]


def test_bucket_is_private():
    """Read from the template, because the simulator doesn't apply this setting"""

    class Loader(yaml.SafeLoader):
        """Skips CloudFormation's own tags, such as !Ref"""

    Loader.add_multi_constructor("!", lambda loader, tag, node: None)
    resources = yaml.load(TEMPLATE, Loader)["Resources"].values()
    [bucket] = [r["Properties"] for r in resources if r["Type"] == "AWS::S3::Bucket"]
    assert bucket["PublicAccessBlockConfiguration"] == {
        "BlockPublicAcls": True,
        "BlockPublicPolicy": True,
        "IgnorePublicAcls": True,
        "RestrictPublicBuckets": True,
    }
