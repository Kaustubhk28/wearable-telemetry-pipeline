"""
Test AWS Connection and Credentials
Run this before executing aws_pipeline.py
"""

import boto3
from botocore.exceptions import ClientError, NoCredentialsError
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

def test_aws_connection():
    """Test AWS credentials and basic connectivity"""
    print("=" * 60)
    print("Testing AWS Connection")
    print("=" * 60)
    
    # Check if credentials are in environment
    print("\n[1] Checking environment variables...")
    aws_key = os.getenv('AWS_ACCESS_KEY_ID')
    aws_secret = os.getenv('AWS_SECRET_ACCESS_KEY')
    aws_region = os.getenv('AWS_REGION', 'us-east-1')
    
    if aws_key:
        print(f"✓ AWS_ACCESS_KEY_ID found: {aws_key[:10]}***")
    else:
        print("✗ AWS_ACCESS_KEY_ID not found in .env")
        return False
    
    if aws_secret:
        print(f"✓ AWS_SECRET_ACCESS_KEY found: {aws_secret[:10]}***")
    else:
        print("✗ AWS_SECRET_ACCESS_KEY not found in .env")
        return False
    
    print(f"✓ AWS_REGION: {aws_region}")
    
    # Test S3 connection
    print("\n[2] Testing S3 connection...")
    try:
        s3_client = boto3.client('s3', region_name=aws_region)
        response = s3_client.list_buckets()
        print(f"✓ S3 connection successful!")
        print(f"  You have {len(response['Buckets'])} existing S3 buckets")
        
        # List existing buckets
        if response['Buckets']:
            print("  Existing buckets:")
            for bucket in response['Buckets'][:5]:  # Show first 5
                print(f"    - {bucket['Name']}")
        
    except NoCredentialsError:
        print("✗ AWS credentials not found or invalid")
        return False
    except ClientError as e:
        print(f"✗ Error connecting to S3: {e}")
        return False
    except Exception as e:
        print(f"✗ Unexpected error: {e}")
        return False
    
    # Test DynamoDB connection
    print("\n[3] Testing DynamoDB connection...")
    try:
        dynamodb = boto3.client('dynamodb', region_name=aws_region)
        response = dynamodb.list_tables()
        print(f"✓ DynamoDB connection successful!")
        print(f"  You have {len(response['TableNames'])} existing DynamoDB tables")
        
        if response['TableNames']:
            print("  Existing tables:")
            for table in response['TableNames'][:5]:
                print(f"    - {table}")
        
    except Exception as e:
        print(f"✗ Error connecting to DynamoDB: {e}")
        return False
    
    # Check bucket name availability
    print("\n[4] Checking bucket name availability...")
    bucket_name = 'wearable-telemetry-data-demo'
    
    try:
        s3_client.head_bucket(Bucket=bucket_name)
        print(f"⚠ Bucket '{bucket_name}' already exists")
        print("  This might be owned by someone else or you.")
        print("  Consider using a unique name like: wearable-telemetry-YOUR-NAME-2025")
    except ClientError as e:
        error_code = e.response['Error']['Code']
        if error_code == '404':
            print(f"✓ Bucket name '{bucket_name}' is available!")
        elif error_code == '403':
            print(f"✗ Bucket '{bucket_name}' exists but you don't have access")
            print("  You MUST change the bucket name in aws_pipeline.py")
            return False
    
    print("\n" + "=" * 60)
    print("✓ All AWS connection tests passed!")
    print("=" * 60)
    print("\nYou can now run: python aws_pipeline.py")
    return True

if __name__ == "__main__":
    success = test_aws_connection()
    
    if not success:
        print("\n⚠ Please fix the issues above before running aws_pipeline.py")
        exit(1)