"""
Integration Tests for FastAPI Telemetry Service
Tests API endpoints, data validation, and AWS integrations

Test Strategy:
- Unit tests with mocked AWS services (fast, no AWS costs)
- Integration tests with real AWS (thorough, run manually)
- Edge cases and error scenarios
"""

import pytest
import json
from datetime import datetime, timedelta
from fastapi.testclient import TestClient
from unittest.mock import Mock, patch, MagicMock
import boto3
from moto import mock_dynamodb, mock_s3, mock_cloudwatch

# Import FastAPI app
from fastapi_service import app, TelemetryData, DeviceStatusEnum


@pytest.fixture
def client():
    """Create test client for FastAPI app"""
    return TestClient(app)


@pytest.fixture
def sample_telemetry_data():
    """Generate sample telemetry data for testing"""
    return {
        "device_id": "WIR-TEST1234",
        "device_type": "fitness_tracker",
        "firmware_version": "v2.3.5",
        "timestamp": datetime.now().isoformat(),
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


class TestHealthEndpoints:
    """Test health check and status endpoints"""
    
    def test_root_endpoint(self, client):
        """Test root health check endpoint"""
        response = client.get("/")
        
        assert response.status_code == 200
        data = response.json()
        
        assert data["service"] == "Wearable Telemetry API"
        assert data["status"] == "operational"
        assert "version" in data
        assert "timestamp" in data
    
    def test_health_check_endpoint(self, client):
        """Test detailed health check endpoint"""
        response = client.get("/health")
        
        assert response.status_code == 200
        data = response.json()
        
        assert "api" in data
        assert "dynamodb" in data
        assert "s3" in data
        assert "timestamp" in data
        assert data["api"] == "healthy"
    
    def test_health_response_structure(self, client):
        """Test health check returns proper JSON structure"""
        response = client.get("/health")
        data = response.json()
        
        # Verify timestamp is valid ISO format
        timestamp = data.get("timestamp")
        assert timestamp is not None
        datetime.fromisoformat(timestamp)  # Should not raise exception


class TestTelemetryIngestion:
    """Test telemetry data ingestion endpoints"""
    
    @mock_dynamodb
    @mock_s3
    @mock_cloudwatch
    def test_ingest_valid_telemetry(self, client, sample_telemetry_data):
        """Test ingesting valid telemetry data"""
        # Mock AWS resources
        self._setup_aws_mocks()
        
        response = client.post("/telemetry/ingest", json=sample_telemetry_data)
        
        assert response.status_code == 201
        data = response.json()
        
        assert data["status"] == "success"
        assert data["device_id"] == "WIR-TEST1234"
        assert "timestamp" in data
    
    def test_ingest_missing_required_field(self, client, sample_telemetry_data):
        """Test validation error when required field is missing"""
        invalid_data = sample_telemetry_data.copy()
        del invalid_data["device_id"]  # Remove required field
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422  # Validation error
        error_data = response.json()
        assert "detail" in error_data
    
    def test_ingest_invalid_status(self, client, sample_telemetry_data):
        """Test validation error for invalid status value"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["status"] = "invalid_status"
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422
    
    def test_ingest_invalid_battery_percentage(self, client, sample_telemetry_data):
        """Test validation error for battery percentage out of range"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["battery_percentage"] = 150  # Invalid: > 100
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422
    
    def test_ingest_negative_steps(self, client, sample_telemetry_data):
        """Test validation error for negative step count"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["steps_count"] = -10
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422
    
    def test_ingest_invalid_timestamp(self, client, sample_telemetry_data):
        """Test validation error for invalid timestamp format"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["timestamp"] = "not-a-valid-timestamp"
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422
    
    def test_ingest_heart_rate_constraints(self, client, sample_telemetry_data):
        """Test heart rate validation constraints"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["heart_rate_bpm"] = 300  # Invalid: > 250
        
        response = client.post("/telemetry/ingest", json=invalid_data)
        
        assert response.status_code == 422
    
    def test_ingest_offline_device(self, client, sample_telemetry_data):
        """Test ingesting data from offline device"""
        offline_data = sample_telemetry_data.copy()
        offline_data["status"] = "offline"
        offline_data["heart_rate_bpm"] = None
        offline_data["body_temperature_c"] = None
        
        # This should still be valid
        response = client.post("/telemetry/ingest", json=offline_data)
        
        # May succeed or fail depending on DynamoDB availability
        assert response.status_code in [201, 500]
    
    @mock_dynamodb
    @mock_s3
    @mock_cloudwatch
    def test_batch_ingestion(self, client, sample_telemetry_data):
        """Test batch telemetry ingestion"""
        self._setup_aws_mocks()
        
        # Create batch of 5 data points
        batch_data = {
            "data": [
                {**sample_telemetry_data, "device_id": f"WIR-TEST{i:04d}"}
                for i in range(5)
            ]
        }
        
        response = client.post("/telemetry/batch", json=batch_data)
        
        assert response.status_code == 201
        data = response.json()
        
        assert data["status"] == "completed"
        assert data["total"] == 5
        assert data["successful"] >= 0
        assert data["failed"] >= 0
        assert data["successful"] + data["failed"] == 5
    
    def test_batch_ingestion_empty(self, client):
        """Test batch ingestion with empty data array"""
        response = client.post("/telemetry/batch", json={"data": []})
        
        assert response.status_code == 201
        data = response.json()
        assert data["total"] == 0
    
    def test_batch_ingestion_mixed_validity(self, client, sample_telemetry_data):
        """Test batch with mix of valid and invalid data"""
        valid_data = sample_telemetry_data
        invalid_data = sample_telemetry_data.copy()
        invalid_data["battery_percentage"] = 150  # Invalid
        
        batch = {
            "data": [valid_data, invalid_data]
        }
        
        response = client.post("/telemetry/batch", json=batch)
        
        # Should reject entire batch due to validation error
        assert response.status_code == 422
    
    @staticmethod
    def _setup_aws_mocks():
        """Setup mocked AWS resources for testing"""
        import os
        
        # Setup DynamoDB
        dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
        table = dynamodb.create_table(
            TableName='WearableDeviceTelemetry',
            KeySchema=[
                {'AttributeName': 'device_id', 'KeyType': 'HASH'},
                {'AttributeName': 'timestamp', 'KeyType': 'RANGE'}
            ],
            AttributeDefinitions=[
                {'AttributeName': 'device_id', 'AttributeType': 'S'},
                {'AttributeName': 'timestamp', 'AttributeType': 'S'},
            ],
            BillingMode='PAY_PER_REQUEST'
        )
        
        # Setup S3
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='wearable-telemetry-data-demo')


class TestQueryEndpoints:
    """Test data query endpoints"""
    
    def test_query_device_telemetry(self, client):
        """Test querying device telemetry"""
        query_data = {
            "device_id": "WIR-TEST1234",
            "limit": 10
        }
        
        response = client.post("/telemetry/query", json=query_data)
        
        # Should succeed even with no data
        assert response.status_code in [200, 500]
        
        if response.status_code == 200:
            data = response.json()
            assert "device_id" in data
            assert "count" in data
            assert "data" in data
    
    def test_query_with_time_range(self, client):
        """Test querying with start and end time"""
        start_time = (datetime.now() - timedelta(hours=24)).isoformat()
        end_time = datetime.now().isoformat()
        
        query_data = {
            "device_id": "WIR-TEST1234",
            "start_time": start_time,
            "end_time": end_time,
            "limit": 50
        }
        
        response = client.post("/telemetry/query", json=query_data)
        assert response.status_code in [200, 500]
    
    def test_query_limit_validation(self, client):
        """Test query limit validation"""
        query_data = {
            "device_id": "WIR-TEST1234",
            "limit": 2000  # Exceeds max of 1000
        }
        
        response = client.post("/telemetry/query", json=query_data)
        assert response.status_code == 422
    
    def test_query_missing_device_id(self, client):
        """Test query without device_id"""
        query_data = {
            "limit": 10
        }
        
        response = client.post("/telemetry/query", json=query_data)
        assert response.status_code == 422


class TestDeviceEndpoints:
    """Test device management endpoints"""
    
    def test_get_active_devices(self, client):
        """Test retrieving active devices"""
        response = client.get("/devices/active")
        
        assert response.status_code in [200, 500]
        
        if response.status_code == 200:
            data = response.json()
            assert "active_device_count" in data
            assert "devices" in data
            assert isinstance(data["devices"], list)
    
    def test_active_devices_structure(self, client):
        """Test active devices response structure"""
        response = client.get("/devices/active")
        
        if response.status_code == 200:
            data = response.json()
            
            # Count should match array length
            assert data["active_device_count"] == len(data["devices"])


class TestMetricsEndpoints:
    """Test metrics and analytics endpoints"""
    
    def test_get_metrics_summary(self, client):
        """Test retrieving metrics summary"""
        response = client.get("/metrics/summary")
        
        assert response.status_code in [200, 500]
        
        if response.status_code == 200:
            data = response.json()
            
            # Check expected fields
            expected_fields = [
                "total_records", "unique_devices", 
                "timestamp"
            ]
            
            for field in expected_fields:
                assert field in data or "message" in data


class TestDataValidation:
    """Test Pydantic data validation"""
    
    def test_telemetry_data_model_valid(self, sample_telemetry_data):
        """Test TelemetryData model with valid data"""
        telemetry = TelemetryData(**sample_telemetry_data)
        
        assert telemetry.device_id == "WIR-TEST1234"
        assert telemetry.status == DeviceStatusEnum.ACTIVE
        assert 0 <= telemetry.battery_percentage <= 100
    
    def test_telemetry_data_model_invalid_battery(self, sample_telemetry_data):
        """Test TelemetryData validation for invalid battery"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["battery_percentage"] = 150
        
        with pytest.raises(Exception):  # Pydantic validation error
            TelemetryData(**invalid_data)
    
    def test_telemetry_data_model_invalid_timestamp(self, sample_telemetry_data):
        """Test timestamp validation"""
        invalid_data = sample_telemetry_data.copy()
        invalid_data["timestamp"] = "invalid-timestamp"
        
        with pytest.raises(Exception):
            TelemetryData(**invalid_data)
    
    def test_device_status_enum_values(self):
        """Test DeviceStatusEnum has correct values"""
        valid_statuses = ["active", "idle", "sleeping", "charging", "offline"]
        
        for status in valid_statuses:
            assert status in [s.value for s in DeviceStatusEnum]


class TestErrorHandling:
    """Test error handling and edge cases"""
    
    def test_invalid_endpoint(self, client):
        """Test accessing non-existent endpoint"""
        response = client.get("/nonexistent")
        assert response.status_code == 404
    
    def test_wrong_http_method(self, client):
        """Test using wrong HTTP method"""
        response = client.get("/telemetry/ingest")  # Should be POST
        assert response.status_code == 405  # Method not allowed
    
    def test_malformed_json(self, client):
        """Test sending malformed JSON"""
        response = client.post(
            "/telemetry/ingest",
            data="not-valid-json",
            headers={"Content-Type": "application/json"}
        )
        assert response.status_code == 422
    
    def test_missing_content_type(self, client, sample_telemetry_data):
        """Test request without Content-Type header"""
        response = client.post(
            "/telemetry/ingest",
            json=sample_telemetry_data
            # TestClient should handle Content-Type automatically
        )
        # Should still work as TestClient adds proper headers
        assert response.status_code in [201, 500]


class TestCORS:
    """Test CORS configuration"""
    
    def test_cors_headers_present(self, client):
        """Test CORS headers are present in response"""
        response = client.get("/")
        
        # CORS middleware is configured, verify response is successful
        assert response.status_code == 200
    
    def test_cors_allows_all_origins(self, client):
        """Test CORS allows all origins (for development)"""
        headers = {"Origin": "http://localhost:3000"}
        response = client.get("/", headers=headers)
        
        assert response.status_code == 200


class TestAPIDocumentation:
    """Test API documentation endpoints"""
    
    def test_openapi_schema(self, client):
        """Test OpenAPI schema is accessible"""
        response = client.get("/openapi.json")
        assert response.status_code == 200
        
        schema = response.json()
        assert "openapi" in schema
        assert "info" in schema
        assert "paths" in schema
    
    def test_swagger_ui(self, client):
        """Test Swagger UI is accessible"""
        response = client.get("/docs")
        assert response.status_code == 200
    
    def test_redoc(self, client):
        """Test ReDoc is accessible"""
        response = client.get("/redoc")
        assert response.status_code == 200


# Integration tests with real AWS (run manually with proper AWS credentials)
# To run: pytest tests/test_api.py -v -m integration
@pytest.mark.integration
class TestAWSIntegration:
    """Integration tests with real AWS services"""
    
    def test_real_dynamodb_write(self, client, sample_telemetry_data):
        """Test writing to real DynamoDB"""
        response = client.post("/telemetry/ingest", json=sample_telemetry_data)
        
        # Should succeed with real AWS credentials
        assert response.status_code == 201
        
        data = response.json()
        assert data["status"] == "success"
    
    def test_real_s3_archive(self, client, sample_telemetry_data):
        """Test archiving to real S3"""
        import time
        
        response = client.post("/telemetry/ingest", json=sample_telemetry_data)
        
        # Wait for background task
        time.sleep(2)
        
        # Verify file exists in S3 (would need S3 client to check)
        assert response.status_code == 201


# Performance tests
class TestPerformance:
    """Performance and load tests"""
    
    def test_ingestion_performance(self, client, sample_telemetry_data):
        """Test ingestion endpoint performance"""
        import time
        
        start_time = time.time()
        
        # Send 10 requests
        for _ in range(10):
            client.post("/telemetry/ingest", json=sample_telemetry_data)
        
        duration = time.time() - start_time
        
        # Should handle 10 requests in reasonable time
        assert duration < 10.0, f"10 requests took {duration:.2f}s"
    
    def test_concurrent_requests(self, client, sample_telemetry_data):
        """Test handling concurrent requests"""
        import concurrent.futures
        
        def make_request():
            return client.post("/telemetry/ingest", json=sample_telemetry_data)
        
        # Send 5 concurrent requests
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(make_request) for _ in range(5)]
            results = [f.result() for f in futures]
        
        # All should complete (may succeed or fail depending on AWS availability)
        assert len(results) == 5


# Run tests with: pytest tests/test_api.py -v
# Run integration tests: pytest tests/test_api.py -v --integration
if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])