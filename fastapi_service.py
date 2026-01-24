"""
FastAPI Microservice for Wearable Device Telemetry Ingestion
Real-time data ingestion API with DynamoDB storage and monitoring
Updated for Pydantic V2 and modern FastAPI patterns
"""

from fastapi import FastAPI, HTTPException, BackgroundTasks, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator, ConfigDict
from contextlib import asynccontextmanager
from typing import List, Optional, Dict
from datetime import datetime
import boto3
from boto3.dynamodb.conditions import Key
import os
import json
import logging
from enum import Enum
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# AWS Configuration
AWS_REGION = os.getenv('AWS_REGION', 'us-east-1')
DYNAMODB_TABLE = os.getenv('DYNAMODB_TABLE', 'WearableDeviceTelemetry')
S3_BUCKET = os.getenv('S3_BUCKET', 'wearable-telemetry-data-demo')

# Initialize AWS clients
dynamodb = boto3.resource('dynamodb', region_name=AWS_REGION)
s3_client = boto3.client('s3', region_name=AWS_REGION)
cloudwatch = boto3.client('cloudwatch', region_name=AWS_REGION)
table = dynamodb.Table(DYNAMODB_TABLE)


# Lifespan context manager for startup/shutdown events
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    logger.info("Starting Wearable Telemetry API")
    logger.info(f"DynamoDB Table: {DYNAMODB_TABLE}")
    logger.info(f"S3 Bucket: {S3_BUCKET}")
    logger.info(f"AWS Region: {AWS_REGION}")
    yield
    # Shutdown
    logger.info("Shutting down Wearable Telemetry API")


# Initialize FastAPI app
app = FastAPI(
    title="Wearable Telemetry API",
    description="Real-time telemetry ingestion for Wi-R enabled wearable devices",
    version="1.0.0",
    lifespan=lifespan
)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure appropriately for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
    def validate_timestamp(cls, v: str) -> str:
        """Validate timestamp is in ISO 8601 format"""
        try:
            datetime.fromisoformat(v)
            return v
        except ValueError:
            raise ValueError('Invalid ISO format timestamp')


class BatchTelemetryData(BaseModel):
    """Batch telemetry data model"""
    data: List[TelemetryData]


class DeviceQuery(BaseModel):
    """Device query parameters model"""
    device_id: str
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    limit: int = Field(100, ge=1, le=1000)


# Helper Functions
def publish_cloudwatch_metric(metric_name: str, value: float, unit: str = 'Count'):
    """Publish custom metrics to CloudWatch"""
    try:
        cloudwatch.put_metric_data(
            Namespace='WearableTelemetry',
            MetricData=[
                {
                    'MetricName': metric_name,
                    'Value': value,
                    'Unit': unit,
                    'Timestamp': datetime.now()
                }
            ]
        )
    except Exception as e:
        logger.error(f"Failed to publish CloudWatch metric: {e}")


def store_to_dynamodb(data: TelemetryData):
    """Store telemetry data to DynamoDB"""
    try:
        item = data.model_dump()
        # Convert floats to strings for DynamoDB Decimal compatibility
        item = {k: (str(v) if isinstance(v, float) else v) 
                for k, v in item.items() if v is not None}
        
        table.put_item(Item=item)
        return True
    except Exception as e:
        logger.error(f"DynamoDB write error: {e}")
        raise


def archive_to_s3(data: Dict, background: bool = True):
    """Archive raw telemetry data to S3"""
    try:
        timestamp = datetime.fromisoformat(data['timestamp'])
        s3_key = f"realtime/year={timestamp.year}/month={timestamp.month:02d}/day={timestamp.day:02d}/hour={timestamp.hour:02d}/{data['device_id']}_{timestamp.isoformat()}.json"
        
        s3_client.put_object(
            Bucket=S3_BUCKET,
            Key=s3_key,
            Body=json.dumps(data).encode('utf-8'),
            ContentType='application/json'
        )
        logger.info(f"Archived to S3: {s3_key}")
    except Exception as e:
        logger.error(f"S3 archive error: {e}")


# API Endpoints
@app.get("/")
async def root():
    """Health check endpoint"""
    return {
        "service": "Wearable Telemetry API",
        "status": "operational",
        "version": "1.0.0",
        "timestamp": datetime.now().isoformat()
    }


@app.get("/health")
async def health_check():
    """Detailed health check"""
    health_status = {
        "api": "healthy",
        "dynamodb": "unknown",
        "s3": "unknown",
        "timestamp": datetime.now().isoformat()
    }
    
    # Check DynamoDB
    try:
        table.table_status
        health_status["dynamodb"] = "healthy"
    except Exception as e:
        health_status["dynamodb"] = f"unhealthy: {str(e)}"
    
    # Check S3
    try:
        s3_client.head_bucket(Bucket=S3_BUCKET)
        health_status["s3"] = "healthy"
    except Exception as e:
        health_status["s3"] = f"unhealthy: {str(e)}"
    
    return health_status


@app.post("/telemetry/ingest", status_code=201)
async def ingest_telemetry(
    telemetry: TelemetryData,
    background_tasks: BackgroundTasks
):
    """
    Ingest single telemetry data point
    """
    try:
        # Store to DynamoDB
        store_to_dynamodb(telemetry)
        
        # Archive to S3 in background
        background_tasks.add_task(archive_to_s3, telemetry.model_dump())
        
        # Publish metrics
        background_tasks.add_task(
            publish_cloudwatch_metric,
            'TelemetryIngested',
            1.0
        )
        
        if telemetry.anomaly_detected:
            background_tasks.add_task(
                publish_cloudwatch_metric,
                'AnomalyDetected',
                1.0
            )
        
        logger.info(f"Ingested telemetry from device: {telemetry.device_id}")
        
        return {
            "status": "success",
            "message": "Telemetry data ingested successfully",
            "device_id": telemetry.device_id,
            "timestamp": telemetry.timestamp
        }
        
    except Exception as e:
        logger.error(f"Ingestion error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/telemetry/batch", status_code=201)
async def ingest_batch_telemetry(
    batch: BatchTelemetryData,
    background_tasks: BackgroundTasks
):
    """
    Ingest multiple telemetry data points in batch
    """
    try:
        success_count = 0
        failed_count = 0
        
        for telemetry in batch.data:
            try:
                store_to_dynamodb(telemetry)
                background_tasks.add_task(archive_to_s3, telemetry.model_dump())
                success_count += 1
            except Exception as e:
                logger.error(f"Failed to ingest data point: {e}")
                failed_count += 1
        
        # Publish batch metrics
        background_tasks.add_task(
            publish_cloudwatch_metric,
            'BatchTelemetryIngested',
            float(success_count)
        )
        
        logger.info(f"Batch ingestion: {success_count} success, {failed_count} failed")
        
        return {
            "status": "completed",
            "total": len(batch.data),
            "successful": success_count,
            "failed": failed_count
        }
        
    except Exception as e:
        logger.error(f"Batch ingestion error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/telemetry/query")
async def query_telemetry(query: DeviceQuery):
    """
    Query telemetry data for a specific device
    """
    try:
        # Build query parameters
        key_condition = Key('device_id').eq(query.device_id)
        
        if query.start_time and query.end_time:
            key_condition &= Key('timestamp').between(
                query.start_time,
                query.end_time
            )
        elif query.start_time:
            key_condition &= Key('timestamp').gte(query.start_time)
        
        # Query DynamoDB
        response = table.query(
            KeyConditionExpression=key_condition,
            Limit=query.limit,
            ScanIndexForward=False  # Most recent first
        )
        
        items = response.get('Items', [])
        
        return {
            "device_id": query.device_id,
            "count": len(items),
            "data": items
        }
        
    except Exception as e:
        logger.error(f"Query error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/devices/active")
async def get_active_devices():
    """
    Get list of currently active devices
    """
    try:
        # Query using GSI on status
        response = table.query(
            IndexName='StatusIndex',
            KeyConditionExpression=Key('status').eq('active'),
            Limit=100
        )
        
        devices = {}
        for item in response.get('Items', []):
            device_id = item.get('device_id')
            if device_id:
                if device_id not in devices:
                    devices[device_id] = item
                else:
                    # Keep most recent
                    if item.get('timestamp', '') > devices[device_id].get('timestamp', ''):
                        devices[device_id] = item
        
        return {
            "active_device_count": len(devices),
            "devices": list(devices.values())
        }
        
    except Exception as e:
        logger.error(f"Active devices query error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/metrics/summary")
async def get_metrics_summary():
    """
    Get summary metrics across all devices
    """
    try:
        # This is a simplified version - in production, use aggregated data
        response = table.scan(Limit=1000)
        items = response.get('Items', [])
        
        if not items:
            return {"message": "No data available"}
        
        # Calculate summary metrics
        total_devices = len(set(item.get('device_id') for item in items))
        avg_battery = sum(float(item.get('battery_percentage', 0)) for item in items) / len(items)
        avg_connection_quality = sum(float(item.get('wir_connection_quality_percent', 0)) for item in items) / len(items)
        anomaly_count = sum(1 for item in items if item.get('anomaly_detected') == 'True' or item.get('anomaly_detected') == True)
        
        return {
            "total_records": len(items),
            "unique_devices": total_devices,
            "average_battery_percent": round(avg_battery, 2),
            "average_connection_quality": round(avg_connection_quality, 2),
            "anomalies_detected": anomaly_count,
            "timestamp": datetime.now().isoformat()
        }
        
    except Exception as e:
        logger.error(f"Metrics summary error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# Run with: uvicorn fastapi_service:app --reload --host 0.0.0.0 --port 8000
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)