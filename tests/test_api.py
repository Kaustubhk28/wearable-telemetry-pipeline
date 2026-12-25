"""The API: who can use it, what it accepts, and what it gives back"""

import json
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

import boto3
import pytest
from fastapi.testclient import TestClient

import fastapi_service
from fastapi_service import app
from records import utc_now

KEY = {"X-API-Key": "test-key"}
PRIVATE = [
    ("POST", "/telemetry/ingest"),
    ("POST", "/telemetry/batch"),
    ("POST", "/telemetry/query"),
    ("GET", "/devices/active"),
    ("GET", "/metrics/summary"),
    ("GET", "/metrics/overview"),
]


@pytest.fixture
def client():
    return TestClient(app, headers=KEY, raise_server_exceptions=False)


@pytest.fixture
def anyone():
    return TestClient(app, raise_server_exceptions=False)


def reading(**changes):
    return {
        "device_id": "WIR-TEST1234",
        "device_type": "fitness_tracker",
        "firmware_version": "v2.3.5",
        "timestamp": utc_now().isoformat(),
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
        "anomaly_detected": False,
        **changes,
    }


def ago(**time):
    return (utc_now() - timedelta(**time)).isoformat()


class TestAccess:
    @pytest.mark.parametrize("method, path", PRIVATE)
    def test_needs_the_key(self, anyone, method, path):
        assert anyone.request(method, path).status_code == 401
        assert anyone.request(method, path, headers={"X-API-Key": "wrong"}).status_code == 401
        assert anyone.request(method, path, headers={"X-API-Key": "kéy".encode()}).status_code == 401

    @pytest.mark.parametrize("method, path", PRIVATE)
    def test_refuses_everything_when_no_key_is_set(self, client, monkeypatch, method, path):
        monkeypatch.setenv("API_KEY", "")
        assert client.request(method, path).status_code == 503
        assert client.request(method, path, headers={"X-API-Key": ""}).status_code == 503

    def test_every_route_is_public_on_purpose_or_needs_the_key(self, anyone):
        paths = anyone.get("/openapi.json").json()["paths"]
        found = {(method.upper(), path) for path, methods in paths.items() for method in methods}
        assert found == set(PRIVATE) | {("GET", "/"), ("GET", "/health"), ("GET", "/dashboard")}

    def test_only_listed_websites_can_call_it_from_a_browser(self, anyone):
        def allowed(origin):
            return anyone.get("/", headers={"Origin": origin}).headers.get("access-control-allow-origin")

        assert allowed("https://allowed.example") == "https://allowed.example"
        assert allowed("https://other.example") is None

    def test_errors_dont_show_aws_details(self, client):
        with patch.object(fastapi_service.table, "put_item", side_effect=RuntimeError("arn:aws:secret-table")):
            response = client.post("/telemetry/ingest", json=reading())
        assert response.status_code == 500
        assert "arn:aws" not in response.text


class TestHealth:
    def test_root(self, anyone):
        assert anyone.get("/").json()["status"] == "operational"

    def test_healthy(self, anyone):
        body = anyone.get("/health").json()
        assert (body["dynamodb"], body["s3"]) == ("healthy", "healthy")

    def test_notices_a_missing_table(self, anyone, table):
        table.delete()
        body = anyone.get("/health").json()
        assert (body["dynamodb"], body["s3"]) == ("unhealthy", "healthy")


class TestIngest:
    def test_saves_and_archives(self, client, table, files):
        sent = reading(timestamp="2026-12-24T10:30:00")
        assert client.post("/telemetry/ingest", json=sent).status_code == 201

        item = table.get_item(Key={"device_id": "WIR-TEST1234", "timestamp": "2026-12-24T10:30:00"})["Item"]
        assert item["battery_percentage"] == Decimal("85.5")
        assert item["anomaly_detected"] is False
        [(key, body)] = files().items()
        assert key.startswith("realtime/year=2026/month=12/day=24/hour=10/")
        assert json.loads(body) == sent

    @pytest.mark.parametrize("sent", ["2026-12-24T10:30:00Z", "2026-12-24T05:30:00-05:00", "2026-12-24T10:30:00"])
    def test_stores_times_in_utc(self, client, sent):
        body = client.post("/telemetry/ingest", json=reading(timestamp=sent)).json()
        assert body["timestamp"] == "2026-12-24T10:30:00"

    def test_offline_device_has_no_heart_rate(self, client, table):
        sent = reading(status="offline", heart_rate_bpm=None, body_temperature_c=None)
        assert client.post("/telemetry/ingest", json=sent).status_code == 201
        assert "heart_rate_bpm" not in table.scan()["Items"][0]

    @pytest.mark.parametrize(
        "field, value",
        [
            ("status", "invalid"),
            ("battery_percentage", 150),
            ("battery_percentage", -1),
            ("steps_count", -10),
            ("timestamp", "not-a-time"),
            ("heart_rate_bpm", 400),
            ("body_temperature_c", 50),
            ("wir_connection_quality_percent", 101),
        ],
    )
    def test_rejects_impossible_values(self, client, table, field, value):
        assert client.post("/telemetry/ingest", json=reading(**{field: value})).status_code == 422
        assert table.scan()["Count"] == 0

    def test_rejects_a_missing_field(self, client):
        incomplete = reading()
        del incomplete["device_id"]
        assert client.post("/telemetry/ingest", json=incomplete).status_code == 422


class TestBatch:
    def test_saves_all_and_writes_one_file_an_hour(self, client, table, files):
        batch = [reading(device_id=f"WIR-{n}", timestamp=f"2026-12-24T1{n % 2}:00:00") for n in range(60)]
        response = client.post("/telemetry/batch", json={"data": batch})
        assert (response.status_code, response.json()["total"]) == (201, 60)
        assert table.scan()["Count"] == 60
        assert sorted(body.count(b"\n") for body in files().values()) == [30, 30]

    def test_sending_it_twice_changes_nothing(self, client, table):
        batch = {"data": [reading(device_id=f"WIR-{n}") for n in range(5)]}
        client.post("/telemetry/batch", json=batch)
        client.post("/telemetry/batch", json=batch)
        assert table.scan()["Count"] == 5

    def test_same_device_and_time_twice(self, client, table):
        when = utc_now().isoformat()
        batch = [reading(timestamp=when, steps_count=1), reading(timestamp=when, steps_count=2)]
        assert client.post("/telemetry/batch", json={"data": batch}).status_code == 201
        assert [item["steps_count"] for item in table.scan()["Items"]] == [2]

    def test_one_bad_reading_rejects_the_batch(self, client, table):
        batch = {"data": [reading(), reading(battery_percentage=150)]}
        assert client.post("/telemetry/batch", json=batch).status_code == 422
        assert table.scan()["Count"] == 0

    def test_empty_and_too_big(self, client, files):
        assert client.post("/telemetry/batch", json={"data": []}).json()["total"] == 0
        assert files() == {}
        assert client.post("/telemetry/batch", json={"data": [reading()] * 501}).status_code == 422


class TestQuery:
    @pytest.fixture(autouse=True)
    def five_hours(self, client, aws):
        client.post("/telemetry/batch", json={"data": [reading(timestamp=f"2026-12-24T0{h}:00:00") for h in range(5)]})
        client.post("/telemetry/ingest", json=reading(device_id="WIR-OTHER"))

    def hours(self, client, **query):
        response = client.post("/telemetry/query", json={"device_id": "WIR-TEST1234", **query})
        assert response.status_code == 200, response.text
        return [int(item["timestamp"][11:13]) for item in response.json()["data"]]

    def test_newest_first_and_only_that_device(self, client):
        assert self.hours(client) == [4, 3, 2, 1, 0]
        assert self.hours(client, limit=2) == [4, 3]

    def test_time_range(self, client):
        assert self.hours(client, start_time="2026-12-24T03:00:00") == [4, 3]
        assert self.hours(client, end_time="2026-12-24T01:00:00") == [1, 0]
        assert self.hours(client, start_time="2026-12-24T01:00:00", end_time="2026-12-24T02:00:00Z") == [2, 1]

    def test_gives_numbers_back_as_numbers(self, client):
        item = client.post("/telemetry/query", json={"device_id": "WIR-TEST1234"}).json()["data"][0]
        assert (item["battery_percentage"], item["steps_count"]) == (85.5, 150)

    @pytest.mark.parametrize(
        "query",
        [
            {},
            {"device_id": "x", "limit": 2000},
            {"device_id": "x", "start_time": "yesterday"},
            {"device_id": "x", "start_time": "2026-12-24", "end_time": "2026-12-23"},
        ],
    )
    def test_rejects_bad_queries(self, client, query):
        assert client.post("/telemetry/query", json=query).status_code == 422


class TestActiveDevices:
    def test_uses_each_devices_newest_reading(self, client):
        batch = [
            reading(device_id="STILL-ACTIVE", timestamp=ago(minutes=10), status="idle"),
            reading(device_id="STILL-ACTIVE", timestamp=ago(minutes=5)),
            reading(device_id="NOW-IDLE", timestamp=ago(minutes=10)),
            reading(device_id="NOW-IDLE", timestamp=ago(minutes=5), status="idle"),
            reading(device_id="LONG-GONE", timestamp=ago(hours=3)),
        ]
        client.post("/telemetry/batch", json={"data": batch})

        body = client.get("/devices/active").json()
        assert body["active_device_count"] == 1
        assert [device["device_id"] for device in body["devices"]] == ["STILL-ACTIVE"]
        assert client.get("/devices/active?minutes=240").json()["active_device_count"] == 2


class TestSummary:
    def test_no_data(self, client):
        assert client.get("/metrics/summary").json()["message"] == "No data available"

    def test_averages_the_chosen_hours(self, client):
        batch = [
            reading(device_id="A", battery_percentage=40, wir_connection_quality_percent=90, anomaly_detected=True),
            reading(device_id="B", battery_percentage=80, wir_connection_quality_percent=100, status="idle"),
            reading(device_id="B", battery_percentage=0, timestamp=ago(hours=30)),
        ]
        client.post("/telemetry/batch", json={"data": batch})

        day = client.get("/metrics/summary").json()
        assert (day["total_records"], day["unique_devices"], day["anomalies_detected"]) == (2, 2, 1)
        assert (day["average_battery_percent"], day["average_connection_quality"]) == (60, 95)
        assert client.get("/metrics/summary?hours=48").json()["total_records"] == 3
        assert client.get("/metrics/summary?hours=1000").status_code == 422

    def test_counts_more_than_1000_readings(self, client, aws):
        """The old version stopped at 1,000. Pages here hold about 100 readings, as big tables' would."""
        aws.upload_to_dynamodb(
            [reading(device_id=f"D{n % 20}", timestamp=ago(seconds=n * 20)) for n in range(2500)], "test-table"
        )
        real_query, pages = fastapi_service.table.query, []

        def small_pages(**options):
            pages.append(1)
            return real_query(**{"Limit": 100, **options})

        with patch.object(fastapi_service.table, "query", side_effect=small_pages):
            body = client.get("/metrics/summary").json()
        assert (body["total_records"], body["unique_devices"]) == (2500, 20)
        assert len(pages) >= 25

    def test_reads_rows_saved_by_older_versions(self, client, table):
        old = {key: str(value) for key, value in reading(anomaly_detected=True).items()}
        table.put_item(Item=old)
        body = client.get("/metrics/summary").json()
        assert (body["average_battery_percent"], body["anomalies_detected"]) == (85.5, 1)


class TestDashboard:
    def test_page_opens_without_a_key_and_holds_no_data(self, anyone):
        page = anyone.get("/dashboard")
        assert page.status_code == 200
        assert '<html lang="en" data-source="api">' in page.text
        assert "WIR-" not in page.text
        assert "connect-src 'self'" in page.headers["content-security-policy"]

    def test_overview_matches_the_summary(self, client):
        batch = [reading(device_id=f"D{n % 4}", timestamp=ago(minutes=n * 5), anomaly_detected=n == 0) for n in range(40)]
        client.post("/telemetry/batch", json={"data": batch})
        overview, summary = client.get("/metrics/overview").json(), client.get("/metrics/summary").json()
        assert overview["totals"]["readings"] == summary["total_records"] == 40
        assert overview["totals"]["anomalies"] == summary["anomalies_detected"] == 1
        assert [device["device_id"] for device in overview["devices"]] == ["D0", "D1", "D2", "D3"]

    def test_overview_with_no_data(self, client):
        body = client.get("/metrics/overview?hours=168").json()
        assert (body["devices"], body["totals"]["readings"], len(body["columns"])) == ([], 0, 28)
        assert client.get("/metrics/overview?hours=1000").status_code == 422


def test_failed_archive_is_counted(client, aws):
    s3 = boto3.client("s3")
    s3.delete_bucket(Bucket="test-bucket")
    with patch.object(fastapi_service, "publish_cloudwatch_metric") as publish:
        assert client.post("/telemetry/ingest", json=reading()).status_code == 201
    assert ("ArchiveFailed", 1) in [call.args for call in publish.call_args_list]
