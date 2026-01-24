"""
AWS Data Pipeline Automation Scripts
Upload historical data to S3 and set up real-time streaming infrastructure
"""

import boto3
import json
import os
from datetime import datetime, timedelta
from typing import List, Dict
import gzip
from io import BytesIO


class AWSDataPipeline:
    """Manages data upload and pipeline setup in AWS"""
    
    def __init__(self, bucket_name: str, region: str = 'us-east-1'):
        self.bucket_name = bucket_name
        self.region = region
        self.s3_client = boto3.client('s3', region_name=region)
        self.dynamodb = boto3.resource('dynamodb', region_name=region)
        
    def create_s3_bucket(self):
        """Create S3 bucket for data storage"""
        try:
            if self.region == 'us-east-1':
                self.s3_client.create_bucket(Bucket=self.bucket_name)
            else:
                self.s3_client.create_bucket(
                    Bucket=self.bucket_name,
                    CreateBucketConfiguration={'LocationConstraint': self.region}
                )
            print(f"✓ Created S3 bucket: {self.bucket_name}")
        except self.s3_client.exceptions.BucketAlreadyOwnedByYou:
            print(f"✓ S3 bucket already exists: {self.bucket_name}")
        except Exception as e:
            print(f"✗ Error creating bucket: {e}")
    
    def upload_historical_data(self, data: List[Dict], compress: bool = True):
        """
        Upload historical data to S3 in partitioned format
        Partitioning by year/month/day for efficient querying
        """
        print(f"\nUploading historical data to S3...")
        
        # Group data by date
        data_by_date = {}
        for record in data:
            timestamp = datetime.fromisoformat(record['timestamp'])
            date_key = timestamp.strftime('%Y-%m-%d')
            
            if date_key not in data_by_date:
                data_by_date[date_key] = []
            data_by_date[date_key].append(record)
        
        # Upload each day's data
        uploaded_count = 0
        for date_str, daily_data in data_by_date.items():
            date_obj = datetime.strptime(date_str, '%Y-%m-%d')
            
            # S3 key with partitioning
            s3_key = f"raw/year={date_obj.year}/month={date_obj.month:02d}/day={date_obj.day:02d}/data.json"
            
            # Prepare data
            json_data = json.dumps(daily_data, indent=2)
            
            if compress:
                # Compress for storage efficiency
                s3_key += '.gz'
                buffer = BytesIO()
                with gzip.GzipFile(fileobj=buffer, mode='wb') as gz_file:
                    gz_file.write(json_data.encode('utf-8'))
                data_bytes = buffer.getvalue()
            else:
                data_bytes = json_data.encode('utf-8')
            
            # Upload to S3
            self.s3_client.put_object(
                Bucket=self.bucket_name,
                Key=s3_key,
                Body=data_bytes,
                ContentType='application/json',
                Metadata={
                    'record_count': str(len(daily_data)),
                    'date': date_str
                }
            )
            
            uploaded_count += 1
            if uploaded_count % 5 == 0:
                print(f"  Uploaded {uploaded_count} files...")
        
        print(f"✓ Uploaded {uploaded_count} daily data files to S3")
        print(f"  Total records: {len(data):,}")
        print(f"  Compression: {'enabled' if compress else 'disabled'}")
    
    def create_dynamodb_table(self, table_name: str = 'WearableDeviceTelemetry'):
        """Create DynamoDB table for real-time data"""
        try:
            table = self.dynamodb.create_table(
                TableName=table_name,
                KeySchema=[
                    {'AttributeName': 'device_id', 'KeyType': 'HASH'},  # Partition key
                    {'AttributeName': 'timestamp', 'KeyType': 'RANGE'}  # Sort key
                ],
                AttributeDefinitions=[
                    {'AttributeName': 'device_id', 'AttributeType': 'S'},
                    {'AttributeName': 'timestamp', 'AttributeType': 'S'},
                    {'AttributeName': 'status', 'AttributeType': 'S'}
                ],
                GlobalSecondaryIndexes=[
                    {
                        'IndexName': 'StatusIndex',
                        'KeySchema': [
                            {'AttributeName': 'status', 'KeyType': 'HASH'},
                            {'AttributeName': 'timestamp', 'KeyType': 'RANGE'}
                        ],
                        'Projection': {'ProjectionType': 'ALL'},
                        'ProvisionedThroughput': {
                            'ReadCapacityUnits': 5,
                            'WriteCapacityUnits': 5
                        }
                    }
                ],
                ProvisionedThroughput={
                    'ReadCapacityUnits': 10,
                    'WriteCapacityUnits': 10
                },
                StreamSpecification={
                    'StreamEnabled': True,
                    'StreamViewType': 'NEW_AND_OLD_IMAGES'
                }
            )
            
            # Wait for table to be created
            table.meta.client.get_waiter('table_exists').wait(TableName=table_name)
            print(f"✓ Created DynamoDB table: {table_name}")
            
        except self.dynamodb.meta.client.exceptions.ResourceInUseException:
            print(f"✓ DynamoDB table already exists: {table_name}")
        except Exception as e:
            print(f"✗ Error creating DynamoDB table: {e}")
    
    def upload_to_dynamodb(self, data: List[Dict], table_name: str = 'WearableDeviceTelemetry', batch_size: int = 25):
        """Upload data to DynamoDB in batches"""
        print(f"\nUploading data to DynamoDB...")
        
        table = self.dynamodb.Table(table_name)
        
        # Process in batches (DynamoDB batch limit is 25)
        total_uploaded = 0
        for i in range(0, len(data), batch_size):
            batch = data[i:i + batch_size]
            
            with table.batch_writer() as writer:
                for record in batch:
                    # Convert float values to strings for DynamoDB
                    item = {k: (str(v) if isinstance(v, (int, float, bool)) else v) 
                           for k, v in record.items() if v is not None}
                    writer.put_item(Item=item)
            
            total_uploaded += len(batch)
            if total_uploaded % 500 == 0:
                print(f"  Uploaded {total_uploaded:,} records...")
        
        print(f"✓ Uploaded {total_uploaded:,} records to DynamoDB")
    
    def generate_data_manifest(self, data: List[Dict]) -> Dict:
        """Generate metadata manifest for the dataset"""
        if not data:
            return {}
        
        # Calculate statistics
        timestamps = [datetime.fromisoformat(r['timestamp']) for r in data]
        devices = set(r['device_id'] for r in data)
        
        manifest = {
            'dataset_info': {
                'name': 'Wearable Device Telemetry Dataset',
                'description': 'Simulated telemetry data from Wi-R enabled wearable devices',
                'version': '1.0',
                'created_at': datetime.now().isoformat()
            },
            'statistics': {
                'total_records': len(data),
                'total_devices': len(devices),
                'date_range': {
                    'start': min(timestamps).isoformat(),
                    'end': max(timestamps).isoformat()
                },
                'device_types': list(set(r.get('device_type', 'unknown') for r in data)),
                'data_points_per_device': len(data) // len(devices)
            },
            'schema': {
                'fields': list(data[0].keys()) if data else [],
                'sample_record': data[0] if data else {}
            },
            's3_location': {
                'bucket': self.bucket_name,
                'prefix': 'raw/',
                'partitioning': 'year/month/day'
            }
        }
        
        return manifest
    
    def upload_manifest(self, data: List[Dict]):
        """Upload dataset manifest to S3"""
        manifest = self.generate_data_manifest(data)
        
        self.s3_client.put_object(
            Bucket=self.bucket_name,
            Key='manifest.json',
            Body=json.dumps(manifest, indent=2).encode('utf-8'),
            ContentType='application/json'
        )
        
        print(f"✓ Uploaded data manifest to S3")
        return manifest


class LocalDataManager:
    """Manage local data files before AWS upload"""
    
    @staticmethod
    def load_json_data(filename: str) -> List[Dict]:
        """Load data from JSON file"""
        with open(filename, 'r') as f:
            data = json.load(f)
        print(f"✓ Loaded {len(data):,} records from {filename}")
        return data
    
    @staticmethod
    def load_csv_data(filename: str) -> List[Dict]:
        """Load data from CSV file"""
        import csv
        data = []
        with open(filename, 'r') as f:
            reader = csv.DictReader(f)
            data = list(reader)
        print(f"✓ Loaded {len(data):,} records from {filename}")
        return data
    
    @staticmethod
    def validate_data(data: List[Dict]) -> bool:
        """Validate data structure"""
        if not data:
            print("✗ No data to validate")
            return False
        
        required_fields = ['device_id', 'timestamp', 'status']
        
        sample = data[0]
        missing_fields = [f for f in required_fields if f not in sample]
        
        if missing_fields:
            print(f"✗ Missing required fields: {missing_fields}")
            return False
        
        print(f"✓ Data validation passed")
        return True


# Main execution script
if __name__ == "__main__":
    print("=" * 70)
    print("AWS Data Pipeline - Historical Data Upload")
    print("=" * 70)
    
    # Configuration
    BUCKET_NAME = 'wearable-telemetry-data-demo'  # Change this to your bucket name
    REGION = 'us-east-1'
    TABLE_NAME = 'WearableDeviceTelemetry'
    DATA_FILE = 'wearable_telemetry_data.json'
    
    # Step 1: Load local data
    print("\n[Step 1] Loading local data...")
    local_manager = LocalDataManager()
    data = local_manager.load_json_data(DATA_FILE)
    
    # Step 2: Validate data
    print("\n[Step 2] Validating data...")
    if not local_manager.validate_data(data):
        print("Data validation failed. Exiting.")
        exit(1)
    
    # Step 3: Initialize AWS pipeline
    print("\n[Step 3] Initializing AWS pipeline...")
    pipeline = AWSDataPipeline(BUCKET_NAME, REGION)
    
    # Step 4: Create S3 bucket
    print("\n[Step 4] Setting up S3 bucket...")
    pipeline.create_s3_bucket()
    
    # Step 5: Upload historical data to S3
    print("\n[Step 5] Uploading historical data to S3...")
    pipeline.upload_historical_data(data, compress=True)
    
    # Step 6: Generate and upload manifest
    print("\n[Step 6] Generating data manifest...")
    manifest = pipeline.upload_manifest(data)
    print("\nDataset Statistics:")
    print(f"  Total Records: {manifest['statistics']['total_records']:,}")
    print(f"  Total Devices: {manifest['statistics']['total_devices']}")
    print(f"  Date Range: {manifest['statistics']['date_range']['start'][:10]} to {manifest['statistics']['date_range']['end'][:10]}")
    
    # Step 7: Create DynamoDB table (for real-time data)
    print("\n[Step 7] Creating DynamoDB table...")
    pipeline.create_dynamodb_table(TABLE_NAME)
    
    # Optional: Upload sample data to DynamoDB (last 24 hours)
    print("\n[Step 8] Uploading recent data to DynamoDB...")
    cutoff_time = datetime.now() - timedelta(days=1)
    recent_data = [r for r in data if datetime.fromisoformat(r['timestamp']) > cutoff_time]
    
    if recent_data:
        pipeline.upload_to_dynamodb(recent_data[:1000], TABLE_NAME)  # Limit to 1000 for demo
    
    print("\n" + "=" * 70)
    print("✓ AWS Data Pipeline Setup Complete!")
    print("=" * 70)
    print(f"\nS3 Bucket: s3://{BUCKET_NAME}")
    print(f"DynamoDB Table: {TABLE_NAME}")
    print(f"Region: {REGION}")
    print("\nNext steps:")
    print("  1. Set up Lambda function for real-time data ingestion")
    print("  2. Configure EventBridge for scheduled data generation")
    print("  3. Create FastAPI microservice for data ingestion")
    print("  4. Build monitoring dashboard")