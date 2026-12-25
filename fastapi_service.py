"""
API to send in readings from wearable devices and query them.
Readings are saved to DynamoDB and archived to S3.
"""

import hmac
import logging
import os
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Dict, Iterator, List, Optional
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Key
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request, Security
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, ConfigDict, Field, field_validator

from overview import FIELDS, overview
from records import hour_prefix, to_item, to_json_lines, to_utc, utc_now

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

AWS_REGION = os.getenv('AWS_REGION', 'us-east-1')
DYNAMODB_TABLE = os.getenv('DYNAMODB_TABLE', 'WearableDeviceTelemetry')
S3_BUCKET = os.getenv('S3_BUCKET', 'wearable-telemetry-data-demo')
# Websites allowed to call the API from a browser, separated by commas. None by default.
CORS_ORIGINS = [origin.strip() for origin in os.getenv('CORS_ORIGINS', '').split(',') if origin.strip()]
MAX_BATCH = 500
# The same page is the public demo, which has its data beside it. Served from here, it asks this API instead.
DASHBOARD = (
    (Path(__file__).parent / 'dashboard' / 'index.html')
    .read_text(encoding='utf-8')
    .replace('data-source="sample"', 'data-source="api"')
)

dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
s3_client = boto3.client('s3', region_name=AWS_REGION)
cloudwatch = boto3.client('cloudwatch', region_name=AWS_REGION)
table = dynamodb.Table(DYNAMODB_TABLE)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Table %s, bucket %s, region %s", DYNAMODB_TABLE, S3_BUCKET, AWS_REGION)
    if not os.getenv('API_KEY'):
        logger.warning("API_KEY isn't set, so every request for data will be refused")
    yield


def require_api_key(key: Optional[str] = Security(APIKeyHeader(name='X-API-Key', auto_error=False))) -> None:
    """Refuse the request unless it carries the key in API_KEY. With no key set, refuse everything."""
    expected = os.getenv('API_KEY', '')
    if not expected:
        raise HTTPException(status_code=503, detail="API_KEY isn't set on the server")
    if not key or not hmac.compare_digest(key.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key")


app = FastAPI(
    title="Wearable Telemetry API",
    description="Send in readings from Wi-R wearable devices and query them",
    version="1.2.0",
    lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-API-Key"],
)

PRIVATE = [Depends(require_api_key)]


@app.exception_handler(Exception)
async def hide_details(request: Request, error: Exception) -> JSONResponse:
    """AWS errors can name the account and its resources, so they go to the log and not to the caller."""
    return JSONResponse(status_code=500, content={"detail": "Something went wrong. The server log has the details."})


# Pydantic Models
class DeviceStatusEnum(str, Enum):
    ACTIVE = "active"
    IDLE = "idle"
    SLEEPING = "sleeping"
    CHARGING = "charging"
    OFFLINE = "offline"


class TelemetryData(BaseModel):
    """Telemetry data model with Pydantic V2 validation"""
    
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "device_id": "WIR-A1B2C3D4",
                "device_type": "fitness_tracker",
                "firmware_version": "v2.3.5",
                "timestamp": "2025-01-20T10:30:00",
                "status": "active",
                "battery_percentage": 85.5,
                "uptime_hours": 120.5,
                "heart_rate_bpm": 75.2,
                "body_temperature_c": 36.8,
                "steps_count": 150,
                "calories_burned": 6.0,
                "wir_data_rate_mbps": 5.2,
                "wir_energy_efficiency_nj_per_bit": 0.082,
                "wir_signal_strength_dbm": -35,
                "wir_connection_quality_percent": 98.5,
                "total_data_transmitted_mb": 125.3,
                "data_quality_score": 99.2,
                "anomaly_detected": False
            }
        }
    )
    
    device_id: str = Field(..., description="Unique device identifier")
    device_type: str = Field(..., description="Type of wearable device")
    firmware_version: str = Field(..., description="Device firmware version")
    timestamp: str = Field(..., description="ISO format timestamp")
    status: DeviceStatusEnum
    battery_percentage: float = Field(..., ge=0, le=100)
    uptime_hours: float = Field(..., ge=0)
    
    # Physiological metrics
    heart_rate_bpm: Optional[float] = Field(None, ge=0, le=250)
    body_temperature_c: Optional[float] = Field(None, ge=30, le=45)
    steps_count: int = Field(..., ge=0)
    calories_burned: float = Field(..., ge=0)
    
    # Wi-R metrics
    wir_data_rate_mbps: float = Field(..., ge=0)
    wir_energy_efficiency_nj_per_bit: float = Field(..., ge=0)
    wir_signal_strength_dbm: Optional[int] = Field(None, ge=-100, le=0)
    wir_connection_quality_percent: float = Field(..., ge=0, le=100)
    total_data_transmitted_mb: float = Field(..., ge=0)
    
    # Data quality
    data_quality_score: float = Field(..., ge=0, le=100)
    anomaly_detected: bool = False
    
    @field_validator('timestamp')
    @classmethod
    def store_as_utc(cls, value: str) -> str:
        """Times with an offset are converted. Times without one are taken as UTC."""
        return to_utc(value)


class BatchTelemetryData(BaseModel):
    """Several readings at once"""
    data: List[TelemetryData] = Field(..., max_length=MAX_BATCH)


class DeviceQuery(BaseModel):
    """Which device, and optionally from when to when"""
    device_id: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    limit: int = Field(100, ge=1, le=1000)

    @field_validator('start_time', 'end_time')
    @classmethod
    def compare_in_utc(cls, value: Optional[str]) -> Optional[str]:
        return to_utc(value) if value else None


# Helpers
def publish_cloudwatch_metric(metric_name: str, value: float) -> None:
    """Send a count to CloudWatch. The reading is already saved, so a failure is only logged."""
    try:
        cloudwatch.put_metric_data(
            Namespace='WearableTelemetry',
            MetricData=[{'MetricName': metric_name, 'Value': value, 'Unit': 'Count'}]
        )
    except Exception:
        logger.exception("Couldn't publish %s", metric_name)


def archive_to_s3(readings: List[Dict]) -> None:
    """Save readings to S3, one file for each hour they cover"""
    by_hour = defaultdict(list)
    for reading in readings:
        by_hour[hour_prefix(datetime.fromisoformat(reading['timestamp']))].append(reading)
    for prefix, group in by_hour.items():
        key = f"{prefix}api_{uuid4().hex}.json"
        try:
            s3_client.put_object(
                Bucket=S3_BUCKET, Key=key, Body=to_json_lines(group), ContentType='application/x-ndjson'
            )
        except Exception:
            logger.exception("Couldn't archive %d readings to %s", len(group), key)
            publish_cloudwatch_metric('ArchiveFailed', len(group))


def recent_readings(since: datetime, fields: Optional[List[str]] = None) -> Iterator[Dict]:
    """Every reading since a time, a page at a time, without scanning the whole table"""
    options = {}
    if fields:
        names = {f"#field{n}": field for n, field in enumerate(fields)}
        options = {'ProjectionExpression': ', '.join(names), 'ExpressionAttributeNames': names}
    for status in DeviceStatusEnum:
        start = {}
        while True:
            page = table.query(
                IndexName='StatusIndex',
                KeyConditionExpression=Key('status').eq(status.value) & Key('timestamp').gte(since.isoformat()),
                **options,
                **start
            )
            yield from page['Items']
            if 'LastEvaluatedKey' not in page:
                break
            start = {'ExclusiveStartKey': page['LastEvaluatedKey']}


def works(check) -> str:
    try:
        check()
        return "healthy"
    except Exception:
        logger.exception("Health check failed")
        return "unhealthy"


# Endpoints. They're plain functions, so a slow AWS call doesn't hold up other requests.
@app.get("/")
def root():
    """Whether the service is running"""
    return {
        "service": "Wearable Telemetry API",
        "status": "operational",
        "version": app.version,
        "timestamp": utc_now().isoformat()
    }


@app.get("/health")
def health_check():
    """Whether the service can reach DynamoDB and S3"""
    return {
        "api": "healthy",
        "dynamodb": works(table.load),
        "s3": works(lambda: s3_client.head_bucket(Bucket=S3_BUCKET)),
        "timestamp": utc_now().isoformat()
    }


@app.post("/telemetry/ingest", status_code=201, dependencies=PRIVATE)
def ingest_telemetry(telemetry: TelemetryData, background_tasks: BackgroundTasks):
    """Save one reading"""
    reading = telemetry.model_dump(mode='json')
    table.put_item(Item=to_item(reading))

    background_tasks.add_task(archive_to_s3, [reading])
    background_tasks.add_task(publish_cloudwatch_metric, 'TelemetryIngested', 1)
    if telemetry.anomaly_detected:
        background_tasks.add_task(publish_cloudwatch_metric, 'AnomalyDetected', 1)

    return {
        "status": "success",
        "message": "Telemetry data ingested successfully",
        "device_id": telemetry.device_id,
        "timestamp": telemetry.timestamp
    }


@app.post("/telemetry/batch", status_code=201, dependencies=PRIVATE)
def ingest_batch_telemetry(batch: BatchTelemetryData, background_tasks: BackgroundTasks):
    """Save up to 500 readings. Sending the same batch again replaces them, so it's safe to retry."""
    readings = [telemetry.model_dump(mode='json') for telemetry in batch.data]
    # A batch can hold the same device and time twice; the last one wins
    with table.batch_writer(overwrite_by_pkeys=['device_id', 'timestamp']) as writer:
        for reading in readings:
            writer.put_item(Item=to_item(reading))

    if readings:
        background_tasks.add_task(archive_to_s3, readings)
        background_tasks.add_task(publish_cloudwatch_metric, 'TelemetryIngested', len(readings))
        anomalies = sum(reading['anomaly_detected'] for reading in readings)
        if anomalies:
            background_tasks.add_task(publish_cloudwatch_metric, 'AnomalyDetected', anomalies)

    return {"status": "completed", "total": len(readings)}


@app.post("/telemetry/query", dependencies=PRIVATE)
def query_telemetry(query: DeviceQuery):
    """A device's readings, newest first"""
    condition = Key('device_id').eq(query.device_id)
    if query.start_time and query.end_time:
        if query.start_time > query.end_time:
            raise HTTPException(status_code=422, detail="start_time is after end_time")
        condition &= Key('timestamp').between(query.start_time, query.end_time)
    elif query.start_time:
        condition &= Key('timestamp').gte(query.start_time)
    elif query.end_time:
        condition &= Key('timestamp').lte(query.end_time)

    items = table.query(KeyConditionExpression=condition, Limit=query.limit, ScanIndexForward=False)['Items']
    return {"device_id": query.device_id, "count": len(items), "data": items}


@app.get("/devices/active", dependencies=PRIVATE)
def get_active_devices(minutes: int = Query(15, ge=1, le=1440)):
    """Devices whose newest reading in the last few minutes says they're active"""
    newest: Dict[str, Dict] = {}
    for item in recent_readings(utc_now() - timedelta(minutes=minutes)):
        seen = newest.get(item['device_id'])
        if seen is None or item['timestamp'] > seen['timestamp']:
            newest[item['device_id']] = item
    active = [item for item in newest.values() if item['status'] == DeviceStatusEnum.ACTIVE.value]
    return {"active_device_count": len(active), "devices": active}


@app.get("/metrics/summary", dependencies=PRIVATE)
def get_metrics_summary(hours: int = Query(24, ge=1, le=168)):
    """Averages and anomalies over the last day, or up to a week. Counts every reading in that time."""
    devices = set()
    total = anomalies = 0
    battery = quality = 0.0
    fields = ['device_id', 'battery_percentage', 'wir_connection_quality_percent', 'anomaly_detected']
    for item in recent_readings(utc_now() - timedelta(hours=hours), fields):
        total += 1
        devices.add(item['device_id'])
        battery += float(item['battery_percentage'])
        quality += float(item['wir_connection_quality_percent'])
        # Rows saved by older versions hold the text "True"
        anomalies += item.get('anomaly_detected') in (True, 'True')

    summary = {"hours": hours, "total_records": total, "timestamp": utc_now().isoformat()}
    if not total:
        return {**summary, "message": "No data available"}
    return {
        **summary,
        "unique_devices": len(devices),
        "average_battery_percent": round(battery / total, 2),
        "average_connection_quality": round(quality / total, 2),
        "anomalies_detected": anomalies
    }


@app.get("/metrics/overview", dependencies=PRIVATE)
def get_overview(hours: int = Query(24, ge=1, le=168)):
    """What the dashboard shows: totals, how they changed over time, and each device's newest reading"""
    now = utc_now()
    return overview(recent_readings(now - timedelta(hours=hours), FIELDS), hours, now)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard():
    """The dashboard page. It holds no data: it asks for the API key, then calls /metrics/overview."""
    return HTMLResponse(DASHBOARD, headers={
        # The page can only talk to this API, so the key can't be sent anywhere else
        'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                   "connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'; "
                                   "frame-ancestors 'none'",
        'Cache-Control': 'no-cache'
    })


# Run with: uvicorn fastapi_service:app --reload
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.getenv('API_HOST', '127.0.0.1'), port=int(os.getenv('API_PORT', '8000')))
