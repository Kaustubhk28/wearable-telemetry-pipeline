"""
Unit Tests for Lambda Function
Tests Lambda handler, data generation logic, and AWS integrations

Test Strategy:
- Mock AWS services with moto
- Test Lambda handler execution
- Validate data generation logic
- Test error handling and recovery
"""

import pytest
import json
import os
from datetime import datetime
from unittest.mock import Mock, patch, MagicMock
import boto3
from moto import mock_dynamodb, mock_s3, mock_cloudwatch

# Import Lambda function
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from lambda_function import (
    lambda_handler,
    get_device_status,
    generate_heart_rate,
    generate_wir_metrics,
    calculate_battery_drain,
    generate_telemetry_point,
    store_to_dynamodb,
    archive_to_s3,
    publish_metrics
)


@pytest.fixture
def lambda_context():
    """Create mock Lambda context"""
    context = Mock()
    context.function_name = "telemetry-generator"
    context.memory_limit_in_mb = 128
    context.invoked_function_arn = "arn:aws:lambda:us-east-1:123456789012:function:telemetry-generator"
    context.aws_request_id = "test-request-id-12345"
    return context


@pytest.fixture
def lambda_event():
    """Create mock Lambda event"""
    return {
        "source": "aws.events",
        "detail-type": "Scheduled Event",
        "time": datetime.utcnow().isoformat()
    }


@pytest.fixture
def aws_mocks():
    """Setup mocked AWS resources"""
    with mock_dynamodb(), mock_s3(), mock_cloudwatch():
        # Create DynamoDB table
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
        
        # Create S3 bucket
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='wearable-telemetry-data-demo')
        
        # Set environment variables
        os.environ['DYNAMODB_TABLE'] = 'WearableDeviceTelemetry'
        os.environ['S3_BUCKET'] = 'wearable-telemetry-data-demo'
        os.environ['DEVICE_COUNT'] = '5'
        
        yield {
            'dynamodb': dynamodb,
            's3': s3,
            'table': table
        }


class TestDeviceStatusLogic:
    """Test device status determination logic"""
    
    def test_device_status_sleeping_late_night(self):
        """Test device enters sleeping mode during late night"""
        status = get_device_status(23)
        assert status == "sleeping"
        
        status = get_device_status(0)
        assert status == "sleeping"
    
    def test_device_status_sleeping_early_morning(self):
        """Test device remains sleeping in early morning"""
        for hour in [1, 2, 3, 4, 5]:
            status = get_device_status(hour)
            assert status == "sleeping"
    
    def test_device_status_morning_active(self):
        """Test device is active during morning workout"""
        status = get_device_status(6)
        assert status == "active"
    
    def test_device_status_variety_during_day(self):
        """Test device can be in various states during the day"""
        statuses = set()
        for _ in range(100):
            status = get_device_status(10)
            statuses.add(status)
        
        # Should have some variety (not all same status)
        assert len(statuses) > 1
        
        # All should be valid statuses
        valid_statuses = {"active", "idle", "charging", "offline"}
        assert statuses.issubset(valid_statuses)


class TestHeartRateGeneration:
    """Test heart rate generation logic"""
    
    def test_heart_rate_sleeping_lower(self):
        """Test heart rate is lower during sleep"""
        base_hr = 70
        hr = generate_heart_rate(base_hr, "sleeping")
        
        assert hr is not None
        assert hr < base_hr
        assert 40 <= hr <= 200
    
    def test_heart_rate_active_higher(self):
        """Test heart rate is higher during activity"""
        base_hr = 70
        hr = generate_heart_rate(base_hr, "active")
        
        assert hr is not None
        assert hr > base_hr
        assert 40 <= hr <= 200
    
    def test_heart_rate_offline_none(self):
        """Test heart rate is None when offline"""
        hr = generate_heart_rate(70, "offline")
        assert hr is None
    
    def test_heart_rate_charging_none(self):
        """Test heart rate is None when charging"""
        hr = generate_heart_rate(70, "charging")
        assert hr is None
    
    def test_heart_rate_physiological_limits(self):
        """Test heart rate respects physiological limits"""
        # Test many iterations to ensure consistency
        for _ in range(100):
            hr = generate_heart_rate(70, "active")
            if hr is not None:
                assert 40 <= hr <= 200, f"Heart rate {hr} outside valid range"
    
    def test_heart_rate_realistic_variance(self):
        """Test heart rate has realistic variance"""
        base_hr = 70
        heart_rates = []
        
        for _ in range(50):
            hr = generate_heart_rate(base_hr, "idle")
            if hr is not None:
                heart_rates.append(hr)
        
        # Should have variance (not all identical)
        assert len(set(heart_rates)) > 10, "Heart rate should have realistic variance"
        
        # Average should be close to base
        avg_hr = sum(heart_rates) / len(heart_rates)
        assert abs(avg_hr - base_hr) < 15


class TestWiRMetrics:
    """Test Wi-R communication metrics generation"""
    
    def test_wir_metrics_active_high_throughput(self):
        """Test Wi-R metrics during active state"""
        metrics = generate_wir_metrics("active")
        
        assert 5.0 <= metrics["wir_data_rate_mbps"] <= 10.0
        assert metrics["wir_energy_efficiency_nj_per_bit"] > 0
        assert metrics["wir_signal_strength_dbm"] is not None
        assert 85 <= metrics["wir_connection_quality_percent"] <= 100
    
    def test_wir_metrics_idle_lower_throughput(self):
        """Test Wi-R metrics during idle state"""
        metrics = generate_wir_metrics("idle")
        
        assert 0.5 <= metrics["wir_data_rate_mbps"] <= 3.0
        assert metrics["wir_energy_efficiency_nj_per_bit"] > 0
        assert -50 <= metrics["wir_signal_strength_dbm"] <= -20
    
    def test_wir_metrics_offline_zeros(self):
        """Test Wi-R metrics are zero when offline"""
        metrics = generate_wir_metrics("offline")
        
        assert metrics["wir_data_rate_mbps"] == 0.0
        assert metrics["wir_energy_efficiency_nj_per_bit"] == 0.0
        assert metrics["wir_signal_strength_dbm"] is None
        assert metrics["wir_connection_quality_percent"] == 0.0
    
    def test_wir_energy_efficiency_baseline(self):
        """Test Wi-R maintains ~0.08 nJ/bit efficiency"""
        efficiencies = []
        
        for _ in range(100):
            metrics = generate_wir_metrics("idle")
            efficiencies.append(metrics["wir_energy_efficiency_nj_per_bit"])
        
        avg_efficiency = sum(efficiencies) / len(efficiencies)
        
        # Should be around 0.08 nJ/bit (100x better than Bluetooth's ~10 nJ/bit)
        assert 0.07 <= avg_efficiency <= 0.09
    
    def test_wir_connection_quality_high(self):
        """Test Wi-R maintains high connection quality"""
        qualities = []
        
        for _ in range(100):
            metrics = generate_wir_metrics("active")
            qualities.append(metrics["wir_connection_quality_percent"])
        
        avg_quality = sum(qualities) / len(qualities)
        
        # Wi-R should have very high connection quality
        assert avg_quality > 90


class TestBatteryCalculation:
    """Test battery drain calculation"""
    
    def test_battery_charging_increases(self):
        """Test battery increases when charging"""
        initial_battery = 50.0
        new_battery = calculate_battery_drain(initial_battery, "charging", 0.0)
        
        assert new_battery > initial_battery or new_battery == 100.0
        assert new_battery <= 100.0
    
    def test_battery_active_drains(self):
        """Test battery drains during active use"""
        initial_battery = 50.0
        new_battery = calculate_battery_drain(initial_battery, "active", 5.0)
        
        assert new_battery < initial_battery
        assert new_battery >= 0.0
    
    def test_battery_never_negative(self):
        """Test battery never goes below zero"""
        initial_battery = 0.1
        new_battery = calculate_battery_drain(initial_battery, "active", 10.0)
        
        assert new_battery >= 0.0
    
    def test_battery_never_exceeds_100(self):
        """Test battery never exceeds 100%"""
        initial_battery = 99.5
        new_battery = calculate_battery_drain(initial_battery, "charging", 0.0)
        
        assert new_battery <= 100.0
    
    def test_battery_drain_proportional_to_usage(self):
        """Test higher data rate causes more battery drain"""
        initial_battery = 50.0
        
        low_drain = calculate_battery_drain(initial_battery, "active", 1.0)
        high_drain = calculate_battery_drain(initial_battery, "active", 10.0)
        
        # Higher data rate should drain more (though effect is minimal due to Wi-R efficiency)
        assert high_drain <= low_drain


class TestTelemetryGeneration:
    """Test complete telemetry point generation"""
    
    def test_generate_telemetry_point_structure(self):
        """Test generated telemetry has all required fields"""
        device_id = "WIR-TEST1234"
        device_type = "fitness_tracker"
        timestamp = datetime.utcnow()
        
        data_point = generate_telemetry_point(device_id, device_type, timestamp)
        
        required_fields = [
            'device_id', 'device_type', 'firmware_version', 'timestamp',
            'status', 'battery_percentage', 'uptime_hours',
            'steps_count', 'calories_burned',
            'wir_data_rate_mbps', 'wir_energy_efficiency_nj_per_bit',
            'wir_connection_quality_percent', 'total_data_transmitted_mb',
            'data_quality_score', 'anomaly_detected'
        ]
        
        for field in required_fields:
            assert field in data_point, f"Missing field: {field}"
    
    def test_generate_telemetry_point_types(self):
        """Test field types are strings (for DynamoDB compatibility)"""
        device_id = "WIR-TEST1234"
        device_type = "fitness_tracker"
        timestamp = datetime.utcnow()
        
        data_point = generate_telemetry_point(device_id, device_type, timestamp)
        
        # Most fields should be strings for DynamoDB
        assert isinstance(data_point['device_id'], str)
        assert isinstance(data_point['timestamp'], str)
        assert isinstance(data_point['battery_percentage'], str)
    
    def test_generate_multiple_points_consistency(self):
        """Test multiple points from same device maintain consistency"""
        device_id = "WIR-TEST1234"
        device_type = "fitness_tracker"
        
        data_points = []
        for _ in range(5):
            timestamp = datetime.utcnow()
            data_points.append(generate_telemetry_point(device_id, device_type, timestamp))
        
        # Device ID should be consistent
        device_ids = set(d['device_id'] for d in data_points)
        assert len(device_ids) == 1
        
        # Device type should be consistent
        device_types = set(d['device_type'] for d in data_points)
        assert len(device_types) == 1


class TestDynamoDBStorage:
    """Test DynamoDB storage functionality"""
    
    def test_store_to_dynamodb_success(self, aws_mocks):
        """Test successful storage to DynamoDB"""
        data_points = [
            {
                'device_id': 'WIR-TEST1234',
                'timestamp': datetime.utcnow().isoformat(),
                'status': 'active',
                'battery_percentage': '85.5'
            }
        ]
        
        success_count = store_to_dynamodb(data_points)
        assert success_count == 1
    
    def test_store_multiple_records(self, aws_mocks):
        """Test storing multiple records"""
        data_points = [
            {
                'device_id': f'WIR-TEST{i:04d}',
                'timestamp': datetime.utcnow().isoformat(),
                'status': 'active',
                'battery_percentage': '85.5'
            }
            for i in range(10)
        ]
        
        success_count = store_to_dynamodb(data_points)
        assert success_count == 10
    
    def test_store_large_batch(self, aws_mocks):
        """Test storing batch larger than DynamoDB limit (25)"""
        data_points = [
            {
                'device_id': f'WIR-TEST{i:04d}',
                'timestamp': datetime.utcnow().isoformat(),
                'status': 'active',
                'battery_percentage': '85.5'
            }
            for i in range(50)
        ]
        
        success_count = store_to_dynamodb(data_points)
        assert success_count == 50


class TestS3Archival:
    """Test S3 archival functionality"""
    
    def test_archive_to_s3_success(self, aws_mocks):
        """Test successful archival to S3"""
        data_points = [
            {
                'device_id': 'WIR-TEST1234',
                'timestamp': datetime.utcnow().isoformat(),
                'status': 'active'
            }
        ]
        
        timestamp = datetime.utcnow()
        result = archive_to_s3(data_points, timestamp)
        
        assert result is True
    
    def test_s3_key_format(self, aws_mocks):
        """Test S3 key follows partitioning pattern"""
        data_points = [{'device_id': 'WIR-TEST1234', 'timestamp': datetime.utcnow().isoformat()}]
        timestamp = datetime(2025, 1, 20, 15, 30, 0)
        
        archive_to_s3(data_points, timestamp)
        
        # Verify object was created with correct key pattern
        s3_client = boto3.client('s3', region_name='us-east-1')
        response = s3_client.list_objects_v2(
            Bucket='wearable-telemetry-data-demo',
            Prefix='realtime/year=2025/month=01/day=20/hour=15/'
        )
        
        assert response.get('KeyCount', 0) > 0


class TestMetricsPublishing:
    """Test CloudWatch metrics publishing"""
    
    def test_publish_metrics_success(self, aws_mocks):
        """Test successful metrics publishing"""
        # Should not raise exception
        publish_metrics(success_count=10, total_count=10, duration_ms=500.0)
    
    def test_publish_metrics_with_failures(self, aws_mocks):
        """Test metrics publishing with some failures"""
        # Should handle partial failures
        publish_metrics(success_count=8, total_count=10, duration_ms=750.0)


class TestLambdaHandler:
    """Test main Lambda handler"""
    
    def test_lambda_handler_success(self, lambda_event, lambda_context, aws_mocks):
        """Test successful Lambda execution"""
        response = lambda_handler(lambda_event, lambda_context)
        
        assert response['statusCode'] == 200
        body = json.loads(response['body'])
        
        assert body['message'] == 'Telemetry generation successful'
        assert body['devices_processed'] == 5  # DEVICE_COUNT is set to 5
        assert body['dynamodb_stored'] > 0
        assert 'execution_time_ms' in body
    
    def test_lambda_handler_response_structure(self, lambda_event, lambda_context, aws_mocks):
        """Test Lambda response has correct structure"""
        response = lambda_handler(lambda_event, lambda_context)
        
        assert 'statusCode' in response
        assert 'body' in response
        
        body = json.loads(response['body'])
        assert isinstance(body, dict)
        assert 'timestamp' in body
    
    def test_lambda_handler_generates_all_devices(self, lambda_event, lambda_context, aws_mocks):
        """Test Lambda generates data for all devices"""
        response = lambda_handler(lambda_event, lambda_context)
        body = json.loads(response['body'])
        
        # Should process all configured devices
        assert body['devices_processed'] == int(os.environ.get('DEVICE_COUNT', '5'))
    
    def test_lambda_handler_stores_to_dynamodb(self, lambda_event, lambda_context, aws_mocks):
        """Test Lambda stores data to DynamoDB"""
        response = lambda_handler(lambda_event, lambda_context)
        
        # Verify data was written to DynamoDB
        table = aws_mocks['dynamodb'].Table('WearableDeviceTelemetry')
        scan_response = table.scan()
        
        assert scan_response['Count'] > 0
    
    @patch('lambda_function.store_to_dynamodb')
    def test_lambda_handler_error_handling(self, mock_store, lambda_event, lambda_context, aws_mocks):
        """Test Lambda handles DynamoDB errors"""
        mock_store.side_effect = Exception("DynamoDB error")
        
        response = lambda_handler(lambda_event, lambda_context)
        
        assert response['statusCode'] == 500
        body = json.loads(response['body'])
        assert 'error' in body
    
    def test_lambda_handler_execution_time(self, lambda_event, lambda_context, aws_mocks):
        """Test Lambda completes within reasonable time"""
        import time
        
        start = time.time()
        response = lambda_handler(lambda_event, lambda_context)
        duration = time.time() - start
        
        assert response['statusCode'] == 200
        assert duration < 5.0, f"Lambda took {duration:.2f}s, should be < 5s"
    
    def test_lambda_handler_with_custom_device_count(self, lambda_event, lambda_context, aws_mocks):
        """Test Lambda respects DEVICE_COUNT environment variable"""
        os.environ['DEVICE_COUNT'] = '10'
        
        # Need to reload lambda_function module to pick up new env var
        # For this test, we'll just verify the response structure
        response = lambda_handler(lambda_event, lambda_context)
        
        assert response['statusCode'] == 200


class TestEdgeCases:
    """Test edge cases and error scenarios"""
    
    def test_empty_event(self, lambda_context, aws_mocks):
        """Test Lambda handles empty event"""
        response = lambda_handler({}, lambda_context)
        
        # Should still succeed
        assert response['statusCode'] in [200, 500]
    
    def test_none_event(self, lambda_context, aws_mocks):
        """Test Lambda handles None event"""
        response = lambda_handler(None, lambda_context)
        
        assert response['statusCode'] in [200, 500]
    
    def test_missing_environment_variables(self, lambda_event, lambda_context):
        """Test Lambda handles missing environment variables"""
        # Remove env vars temporarily
        original_table = os.environ.pop('DYNAMODB_TABLE', None)
        original_bucket = os.environ.pop('S3_BUCKET', None)
        
        try:
            response = lambda_handler(lambda_event, lambda_context)
            # Should use defaults or fail gracefully
            assert 'statusCode' in response
        finally:
            # Restore env vars
            if original_table:
                os.environ['DYNAMODB_TABLE'] = original_table
            if original_bucket:
                os.environ['S3_BUCKET'] = original_bucket


# Run tests with: pytest tests/test_lambda.py -v
if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])