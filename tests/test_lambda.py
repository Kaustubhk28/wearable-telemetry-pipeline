"""The Lambda function: how readings are made, and what a run saves"""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest

import lambda_function
from data_simulator import DeviceFleet
from lambda_function import (
    generate_heart_rate,
    generate_telemetry_point,
    generate_wir_metrics,
    get_device_status,
    lambda_handler,
    last_reading,
)
from records import is_charging, next_battery

EVENT = {"source": "aws.events", "detail-type": "Scheduled Event", "time": "2026-12-24T10:30:00Z"}
LATER = {**EVENT, "time": "2026-12-24T10:35:00Z"}
WHEN = datetime(2026, 12, 24, 10, 30)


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
        valid_statuses = {"active", "idle", "offline"}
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
        new_battery = next_battery(initial_battery, "charging", 0.0)
        
        assert new_battery > initial_battery or new_battery == 100.0
        assert new_battery <= 100.0
    
    def test_battery_active_drains(self):
        """Test battery drains during active use"""
        initial_battery = 50.0
        new_battery = next_battery(initial_battery, "active", 5.0)
        
        assert new_battery < initial_battery
        assert new_battery >= 0.0
    
    def test_battery_never_negative(self):
        """Test battery never goes below zero"""
        initial_battery = 0.1
        new_battery = next_battery(initial_battery, "active", 10.0)
        
        assert new_battery >= 0.0
    
    def test_battery_never_exceeds_100(self):
        """Test battery never exceeds 100%"""
        initial_battery = 99.5
        new_battery = next_battery(initial_battery, "charging", 0.0)
        
        assert new_battery <= 100.0
    
    def test_battery_drain_proportional_to_usage(self):
        """Test higher data rate causes more battery drain"""
        initial_battery = 50.0
        
        low_drain = next_battery(initial_battery, "active", 1.0)
        high_drain = next_battery(initial_battery, "active", 10.0)
        
        # Higher data rate should drain more (though effect is minimal due to Wi-R efficiency)
        assert high_drain <= low_drain

    @pytest.mark.parametrize("battery, was_charging, expected", [
        (15, False, False), (14.9, False, True), (50, False, False), (50, True, True), (94.9, True, True), (95, True, False),
    ])
    def test_charges_when_low_until_nearly_full(self, battery, was_charging, expected):
        assert is_charging(battery, was_charging) is expected


class TestTelemetryPoint:
    def test_has_the_same_fields_as_the_simulator(self):
        live = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN)
        assert set(live) == set(DeviceFleet(1).generate_batch(WHEN)[0])

    def test_types(self):
        point = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN)
        assert isinstance(point["battery_percentage"], float)
        assert isinstance(point["steps_count"], int)
        assert isinstance(point["anomaly_detected"], bool)

    def test_carries_on_from_the_last_reading(self):
        first = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN)
        first["battery_percentage"] = 50.0
        with patch.object(lambda_function, "get_device_status", return_value="active"):
            second = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN + timedelta(hours=1), last=first)
        assert 49.5 < second["battery_percentage"] < 50
        assert second["uptime_hours"] == pytest.approx(first["uptime_hours"] + 1, abs=0.02)
        assert second["total_data_transmitted_mb"] > first["total_data_transmitted_mb"]
        assert second["firmware_version"] == first["firmware_version"]

    @pytest.mark.parametrize("last_status, battery, charging", [
        ("idle", 10.0, True), ("charging", 50.0, True), ("idle", 50.0, False), ("charging", 97.0, False),
    ])
    def test_charging_carries_on_between_runs(self, last_status, battery, charging):
        last = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN)
        last.update(status=last_status, battery_percentage=battery)
        point = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN + timedelta(minutes=5), last=last)
        assert (point["status"] == "charging") is charging
        assert (point["battery_percentage"] > battery) is charging

    def test_offline_device_sends_no_body_data(self):
        with patch.object(lambda_function, "get_device_status", return_value="offline"):
            point = generate_telemetry_point("WIR-TEST1234", "smartwatch", WHEN)
        assert (point["heart_rate_bpm"], point["body_temperature_c"], point["steps_count"]) == (None, None, 0)


class TestHandler:
    def test_saves_one_reading_per_device(self, table, files):
        body = json.loads(lambda_handler(EVENT, None)["body"])
        assert (body["devices_processed"], body["dynamodb_stored"]) == (5, 5)

        items = table.scan()["Items"]
        assert {item["timestamp"] for item in items} == {"2026-12-24T10:30:00"}
        [(key, saved)] = files().items()
        assert key == body["s3_key"] == "realtime/year=2026/month=12/day=24/hour=10/batch_20261224_103000.json"
        archived = [json.loads(line) for line in saved.splitlines()]
        assert {r["device_id"] for r in archived} == {i["device_id"] for i in items}

    def test_the_same_devices_report_every_time(self, table):
        """An older version made up 20 new devices on every run"""
        lambda_handler(EVENT, None)
        lambda_handler(LATER, None)
        items = table.scan()["Items"]
        assert len(items) == 10
        assert {item["device_id"] for item in items} == {d.device_id for d in DeviceFleet(5).devices}

    def test_running_the_same_event_twice_adds_nothing(self, table, files):
        lambda_handler(EVENT, None)
        lambda_handler(EVENT, None)
        assert (table.scan()["Count"], len(files())) == (5, 1)

    def test_continues_from_what_the_loader_saved(self, aws, table):
        history = DeviceFleet(5).generate_batch(WHEN - timedelta(minutes=5))
        aws.upload_to_dynamodb(history, "test-table")
        lambda_handler(EVENT, None)
        for old in history:
            new = last_reading(old["device_id"], WHEN + timedelta(seconds=1))
            assert float(new["uptime_hours"]) == pytest.approx(old["uptime_hours"] + 5 / 60, abs=0.02)

    @pytest.mark.parametrize("event", [{}, None])
    def test_works_without_a_scheduled_time(self, event, table):
        lambda_handler(event, None)
        assert table.scan()["Count"] == 5

    def test_device_count_setting(self, monkeypatch, table):
        monkeypatch.setenv("DEVICE_COUNT", "30")
        lambda_handler(EVENT, None)
        assert table.scan()["Count"] == 30

    @pytest.mark.parametrize("step", ["store_to_dynamodb", "archive_to_s3"])
    def test_a_failed_save_fails_the_run(self, step):
        """Lambda only retries, and the alarm only goes off, if the error gets out"""
        with patch.object(lambda_function, step, side_effect=RuntimeError("AWS is down")):
            with pytest.raises(RuntimeError):
                lambda_handler(EVENT, None)

    def test_a_metrics_problem_doesnt(self):
        with patch.object(lambda_function.cloudwatch, "put_metric_data", side_effect=RuntimeError("no metrics")):
            assert lambda_handler(EVENT, None)["statusCode"] == 200
