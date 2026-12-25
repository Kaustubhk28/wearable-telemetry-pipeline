"""The numbers behind the dashboard"""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from data_simulator import DeviceFleet
from overview import SAMPLE, column_hours, overview, sample_file

NOW = datetime(2026, 12, 24, 18, 2)


def reading(device="A", minutes=0, **changes):
    return {
        "device_id": device,
        "device_type": "smartwatch",
        "timestamp": (NOW - timedelta(minutes=minutes)).isoformat(),
        "status": "idle",
        "battery_percentage": 80.0,
        "heart_rate_bpm": 70.0,
        "wir_connection_quality_percent": 90.0,
        "steps_count": 10,
        "anomaly_detected": False,
        **changes,
    }


def test_every_column_covers_the_same_time():
    """20 devices, every 5 minutes, for a day. No column may look like a drop."""
    fleet = DeviceFleet(20)
    readings = [r for n in range(24 * 12 + 5) for r in fleet.generate_batch(NOW - timedelta(minutes=5 * n))]
    result = overview(readings, 24, NOW)
    assert [column["readings"] for column in result["columns"]] == [240] * 24
    assert result["totals"]["readings"] == 5760


@pytest.mark.parametrize("hours, size, count", [(1, 1, 1), (24, 1, 24), (50, 2, 25), (72, 3, 24), (100, 4, 25), (168, 6, 28)])
def test_column_sizes(hours, size, count):
    assert column_hours(hours) == size
    result = overview([], hours, NOW)
    assert len(result["columns"]) == count
    assert datetime.fromisoformat(result["columns"][-1]["start"]) + timedelta(hours=size) == NOW


def test_leaves_out_readings_outside_the_range():
    result = overview([reading(minutes=0), reading(minutes=24 * 60), reading(minutes=-1)], 24, NOW)
    assert result["totals"]["readings"] == 1


def test_columns_average_heart_rate_and_steps():
    result = overview(
        [
            reading("A", 1, heart_rate_bpm=60.0, steps_count=100),
            reading("A", 6, heart_rate_bpm=80.0, steps_count=100),
            reading("B", 1, heart_rate_bpm=None, steps_count=0, status="charging"),
        ],
        24,
        NOW,
    )
    last, empty = result["columns"][-1], result["columns"][0]
    assert (last["heart_rate_bpm"], last["steps_per_device"], last["status"]) == (70.0, 100, {"idle": 2, "charging": 1})
    assert (empty["readings"], empty["heart_rate_bpm"], empty["steps_per_device"]) == (0, None, None)


def test_devices_show_their_newest_reading_whatever_the_order():
    result = overview([reading(minutes=10), reading(minutes=2, battery_percentage=55.0), reading(minutes=20)], 24, NOW)
    [device] = result["devices"]
    assert (device["battery_percent"], device["reporting"]) == (55.0, True)


def test_a_quiet_device_is_not_reporting():
    result = overview([reading("A", 15), reading("B", 16)], 24, NOW)
    assert [device["reporting"] for device in result["devices"]] == [True, False]
    assert (result["totals"]["devices"], result["totals"]["reporting"]) == (2, 1)


def test_reads_dynamodb_numbers_and_rows_from_older_versions():
    rows = [
        reading("A", 1, battery_percentage=Decimal("50.5"), steps_count=Decimal(7), anomaly_detected=True),
        reading("B", 1, battery_percentage="49.5", steps_count="7", anomaly_detected="True"),
        reading("C", 1, anomaly_detected="False"),
    ]
    del rows[2]["heart_rate_bpm"]
    totals = overview(rows, 24, NOW)["totals"]
    assert (totals["anomalies"], totals["battery_percent"]) == (2, 60.0)


def test_the_demo_data_is_up_to_date():
    """If this fails, run: python overview.py"""
    assert SAMPLE.read_text(encoding="utf-8") == sample_file()
