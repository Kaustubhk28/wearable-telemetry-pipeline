# Wearable telemetry pipeline

[![Tests](https://github.com/Kaustubhk28/wearable-telemetry-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/Kaustubhk28/wearable-telemetry-pipeline/actions/workflows/tests.yml)

Simulates a fleet of wearable devices and moves their readings through AWS, from the device to a queryable table and a long-term archive.

Each reading has the device's status and battery, heart rate, body temperature and steps, and the quality of its Wi-R radio link. The numbers follow a daily pattern: heart rates drop at night, and the battery drains faster when a device is active.

## How it works

```mermaid
flowchart LR
    SIM[data_simulator.py<br>history for 20 devices] --> LOAD[aws_pipeline.py]
    LAMBDA[lambda_function.py<br>new readings on a schedule]
    CLIENT[Any client] <--> API[fastapi_service.py]
    LOAD --> S3[(S3<br>archive)]
    LOAD --> DDB[(DynamoDB<br>recent readings)]
    LAMBDA --> DDB
    LAMBDA --> S3
    API <--> DDB
    API --> S3
    LAMBDA --> CW[CloudWatch metrics]
    API --> CW
```

| File | What it does |
|---|---|
| `data_simulator.py` | Generates past readings for a fleet of devices and saves them as JSON and CSV |
| `aws_pipeline.py` | Creates the S3 bucket and DynamoDB table, then loads the generated history |
| `lambda_function.py` | Generates one reading per device each time it runs. Standard library and boto3 only, so the package stays small |
| `fastapi_service.py` | API to send in readings and query them |

Live readings are archived in S3 by year, month, day and hour (`realtime/year=…/month=…/day=…/hour=…`), so a query tool such as Athena can skip what it doesn't need.

## API

| Endpoint | What it does |
|---|---|
| `POST /telemetry/ingest` | Save one reading |
| `POST /telemetry/batch` | Save many readings |
| `POST /telemetry/query` | A device's readings, newest first, with an optional time range |
| `GET /devices/active` | Devices that are active |
| `GET /metrics/summary` | Average battery and link quality, and the number of anomalies |
| `GET /health` | Whether the service and its AWS connections work |

Readings are validated on the way in: a heart rate of 400 or a battery at 120% is rejected.

## Run it

You need Python 3.11.

```bash
git clone https://github.com/Kaustubhk28/wearable-telemetry-pipeline.git
cd wearable-telemetry-pipeline
pip install -r requirements.txt

pytest tests              # AWS is mocked, no account needed
python data_simulator.py  # writes 7 days of readings to JSON and CSV
```

To use real AWS services, copy `.env.example` to `.env`, fill in your credentials, then:

```bash
python aws_pipeline.py                 # creates the bucket and table, loads the data
uvicorn fastapi_service:app --reload   # docs at http://localhost:8000/docs
```

This creates resources in your AWS account that can cost money.

## Not done yet

- The Lambda function and its schedule are set up by hand; there's no infrastructure code.
- The API has no sign-in, so don't put it on the open internet.
- `/metrics/summary` reads at most 1,000 rows, which is fine for a demo and not for a real fleet.
