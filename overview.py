"""
Everything the dashboard shows, worked out in one pass over the readings.

The API uses it on live readings. Running this file uses it on simulated ones,
and saves the result as the data for the public demo:

    python overview.py
"""

import json
import random
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, Optional

FIELDS = [
    "device_id", "device_type", "timestamp", "status", "battery_percentage", "heart_rate_bpm",
    "wir_connection_quality_percent", "steps_count", "anomaly_detected",
]
# A device that has been quiet for longer than this isn't reporting. It should send every 5 minutes.
QUIET_AFTER = timedelta(minutes=15)
MAX_COLUMNS = 28
SAMPLE = Path(__file__).parent / "dashboard" / "sample.js"


def average(total: float, count: int) -> Optional[float]:
    return round(total / count, 1) if count else None


def column_hours(hours: int) -> int:
    """How much time one column of a chart covers: an hour for a day, six hours for a week."""
    return next(size for size in (1, 2, 3, 4, 6) if hours <= size * MAX_COLUMNS)


def overview(readings: Iterable[Dict], hours: int, now: datetime) -> Dict:
    """Totals, a row for each stretch of time and a row for each device, over the hours before now.

    The stretches are counted back from now, so every one of them is complete and
    the last column of a chart never looks like a drop.
    """
    size = timedelta(hours=column_hours(hours))
    count = -(-timedelta(hours=hours) // size)
    start = now - count * size
    columns = [
        {"status": Counter(), "readings": 0, "heart": 0.0, "awake": 0, "steps": 0, "anomalies": 0, "devices": set()}
        for _ in range(count)
    ]
    newest: Dict[str, Dict] = {}
    odd = Counter()
    battery = quality = 0.0

    for reading in readings:
        when = datetime.fromisoformat(reading["timestamp"])
        if not now - timedelta(hours=hours) < when <= now:
            continue
        device = reading["device_id"]
        # Rows saved by older versions hold the text "True"
        is_odd = reading.get("anomaly_detected") in (True, "True")
        battery += float(reading["battery_percentage"])
        quality += float(reading["wir_connection_quality_percent"])
        odd[device] += is_odd
        if device not in newest or reading["timestamp"] > newest[device]["timestamp"]:
            newest[device] = reading

        # A reading describes the minutes before it, so one sent on the hour belongs to the hour that just ended
        column = columns[-(-(when - start) // size) - 1]
        column["readings"] += 1
        column["devices"].add(device)
        column["status"][reading["status"]] += 1
        column["steps"] += int(reading["steps_count"])
        column["anomalies"] += is_odd
        if reading.get("heart_rate_bpm") is not None:
            column["heart"] += float(reading["heart_rate_bpm"])
            column["awake"] += 1

    total = sum(column["readings"] for column in columns)
    devices = [
        {
            "device_id": device,
            "device_type": last["device_type"],
            "status": last["status"],
            "last_seen": last["timestamp"],
            "reporting": now - datetime.fromisoformat(last["timestamp"]) <= QUIET_AFTER,
            "battery_percent": round(float(last["battery_percentage"]), 1),
            "connection_quality_percent": round(float(last["wir_connection_quality_percent"]), 1),
            "anomalies": odd[device],
        }
        for device, last in sorted(newest.items())
    ]
    return {
        "generated_at": now.isoformat(timespec="seconds"),
        "hours": hours,
        "column_hours": column_hours(hours),
        "totals": {
            "readings": total,
            "devices": len(devices),
            "reporting": sum(device["reporting"] for device in devices),
            "anomalies": sum(odd.values()),
            "battery_percent": average(battery, total),
            "connection_quality_percent": average(quality, total),
        },
        "columns": [
            {
                "start": (start + n * size).isoformat(timespec="seconds"),
                "readings": column["readings"],
                "status": dict(column["status"]),
                "heart_rate_bpm": average(column["heart"], column["awake"]),
                "steps_per_device": round(column["steps"] / len(column["devices"])) if column["devices"] else None,
                "anomalies": column["anomalies"],
            }
            for n, column in enumerate(columns)
        ],
        "devices": devices,
    }


def sample_file() -> str:
    """A week of simulated readings, the same every time, as the script the demo page loads."""
    from data_simulator import DeviceFleet

    random.seed(20)
    end = datetime(2026, 12, 24, 18)
    fleet = DeviceFleet(20)
    readings = []
    for minutes in range(7 * 24 * 60 - 5, -1, -5):
        readings += fleet.generate_batch(end - timedelta(minutes=minutes))
    sample = {hours: overview(readings, hours, end) for hours in (24, 72, 168)}
    return f"// Simulated readings, made by overview.py\nwindow.SAMPLE = {json.dumps(sample, separators=(',', ':'))};\n"


if __name__ == "__main__":
    SAMPLE.write_text(sample_file(), encoding="utf-8", newline="\n")
