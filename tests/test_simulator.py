"""
Unit Tests for Wearable Data Simulator
Tests data generation logic, device behavior, and data integrity

Test Coverage:
- Device initialization and state management
- Realistic data generation (heart rate, steps, Wi-R metrics)
- Time-based behavior patterns
- Data validation and constraints
- Edge cases and error handling
"""

import pytest
import json
import random
from datetime import datetime, timedelta
from data_simulator import (
    WearableDataSimulator,
    DeviceFleet,
    DeviceStatus
)


class TestWearableDataSimulator:
    """Test suite for single device simulator"""
    
    @pytest.fixture
    def device(self):
        """Create a test device instance"""
        return WearableDataSimulator(
            device_id="WIR-TEST1234",
            device_type="fitness_tracker"
        )
    
    def test_device_initialization(self, device):
        """Test device is properly initialized with valid parameters"""
        assert device.device_id == "WIR-TEST1234"
        assert device.device_type == "fitness_tracker"
        assert device.firmware_version.startswith("v")
        assert 60 <= device.base_heart_rate <= 80
        assert 36.5 <= device.base_temp <= 37.2
        assert 20 <= device.battery_level <= 100
        assert device.total_data_transmitted_mb == 0
    
    def test_device_status_sleeping_hours(self, device):
        """Test device enters sleeping mode during night hours"""
        # Test night hours (23:00 - 06:00)
        night_hours = [23, 0, 1, 2, 3, 4, 5]
        for hour in night_hours:
            status = device._get_device_status(hour)
            assert status == DeviceStatus.SLEEPING, f"Device should be sleeping at hour {hour}"
    
    def test_device_status_morning_active(self, device):
        """Test device is active during morning workout time"""
        morning_hour = 6
        status = device._get_device_status(morning_hour)
        assert status == DeviceStatus.ACTIVE, "Device should be active at 6 AM"
    
    def test_heart_rate_sleeping(self, device):
        """Test heart rate decreases during sleep"""
        hr_sleeping = device._generate_heart_rate(2, DeviceStatus.SLEEPING)
        assert hr_sleeping is not None
        assert 40 <= hr_sleeping <= device.base_heart_rate
    
    def test_heart_rate_active(self, device):
        """Test heart rate increases during activity"""
        hr_active = device._generate_heart_rate(10, DeviceStatus.ACTIVE)
        assert hr_active is not None
        assert hr_active > device.base_heart_rate
        assert hr_active <= 200, "Heart rate should not exceed physiological maximum"
    
    def test_heart_rate_offline(self, device):
        """Test heart rate is None when device is offline"""
        hr_offline = device._generate_heart_rate(10, DeviceStatus.OFFLINE)
        assert hr_offline is None
    
    def test_heart_rate_offline_charging(self, device):
        """Test heart rate is None when device is charging"""
        hr_charging = device._generate_heart_rate(10, DeviceStatus.CHARGING)
        assert hr_charging is None
    
    def test_steps_generation_active(self, device):
        """Test steps are generated during active periods"""
        steps_active = device._generate_steps(10, DeviceStatus.ACTIVE)
        assert 50 <= steps_active <= 200
    
    def test_steps_generation_idle(self, device):
        """Test minimal steps during idle periods"""
        steps_idle = device._generate_steps(10, DeviceStatus.IDLE)
        assert 0 <= steps_idle <= 20
    
    def test_steps_generation_sleeping(self, device):
        """Test no steps during sleep"""
        steps_sleeping = device._generate_steps(2, DeviceStatus.SLEEPING)
        assert steps_sleeping == 0
    
    def test_wir_metrics_active(self, device):
        """Test Wi-R metrics during active state"""
        metrics = device._generate_wir_metrics(DeviceStatus.ACTIVE)
        
        assert 5 <= metrics["data_transfer_rate_mbps"] <= 10
        assert 0.07 <= metrics["energy_per_bit_nj"] <= 0.09  # ~0.08 baseline
        assert -50 <= metrics["signal_strength_dbm"] <= -20
        assert 85 <= metrics["connection_quality"] <= 100
    
    def test_wir_metrics_offline(self, device):
        """Test Wi-R metrics are zero when offline"""
        metrics = device._generate_wir_metrics(DeviceStatus.OFFLINE)
        
        assert metrics["data_transfer_rate_mbps"] == 0
        assert metrics["energy_per_bit_nj"] == 0
        assert metrics["signal_strength_dbm"] is None
        assert metrics["connection_quality"] == 0
    
    def test_wir_energy_efficiency(self, device):
        """Test Wi-R maintains promised efficiency (~0.08 nJ/bit)"""
        # Generate 100 samples to test consistency
        efficiencies = []
        for _ in range(100):
            metrics = device._generate_wir_metrics(DeviceStatus.IDLE)
            efficiencies.append(metrics["energy_per_bit_nj"])
        
        avg_efficiency = sum(efficiencies) / len(efficiencies)
        assert 0.075 <= avg_efficiency <= 0.085, "Wi-R efficiency should be ~0.08 nJ/bit"
    
    def test_battery_charging(self, device):
        """Test battery charges when in charging state"""
        initial_battery = device.battery_level
        wir_metrics = device._generate_wir_metrics(DeviceStatus.CHARGING)
        
        new_battery = device._update_battery(DeviceStatus.CHARGING, wir_metrics)
        assert new_battery > initial_battery or new_battery == 100
        assert new_battery <= 100
    
    def test_battery_draining_active(self, device):
        """Test battery drains during active use"""
        device.battery_level = 50.0
        wir_metrics = device._generate_wir_metrics(DeviceStatus.ACTIVE)
        
        new_battery = device._update_battery(DeviceStatus.ACTIVE, wir_metrics)
        assert new_battery < 50.0
        assert new_battery >= 0
    
    def test_battery_never_negative(self, device):
        """Test battery level never goes below zero"""
        device.battery_level = 0.5
        wir_metrics = device._generate_wir_metrics(DeviceStatus.ACTIVE)
        
        new_battery = device._update_battery(DeviceStatus.ACTIVE, wir_metrics)
        assert new_battery >= 0
    
    def test_battery_never_exceeds_100(self, device):
        """Test battery level never exceeds 100%"""
        device.battery_level = 99.0
        wir_metrics = device._generate_wir_metrics(DeviceStatus.CHARGING)
        
        # Charge multiple times
        for _ in range(10):
            device.battery_level = device._update_battery(DeviceStatus.CHARGING, wir_metrics)
        
        assert device.battery_level <= 100
    
    def test_data_point_structure(self, device):
        """Test generated data point has all required fields"""
        timestamp = datetime.now()
        data_point = device.generate_data_point(timestamp)
        
        # Check all required fields exist
        required_fields = [
            'device_id', 'device_type', 'firmware_version', 'timestamp',
            'status', 'battery_percentage', 'uptime_hours',
            'steps_count', 'calories_burned',
            'wir_data_rate_mbps', 'wir_energy_efficiency_nj_per_bit',
            'wir_connection_quality_percent', 'total_data_transmitted_mb',
            'data_quality_score', 'anomaly_detected'
        ]
        
        for field in required_fields:
            assert field in data_point, f"Missing required field: {field}"
    
    def test_data_point_types(self, device):
        """Test data point field types are correct"""
        timestamp = datetime.now()
        data_point = device.generate_data_point(timestamp)
        
        assert isinstance(data_point['device_id'], str)
        assert isinstance(data_point['device_type'], str)
        assert isinstance(data_point['status'], str)
        assert isinstance(data_point['battery_percentage'], (int, float))
        assert isinstance(data_point['steps_count'], int)
        assert isinstance(data_point['anomaly_detected'], bool)
    
    def test_timestamp_format(self, device):
        """Test timestamp is in ISO format"""
        timestamp = datetime.now()
        data_point = device.generate_data_point(timestamp)
        
        # Should be parseable as ISO format
        parsed_time = datetime.fromisoformat(data_point['timestamp'])
        assert isinstance(parsed_time, datetime)
    
    def test_total_data_accumulation(self, device):
        """Test total data transmitted accumulates over time"""
        device.total_data_transmitted_mb = 0
        initial_total = device.total_data_transmitted_mb
        
        # Generate multiple data points
        for _ in range(10):
            timestamp = datetime.now()
            device.generate_data_point(timestamp)
        
        # Total should have increased (unless all offline)
        assert device.total_data_transmitted_mb >= initial_total
    
    def test_anomaly_detection_rate(self, device):
        """Test anomaly detection is approximately 1%"""
        random.seed(1)  # Without this, chance alone fails it about 1 time in 30
        anomaly_count = 0
        total_samples = 1000
        
        for _ in range(total_samples):
            data_point = device.generate_data_point(datetime.now())
            if data_point['anomaly_detected']:
                anomaly_count += 1
        
        anomaly_rate = anomaly_count / total_samples
        # Allow for statistical variance (should be ~1% ± 0.5%)
        assert 0.005 <= anomaly_rate <= 0.02, f"Anomaly rate {anomaly_rate:.2%} outside expected range"
    
    def test_calories_calculation(self, device):
        """Test calories burned calculation (0.04 per step)"""
        timestamp = datetime.now()
        data_point = device.generate_data_point(timestamp)
        
        expected_calories = data_point['steps_count'] * 0.04
        assert abs(data_point['calories_burned'] - expected_calories) < 0.01


class TestDeviceFleet:
    """Test suite for device fleet management"""
    
    @pytest.fixture
    def fleet(self):
        """Create a test fleet"""
        return DeviceFleet(num_devices=5)
    
    def test_fleet_initialization(self, fleet):
        """Test fleet creates correct number of devices"""
        assert len(fleet.devices) == 5
        
        # Check all devices have unique IDs
        device_ids = [d.device_id for d in fleet.devices]
        assert len(device_ids) == len(set(device_ids)), "Device IDs should be unique"
    
    def test_fleet_device_id_format(self, fleet):
        """Test all device IDs follow WIR-XXXXXXXX format"""
        for device in fleet.devices:
            assert device.device_id.startswith("WIR-")
            assert len(device.device_id) == 12  # WIR- + 8 hex chars
    
    def test_batch_generation(self, fleet):
        """Test batch generation produces data for all devices"""
        timestamp = datetime.now()
        batch = fleet.generate_batch(timestamp)
        
        assert len(batch) == 5
        
        # Check all data points have same timestamp
        for data_point in batch:
            assert data_point['timestamp'] == timestamp.isoformat()
    
    def test_historical_data_generation(self, fleet):
        """Test historical data generation"""
        # Generate 1 day of data at 60-minute intervals (small dataset for testing)
        data = fleet.generate_historical_data(days=1, interval_minutes=60)
        
        # Should have approximately 5 devices * 24 hours = 120 data points
        assert 100 <= len(data) <= 150  # Allow for some variance
    
    def test_a_charge_lasts_days_and_batteries_run_low(self):
        """Test devices aren't all near 100%, and never run flat"""
        random.seed(1)
        data = DeviceFleet(20).generate_historical_data(days=14)
        levels = [point["battery_percentage"] for point in data]
        assert 13 < min(levels) < 15
        assert 45 < sorted(levels)[len(levels) // 2] < 70

        for device in {point["device_id"] for point in data}:
            plugged_in, before = [], None
            for point in data:
                if point["device_id"] == device:
                    if point["status"] == "charging" and before != "charging":
                        plugged_in.append(datetime.fromisoformat(point["timestamp"]))
                    before = point["status"]
            gaps = [(b - a) / timedelta(days=1) for a, b in zip(plugged_in, plugged_in[1:])]
            assert gaps and all(4 < gap < 6 for gap in gaps)

    def test_historical_data_chronological(self, fleet):
        """Test historical data is in chronological order"""
        data = fleet.generate_historical_data(days=1, interval_minutes=60)
        
        timestamps = [datetime.fromisoformat(d['timestamp']) for d in data]
        
        # Check timestamps are in ascending order (or at least not descending)
        for i in range(1, len(timestamps)):
            assert timestamps[i] >= timestamps[i-1], "Data should be chronologically ordered"
    
    def test_save_load_json(self, fleet, tmp_path):
        """Test saving and loading JSON data"""
        # Generate small dataset
        data = fleet.generate_historical_data(days=1, interval_minutes=120)
        
        # Save to temporary file
        test_file = tmp_path / "test_data.json"
        fleet.save_to_json(data, str(test_file))
        
        # Verify file exists and is valid JSON
        assert test_file.exists()
        
        with open(test_file, 'r') as f:
            loaded_data = json.load(f)
        
        assert len(loaded_data) == len(data)
        assert loaded_data[0]['device_id'] == data[0]['device_id']
    
    def test_save_csv(self, fleet, tmp_path):
        """Test saving CSV data"""
        data = fleet.generate_historical_data(days=1, interval_minutes=120)
        
        test_file = tmp_path / "test_data.csv"
        fleet.save_to_csv(data, str(test_file))
        
        # Verify file exists
        assert test_file.exists()
        
        # Verify CSV has header and data
        with open(test_file, 'r') as f:
            lines = f.readlines()
        
        assert len(lines) > 1  # Header + at least one data row
        assert 'device_id' in lines[0]  # Header should contain device_id


class TestDataIntegrity:
    """Integration tests for data integrity and consistency"""
    
    def test_device_consistency_across_time(self):
        """Test same device maintains consistent baseline characteristics"""
        device = WearableDataSimulator("WIR-CONSISTENT", "fitness_tracker")
        
        # Generate multiple data points
        data_points = []
        for _ in range(10):
            timestamp = datetime.now() + timedelta(minutes=_*5)
            data_points.append(device.generate_data_point(timestamp))
        
        # Device characteristics should remain consistent
        device_ids = set(d['device_id'] for d in data_points)
        device_types = set(d['device_type'] for d in data_points)
        firmware_versions = set(d['firmware_version'] for d in data_points)
        
        assert len(device_ids) == 1, "Device ID should be consistent"
        assert len(device_types) == 1, "Device type should be consistent"
        assert len(firmware_versions) == 1, "Firmware version should be consistent"
    
    def test_battery_depletion_over_time(self):
        """Test battery depletes realistically over extended use"""
        device = WearableDataSimulator("WIR-BATTERY", "fitness_tracker")
        device.battery_level = 100.0
        
        battery_levels = [device.battery_level]
        
        # Simulate 24 hours of active use
        for _ in range(288):  # 24 hours * 12 (5-min intervals)
            wir_metrics = device._generate_wir_metrics(DeviceStatus.ACTIVE)
            device.battery_level = device._update_battery(DeviceStatus.ACTIVE, wir_metrics)
            battery_levels.append(device.battery_level)
        
        # Battery should have depleted
        assert battery_levels[-1] < battery_levels[0]
        # But should still be above 0 (Wi-R is very efficient)
        assert battery_levels[-1] > 50  # Should last more than 24 hours
    
    def test_no_data_loss_in_pipeline(self):
        """Test complete data pipeline preserves all records"""
        fleet = DeviceFleet(num_devices=3)
        
        # Generate known amount of data
        data = fleet.generate_historical_data(days=1, interval_minutes=60)
        expected_count = len(data)
        
        # Count device IDs
        device_ids = set(d['device_id'] for d in data)
        assert len(device_ids) == 3, "All devices should have generated data"
        
        # Each device should have similar number of records
        records_per_device = [
            len([d for d in data if d['device_id'] == dev_id]) 
            for dev_id in device_ids
        ]
        
        # All devices should have approximately same record count
        avg_records = sum(records_per_device) / len(records_per_device)
        for count in records_per_device:
            assert abs(count - avg_records) < 5, "Devices should have similar record counts"


# Performance tests
class TestPerformance:
    """Performance and scalability tests"""
    
    def test_large_fleet_generation(self):
        """Test generation performance with large device fleet"""
        import time
        
        fleet = DeviceFleet(num_devices=50)
        
        start_time = time.time()
        batch = fleet.generate_batch(datetime.now())
        duration = time.time() - start_time
        
        assert len(batch) == 50
        assert duration < 5.0, f"Batch generation took {duration:.2f}s, should be < 5s"
    
    def test_historical_data_performance(self):
        """Test historical data generation performance"""
        import time
        
        fleet = DeviceFleet(num_devices=10)
        
        start_time = time.time()
        data = fleet.generate_historical_data(days=1, interval_minutes=30)
        duration = time.time() - start_time
        
        assert len(data) > 0
        assert duration < 30.0, f"Historical generation took {duration:.2f}s, should be < 30s"


# Run tests with: pytest tests/test_simulator.py -v
if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short"])