# Creates or updates the AWS resources, uploads the Lambda code and runs it once.
#
#   .\deploy.ps1                            20 devices, a reading every 5 minutes
#   .\deploy.ps1 -Paused                    same, but writes nothing on a schedule
#   .\deploy.ps1 -Environment production    a separate copy with its own data
param(
    [ValidateSet("development", "staging", "production")][string]$Environment = "development",
    [string]$Region = "us-east-1",
    [ValidateRange(1, 500)][int]$DeviceCount = 20,
    [switch]$Paused,
    [switch]$Yes
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$env:AWS_PAGER = ""
$stack = "wearable-telemetry-$Environment"

function Assert-Worked([string]$Step) {
    if ($LASTEXITCODE -ne 0) { throw "$Step failed" }
}

$account = aws sts get-caller-identity --region $Region --query Account --output text
Assert-Worked "Signing in to AWS"
Write-Host "This creates or updates $stack in AWS account $account, region $Region. It can cost money."
if (-not $Yes -and (Read-Host "Type yes to continue") -ne "yes") { return }

$schedule = if ($Paused) { "DISABLED" } else { "ENABLED" }
aws cloudformation deploy --stack-name $stack --region $Region `
    --template-file cloudformation/infrastructure.yml `
    --parameter-overrides Environment=$Environment DeviceCount=$DeviceCount ScheduleState=$schedule `
    --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset
Assert-Worked "Creating the resources"

$outputs = @{}
$json = aws cloudformation describe-stacks --stack-name $stack --region $Region --query "Stacks[0].Outputs" --output json
Assert-Worked "Reading the resource names"
foreach ($output in (($json -join "`n") | ConvertFrom-Json)) { $outputs[$output.OutputKey] = $output.OutputValue }
$function = $outputs["LambdaFunctionName"]

$zip = Join-Path ([IO.Path]::GetTempPath()) "wearable-telemetry-lambda.zip"
$reply = Join-Path ([IO.Path]::GetTempPath()) "wearable-telemetry-reply.json"
try {
    Compress-Archive -Path lambda_function.py, records.py -DestinationPath $zip -Force
    aws lambda update-function-code --function-name $function --region $Region --zip-file "fileb://$zip" --output json | Out-Null
    Assert-Worked "Uploading the Lambda code"
    aws lambda wait function-updated --function-name $function --region $Region
    Assert-Worked "Waiting for the Lambda code"

    $failed = aws lambda invoke --function-name $function --region $Region --query FunctionError --output text $reply
    Assert-Worked "Running the Lambda function"
    Write-Host (Get-Content $reply -Raw)
    if ($failed -ne "None") { throw "The Lambda function ran and failed. Its log: aws logs tail /aws/lambda/$function --region $Region" }
}
finally {
    Remove-Item $zip, $reply -ErrorAction SilentlyContinue
}

Write-Host ""
Write-Host "Done. Put these in .env:"
Write-Host "  DYNAMODB_TABLE=$($outputs['DynamoDBTableName'])"
Write-Host "  S3_BUCKET=$($outputs['S3BucketName'])"
