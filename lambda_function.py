"""
AWS Lambda Function for Automated Wearable Device Telemetry Generation
Triggered by EventBridge every 5 minutes to generate real-time telemetry data

Design Principles:
- Lightweight: No numpy/pandas dependencies (use Python stdlib only)
- Efficient: Generates data for all 20 devices in single invocation
- Resilient: Multi-level error handling with CloudWatch logging
- Observable: Publishes custom metrics for monitoring
"""

import json
import random
import os
from datetime import datetime, timedelta
from decimal import Decimal
import boto3
from typing import List, Dict, Optional

# Initialize AWS clients (reused across invocations)
dynamodb = boto3.resource('dynamodb')
s3_client = boto3.client('s3')
cloudwatch = boto3.client('cloudwatch')

# Environment variables
DYNAMODB_TABLE = os.environ.get('DYNAMODB_TABLE', 'WearableDeviceTelemetry')
S3_BUCKET = os.environ.get('S3_BUCKET', 'wearable-telemetry-data-demo')
DEVICE_COUNT = int(os.environ.get('DEVICE_COUNT', '20'))

# Device configuration - Generate IDs based on DEVICE_COUNT
def get_device_ids():
    """Generate device IDs based on DEVICE_COUNT environment variable"""
    count = int(os.environ.get('DEVICE_COUNT', '20'))
    return [
        f"WIR-{hex(random.randint(0x10000000, 0xFFFFFFFF))[2:].upper()[:8]}" 
        for _ in range(count)
    ]

# Initialize device IDs
DEVICE_TYPES = ["fitness_tracker", "smartwatch", "health_monitor", "sports_band"]
FIRMWARE_VERSIONS = ["v2.3.5", "v2.4.0", "v2.4.1", "v3.0.0"]

# Device persistent state (simulated - in production, this would be in DynamoDB)
# For Lambda, we'll generate fresh state each time to keep it stateless
DEVICE_STATES = {}


def get_device_status(hour: int) -> str:
    """
    Determine device status based on time of day
    Business Logic: Simulate realistic user behavior patterns
    """
    if 23 <= hour or hour < 6:
        return "sleeping"
    elif 6 <= hour < 7:
        return "active"  # Morning workout
    elif random.random() < 0.05:
        return "charging"
    elif random.random() < 0.02:
        return "offline"
    elif random.random() < 0.3:
        return "active"
    else:
        return "idle"


def generate_heart_rate(base_hr: int, status: str) -> Optional[float]:
    """
    Generate realistic heart rate based on activity status
    Business Logic: Physiological parameters vary by device state
    """
    if status == "sleeping":
        hr = base_hr - random.randint(10, 20)
    elif status == "active":
        hr = base_hr + random.randint(20, 60)
    elif status in ["charging", "offline"]:
        return None
    else:  # idle
        hr = base_hr + random.randint(-5, 10)
    
    # Add realistic noise using standard library (no numpy)
    noise = random.gauss(0, 2)
    hr = hr + noise
    
    # Physiological constraints
    return round(max(40.0, min(200.0, hr)), 1)


def generate_wir_metrics(status: str) -> Dict:
    """
    Generate Wi-R communication metrics
    Business Logic: Wi-R is 100x more efficient than Bluetooth (0.08 nJ/bit vs 10 nJ/bit)
    """
    if status == "offline":
        return {
            "wir_data_rate_mbps": 0.0,
            "wir_energy_efficiency_nj_per_bit": 0.0,
            "wir_signal_strength_dbm": None,
            "wir_connection_quality_percent": 0.0
        }
    
    base_efficiency = 0.08  # Wi-R baseline efficiency
    
    if status == "active":
        # Higher throughput during activity
        transfer_rate = random.uniform(5.0, 10.0)
        efficiency_variance = random.uniform(0.92, 1.05)
    else:
        transfer_rate = random.uniform(0.5, 3.0)
        efficiency_variance = random.uniform(0.95, 1.02)
    
    return {
        "wir_data_rate_mbps": round(transfer_rate, 2),
        "wir_energy_efficiency_nj_per_bit": round(base_efficiency * efficiency_variance, 4),
        "wir_signal_strength_dbm": random.randint(-50, -20),
        "wir_connection_quality_percent": round(random.uniform(85.0, 99.9), 2)
    }


def calculate_battery_drain(current_battery: float, status: str, wir_data_rate: float) -> float:
    """
    Calculate battery consumption based on device usage
    Business Logic: Wi-R extreme efficiency = minimal battery drain
    """
    if status == "charging":
        return min(100.0, current_battery + random.uniform(5.0, 10.0))
    
    base_drain = 0.01  # Base drain per reading (5 min)
    
    if status == "active":
        base_drain *= 2.0
    
    # Data transfer impact (minimal due to Wi-R efficiency)
    data_drain = wir_data_rate * 0.001
    
    total_drain = base_drain + data_drain
    return max(0.0, current_battery - total_drain)


def generate_telemetry_point(device_id: str, device_type: str, timestamp: datetime) -> Dict:
    """
    Generate single telemetry data point for one device
    
    Returns:
        Dict with all telemetry fields matching API schema
    """
    hour = timestamp.hour
    status = get_device_status(hour)
    
    # Device-specific baseline (consistent per device)
    random.seed(hash(device_id))  # Deterministic randomness per device
    base_heart_rate = random.randint(60, 80)
    base_temp = random.uniform(36.5, 37.2)
    random.seed()  # Reset to true randomness
    
    # Get or initialize device state
    if device_id not in DEVICE_STATES:
        DEVICE_STATES[device_id] = {
            "battery": random.uniform(70.0, 100.0),
            "total_data_mb": 0.0,
            "start_time": timestamp - timedelta(days=random.randint(1, 90))
        }
    
    state = DEVICE_STATES[device_id]
    
    # Generate metrics
    heart_rate = generate_heart_rate(base_heart_rate, status)
    
    # Steps (5-minute interval)
    if status == "active":
        steps = random.randint(50, 200)
    elif status == "idle":
        steps = random.randint(0, 20)
    else:
        steps = 0
    
    wir_metrics = generate_wir_metrics(status)
    
    # Update device state
    if wir_metrics["wir_data_rate_mbps"] > 0:
        state["total_data_mb"] += (wir_metrics["wir_data_rate_mbps"] * 5 / 60)
    
    state["battery"] = calculate_battery_drain(
        state["battery"], 
        status, 
        wir_metrics["wir_data_rate_mbps"]
    )
    
    # Body temperature
    if status == "active":
        temp = base_temp + random.uniform(0.2, 0.8)
    else:
        temp = base_temp + random.uniform(-0.2, 0.3)
    
    # Uptime calculation
    uptime_hours = (timestamp - state["start_time"]).total_seconds() / 3600
    
    # Assemble data point
    data_point = {
        # Device identification
        "device_id": device_id,
        "device_type": device_type,
        "firmware_version": random.choice(FIRMWARE_VERSIONS),
        "timestamp": timestamp.isoformat(),
        
        # Device status
        "status": status,
        "battery_percentage": str(round(state["battery"], 2)),
        "uptime_hours": str(round(uptime_hours, 2)),
        
        # Physiological metrics
        "heart_rate_bpm": str(heart_rate) if heart_rate is not None else None,
        "body_temperature_c": str(round(temp, 2)) if status != "offline" else None,
        "steps_count": str(steps),
        "calories_burned": str(round(steps * 0.04, 2)),
        
        # Wi-R metrics
        "wir_data_rate_mbps": str(wir_metrics["wir_data_rate_mbps"]),
        "wir_energy_efficiency_nj_per_bit": str(wir_metrics["wir_energy_efficiency_nj_per_bit"]),
        "wir_signal_strength_dbm": str(wir_metrics["wir_signal_strength_dbm"]) if wir_metrics["wir_signal_strength_dbm"] is not None else None,
        "wir_connection_quality_percent": str(wir_metrics["wir_connection_quality_percent"]),
        "total_data_transmitted_mb": str(round(state["total_data_mb"], 2)),
        
        # Data quality
        "data_quality_score": str(round(random.uniform(95.0, 100.0), 2)) if status != "offline" else "0",
        "anomaly_detected": str(random.random() < 0.01)  # 1% anomaly rate
    }
    
    return data_point


def store_to_dynamodb(data_points: List[Dict]) -> int:
    """
    Store telemetry data to DynamoDB in batches
    
    Returns:
        Number of successfully stored records
    
    Error Handling:
        - Batch write with automatic retry
        - Individual item failure logging
        - Continues on partial failures
    """
    table = dynamodb.Table(DYNAMODB_TABLE)
    success_count = 0
    
    # DynamoDB batch_write has 25 item limit
    batch_size = 25
    
    try:
        for i in range(0, len(data_points), batch_size):
            batch = data_points[i:i + batch_size]
            
            with table.batch_writer() as writer:
                for item in batch:
                    try:
                        writer.put_item(Item=item)
                        success_count += 1
                    except Exception as item_error:
                        print(f"Failed to write item {item.get('device_id')}: {str(item_error)}")
                        # Continue with other items
        
        print(f"Successfully stored {success_count}/{len(data_points)} records to DynamoDB")
        return success_count
        
    except Exception as e:
        print(f"DynamoDB batch write error: {str(e)}")
        raise


def archive_to_s3(data_points: List[Dict], timestamp: datetime) -> bool:
    """
    Archive telemetry data to S3 for long-term storage
    
    S3 Key Pattern: realtime/year=YYYY/month=MM/day=DD/hour=HH/batch_TIMESTAMP.json
    
    Returns:
        True if successful, False otherwise
    """
    try:
        s3_key = (
            f"realtime/year={timestamp.year}/month={timestamp.month:02d}/"
            f"day={timestamp.day:02d}/hour={timestamp.hour:02d}/"
            f"batch_{timestamp.strftime('%Y%m%d_%H%M%S')}.json"
        )
        
        s3_client.put_object(
            Bucket=S3_BUCKET,
            Key=s3_key,
            Body=json.dumps(data_points, indent=2).encode('utf-8'),
            ContentType='application/json',
            Metadata={
                'record_count': str(len(data_points)),
                'generation_timestamp': timestamp.isoformat()
            }
        )
        
        print(f"Archived {len(data_points)} records to S3: {s3_key}")
        return True
        
    except Exception as e:
        print(f"S3 archive error: {str(e)}")
        # Non-critical error - DynamoDB is source of truth
        return False


def publish_metrics(success_count: int, total_count: int, duration_ms: float):
    """
    Publish custom CloudWatch metrics for monitoring
    
    Metrics:
        - TelemetryGenerated: Count of successful generations
        - GenerationFailures: Count of failures
        - GenerationDuration: Execution time in milliseconds
    """
    try:
        cloudwatch.put_metric_data(
            Namespace='WearableTelemetry/Lambda',
            MetricData=[
                {
                    'MetricName': 'TelemetryGenerated',
                    'Value': success_count,
                    'Unit': 'Count',
                    'Timestamp': datetime.utcnow()
                },
                {
                    'MetricName': 'GenerationFailures',
                    'Value': total_count - success_count,
                    'Unit': 'Count',
                    'Timestamp': datetime.utcnow()
                },
                {
                    'MetricName': 'GenerationDuration',
                    'Value': duration_ms,
                    'Unit': 'Milliseconds',
                    'Timestamp': datetime.utcnow()
                }
            ]
        )
        print("Published CloudWatch metrics successfully")
        
    except Exception as e:
        print(f"CloudWatch metrics error: {str(e)}")
        # Non-critical - don't fail Lambda execution


def lambda_handler(event, context):
    """
    Main Lambda handler - Generates telemetry for all devices
    
    Trigger: EventBridge (scheduled every 5 minutes)
    
    Returns:
        Dict with status and execution summary
    
    Error Handling:
        - Multi-level try-catch blocks
        - CloudWatch Logs for debugging
        - Custom metrics for monitoring
        - Graceful degradation (S3 failure doesn't stop DynamoDB)
    """
    # Get current device count (may have changed via environment variable)
    current_device_count = int(os.environ.get('DEVICE_COUNT', '20'))
    device_ids = get_device_ids()
    
    start_time = datetime.utcnow()
    print(f"Lambda execution started at {start_time.isoformat()}")
    print(f"Generating telemetry for {current_device_count} devices")
    
    try:
        # Step 1: Generate telemetry data for all devices
        current_timestamp = datetime.utcnow()
        data_points = []
        
        for i, device_id in enumerate(device_ids):
            try:
                device_type = DEVICE_TYPES[i % len(DEVICE_TYPES)]
                data_point = generate_telemetry_point(device_id, device_type, current_timestamp)
                data_points.append(data_point)
                
            except Exception as device_error:
                print(f"Error generating data for {device_id}: {str(device_error)}")
                # Continue with other devices
        
        if not data_points:
            raise Exception("Failed to generate any telemetry data")
        
        print(f"Generated {len(data_points)} data points")
        
        # Step 2: Store to DynamoDB (critical path)
        try:
            stored_count = store_to_dynamodb(data_points)
        except Exception as db_error:
            print(f"CRITICAL: DynamoDB storage failed: {str(db_error)}")
            raise  # Fail Lambda if DynamoDB fails
        
        # Step 3: Archive to S3 (best effort - non-critical)
        s3_success = archive_to_s3(data_points, current_timestamp)
        
        # Step 4: Publish metrics
        end_time = datetime.utcnow()
        duration_ms = (end_time - start_time).total_seconds() * 1000
        publish_metrics(stored_count, len(data_points), duration_ms)
        
        # Success response
        response = {
            'statusCode': 200,
            'body': json.dumps({
                'message': 'Telemetry generation successful',
                'devices_processed': len(data_points),
                'dynamodb_stored': stored_count,
                's3_archived': s3_success,
                'execution_time_ms': round(duration_ms, 2),
                'timestamp': current_timestamp.isoformat()
            })
        }
        
        print(f"Lambda execution completed successfully in {duration_ms:.2f}ms")
        return response
        
    except Exception as e:
        # Top-level error handler
        print(f"LAMBDA EXECUTION FAILED: {str(e)}")
        
        # Publish failure metric
        try:
            cloudwatch.put_metric_data(
                Namespace='WearableTelemetry/Lambda',
                MetricData=[{
                    'MetricName': 'LambdaExecutionFailures',
                    'Value': 1,
                    'Unit': 'Count',
                    'Timestamp': datetime.utcnow()
                }]
            )
        except:
            pass  # Best effort
        
        # Return error response
        return {
            'statusCode': 500,
            'body': json.dumps({
                'message': 'Telemetry generation failed',
                'error': str(e),
                'timestamp': datetime.utcnow().isoformat()
            })
        }


# For local testing
if __name__ == "__main__":
    # Simulate Lambda invocation
    test_event = {}
    test_context = type('Context', (), {
        'function_name': 'telemetry-generator',
        'memory_limit_in_mb': 128,
        'invoked_function_arn': 'arn:aws:lambda:us-east-1:123456789012:function:telemetry-generator'
    })()
    
    result = lambda_handler(test_event, test_context)
    print("\n" + "="*70)
    print("Test Execution Result:")
    print("="*70)
    print(json.dumps(result, indent=2))