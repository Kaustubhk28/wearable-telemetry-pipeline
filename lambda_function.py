"""
AWS Lambda function that writes one new reading per device each time it runs.
EventBridge starts it every 5 minutes.

Uses only the standard library and boto3, which Lambda already has, so the
package is this file and records.py.

A run can safely be repeated: readings are stamped with the scheduled time, so
running the same event twice replaces them instead of adding a second set.
"""

import json
import os
import random
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import boto3
from boto3.dynamodb.conditions import Key

from records import device_profile, fleet, hour_prefix, to_item, to_json_lines, to_utc, utc_now

try:
    # On your own computer, settings come from .env. Lambda sets them itself.
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

AWS_REGION = os.environ.get("AWS_REGION", "us-east-1")
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "WearableDeviceTelemetry")
S3_BUCKET = os.environ.get("S3_BUCKET", "wearable-telemetry-data-demo")

# Created once and reused while Lambda keeps the function warm
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
s3_client = boto3.client("s3", region_name=AWS_REGION)
cloudwatch = boto3.client("cloudwatch", region_name=AWS_REGION)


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


def last_reading(device_id: str, before: datetime) -> Optional[Dict]:
    """The device's newest reading before this time, or None if it's new."""
    page = dynamodb.Table(DYNAMODB_TABLE).query(
        KeyConditionExpression=Key("device_id").eq(device_id) & Key("timestamp").lt(before.isoformat()),
        ScanIndexForward=False,
        Limit=1,
    )
    return page["Items"][0] if page["Items"] else None


def generate_telemetry_point(
    device_id: str, device_type: str, timestamp: datetime, last: Optional[Dict] = None
) -> Dict:
    """One reading. Battery, uptime and data sent carry on from the device's last one."""
    profile = device_profile(device_id)
    status = get_device_status(timestamp.hour)
    wir = generate_wir_metrics(status)

    if last:
        elapsed = timestamp - datetime.fromisoformat(last["timestamp"])
        battery = float(last["battery_percentage"])
        uptime_hours = float(last["uptime_hours"]) + elapsed / timedelta(hours=1)
        data_sent_mb = float(last["total_data_transmitted_mb"])
    else:
        battery, uptime_hours, data_sent_mb = profile["first_battery"], profile["first_uptime_hours"], 0.0

    battery = calculate_battery_drain(battery, status, wir["wir_data_rate_mbps"])
    data_sent_mb += wir["wir_data_rate_mbps"] * 5 / 60

    if status == "active":
        steps = random.randint(50, 200)
        temperature = profile["base_temp"] + random.uniform(0.2, 0.8)
    else:
        steps = random.randint(0, 20) if status == "idle" else 0
        temperature = profile["base_temp"] + random.uniform(-0.2, 0.3)
    offline = status == "offline"

    return {
        "device_id": device_id,
        "device_type": device_type,
        "firmware_version": profile["firmware_version"],
        "timestamp": timestamp.isoformat(),
        "status": status,
        "battery_percentage": round(battery, 2),
        "uptime_hours": round(uptime_hours, 2),
        "heart_rate_bpm": generate_heart_rate(profile["base_heart_rate"], status),
        "body_temperature_c": None if offline else round(temperature, 2),
        "steps_count": steps,
        "calories_burned": round(steps * 0.04, 2),
        **wir,
        "total_data_transmitted_mb": round(data_sent_mb, 2),
        "data_quality_score": 0.0 if offline else round(random.uniform(95.0, 100.0), 2),
        "anomaly_detected": random.random() < 0.01,
    }


def store_to_dynamodb(data_points: List[Dict]) -> int:
    """Save the readings and return how many. The batch writer splits them into groups of 25 and retries."""
    with dynamodb.Table(DYNAMODB_TABLE).batch_writer() as writer:
        for point in data_points:
            writer.put_item(Item=to_item(point))
    return len(data_points)


def archive_to_s3(data_points: List[Dict], timestamp: datetime) -> str:
    """Save the readings as one file, one JSON object per line, and return its key."""
    key = f"{hour_prefix(timestamp)}batch_{timestamp:%Y%m%d_%H%M%S}.json"
    s3_client.put_object(
        Bucket=S3_BUCKET, Key=key, Body=to_json_lines(data_points), ContentType="application/x-ndjson"
    )
    return key


def publish_metrics(stored: int, duration_ms: float) -> None:
    """Send the run's numbers to CloudWatch. The readings are already saved, so a failure is only logged."""
    try:
        cloudwatch.put_metric_data(
            Namespace="WearableTelemetry/Lambda",
            MetricData=[
                {"MetricName": "TelemetryGenerated", "Value": stored, "Unit": "Count"},
                {"MetricName": "GenerationDuration", "Value": duration_ms, "Unit": "Milliseconds"},
            ],
        )
    except Exception as error:
        print(f"Couldn't publish metrics: {error}")


def lambda_handler(event, context) -> Dict:
    """Write one reading per device.

    Errors aren't caught here on purpose: Lambda then counts the run as failed,
    which sets off the alarm and makes Lambda try the same event again.
    """
    started = time.monotonic()
    scheduled = (event or {}).get("time")
    timestamp = datetime.fromisoformat(to_utc(scheduled)) if scheduled else utc_now()

    data_points = [
        generate_telemetry_point(**device, timestamp=timestamp, last=last_reading(device["device_id"], timestamp))
        for device in fleet(int(os.environ.get("DEVICE_COUNT", "20")))
    ]
    stored = store_to_dynamodb(data_points)
    key = archive_to_s3(data_points, timestamp)

    duration_ms = round((time.monotonic() - started) * 1000, 2)
    publish_metrics(stored, duration_ms)
    result = {
        "message": "Telemetry generation successful",
        "devices_processed": len(data_points),
        "dynamodb_stored": stored,
        "s3_key": key,
        "execution_time_ms": duration_ms,
        "timestamp": timestamp.isoformat(),
    }
    print(json.dumps(result))
    return {"statusCode": 200, "body": json.dumps(result)}


if __name__ == "__main__":
    print(json.dumps(lambda_handler({}, None), indent=2))
