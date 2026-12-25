"""The loader: history goes to S3 and the last day goes to DynamoDB"""

import gzip
import json
from datetime import datetime

from data_simulator import DeviceFleet


def test_history_is_split_by_day_with_one_reading_a_line(aws, files):
    fleet = DeviceFleet(3)
    data = fleet.generate_batch(datetime(2026, 12, 23, 23)) + fleet.generate_batch(datetime(2026, 12, 24, 1))
    aws.upload_historical_data(data)

    saved = files()
    assert sorted(saved) == [f"raw/year=2026/month=12/day={day}/data.json.gz" for day in (23, 24)]
    readings = [json.loads(line) for body in saved.values() for line in gzip.decompress(body).splitlines()]
    assert readings == data


def test_dynamodb_keeps_every_reading_and_its_types(aws, table):
    data = DeviceFleet(20).generate_historical_data(days=1, interval_minutes=60)
    aws.upload_to_dynamodb(data, "test-table")

    items = table.scan()["Items"]
    assert len(items) == len(data)
    assert all(isinstance(item["anomaly_detected"], bool) for item in items)
    assert {float(item["battery_percentage"]) for item in items} == {r["battery_percentage"] for r in data}


def test_setup_can_run_twice(aws):
    aws.create_s3_bucket()
    aws.create_dynamodb_table("test-table")


def test_the_fleet_is_the_same_every_time():
    def describe():
        return [(d.device_id, d.device_type, d.firmware_version, d.base_heart_rate) for d in DeviceFleet(20).devices]

    assert describe() == describe()
    assert len({device[0] for device in describe()}) == 20
