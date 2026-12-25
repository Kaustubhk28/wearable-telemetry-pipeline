"""
What every part of the pipeline has to agree on: which devices exist, how their
batteries behave, how times are written, and how a reading is stored.

Standard library only, because the Lambda package includes this file.
"""

import hashlib
import json
import random
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, Iterable, List

DEVICE_TYPES = ["fitness_tracker", "smartwatch", "health_monitor", "sports_band"]
FIRMWARE_VERSIONS = ["v2.3.5", "v2.4.0", "v2.4.1", "v3.0.0"]
PLUG_IN_BELOW = 15
UNPLUG_AT = 95


def fleet(count: int) -> List[Dict]:
    """The same devices every time, so history and live readings belong together."""
    return [
        {
            "device_id": "WIR-" + hashlib.sha256(f"device-{n}".encode()).hexdigest()[:8].upper(),
            "device_type": DEVICE_TYPES[n % len(DEVICE_TYPES)],
        }
        for n in range(count)
    ]


def device_profile(device_id: str) -> Dict:
    """What never changes about a device and its wearer, worked out from its ID."""
    rng = random.Random(device_id)
    return {
        "base_heart_rate": rng.randint(60, 80),
        "base_temp": rng.uniform(36.5, 37.2),
        "firmware_version": rng.choice(FIRMWARE_VERSIONS),
        "first_battery": rng.uniform(20.0, 100.0),
        "first_uptime_hours": rng.uniform(24, 90 * 24),
    }


def is_charging(battery: float, was_charging: bool) -> bool:
    """A device is plugged in when it runs low, and stays plugged in until it's nearly full."""
    return battery < (UNPLUG_AT if was_charging else PLUG_IN_BELOW)


def next_battery(battery: float, status: str, data_rate_mbps: float) -> float:
    """The battery 5 minutes later. A charge lasts about five days, and takes about an hour."""
    if status == "charging":
        return min(100.0, battery + random.uniform(5.0, 10.0))
    drain = 0.09 if status == "active" else 0.045
    return max(0.0, battery - drain - data_rate_mbps * 0.001)


def utc_now() -> datetime:
    """Now in UTC. Every stored time is UTC without an offset, so text order is time order."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_utc(value: str) -> str:
    """An ISO 8601 time as UTC without an offset. Raises ValueError if it isn't one."""
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.isoformat()


def to_item(reading: Dict) -> Dict:
    """A reading as a DynamoDB item: numbers stay numbers, and empty fields are left out."""
    return {
        key: Decimal(str(value)) if isinstance(value, float) else value
        for key, value in reading.items()
        if value is not None
    }


def to_json_lines(readings: Iterable[Dict]) -> bytes:
    """One JSON object per line, the layout Athena and most other query tools read."""
    return "".join(json.dumps(reading) + "\n" for reading in readings).encode("utf-8")


def hour_prefix(when: datetime) -> str:
    """The S3 folder for one hour of live readings."""
    return f"realtime/year={when.year}/month={when.month:02d}/day={when.day:02d}/hour={when.hour:02d}/"
