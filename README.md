# Wearable telemetry pipeline

[![Tests](https://github.com/Kaustubhk28/wearable-telemetry-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/Kaustubhk28/wearable-telemetry-pipeline/actions/workflows/tests.yml)

Simulates a fleet of wearable devices and moves their readings through AWS, from the device to a queryable table, a long-term archive and a dashboard.

**[Open the dashboard demo](https://kaustubhk28.github.io/wearable-telemetry-pipeline/dashboard/)**. It shows a saved week of simulated readings, so it needs no AWS account.

![The dashboard: how many devices are reporting, four headline numbers, and charts of what the devices were doing over the last 24 hours](dashboard/preview.png)

Each reading has the device's status and battery, heart rate, body temperature and steps, and the quality of its Wi-R radio link. The numbers follow a daily pattern: heart rates drop at night, and the battery drains faster when a device is active. A charge lasts about five days, and a device is plugged in when it drops below 15%.

## How it works

```mermaid
flowchart LR
    SIM[data_simulator.py<br>history for 20 devices] --> LOAD[aws_pipeline.py]
    CLOCK[EventBridge<br>every 5 minutes] --> LAMBDA[lambda_function.py<br>one new reading per device]
    CLIENT[Any client] <--> API[fastapi_service.py]
    DASH[Dashboard] <--> API
    LOAD --> S3[(S3<br>archive)]
    LOAD --> DDB[(DynamoDB<br>recent readings)]
    LAMBDA --> DDB
    LAMBDA --> S3
    API <--> DDB
    API --> S3
    LAMBDA --> CW[CloudWatch<br>metrics and alarms]
    API --> CW
```

| File | What it does |
|---|---|
| `records.py` | What the other files share: the fleet of devices, times in UTC, and how a reading is stored |
| `data_simulator.py` | Generates past readings for the fleet and saves them as JSON and CSV |
| `aws_pipeline.py` | Loads the history: all of it into S3, and the last day into DynamoDB |
| `lambda_function.py` | Writes one new reading per device each time it runs. Standard library and boto3 only, so the package stays small |
| `fastapi_service.py` | API to send in readings and query them |
| `overview.py` | Works out everything the dashboard shows in one pass over the readings. Run it to make the demo's data |
| `dashboard/index.html` | The dashboard: one page, no libraries. The demo and the live version are the same file |
| `cloudformation/infrastructure.yml` | Everything in AWS: bucket, table, Lambda function, schedule, permissions, alarms and image repository |
| `deploy.ps1` | Creates or updates all of that, uploads the Lambda code and runs it once |

Some choices worth knowing about:

- **Devices carry on from where they were.** The Lambda function reads each device's last reading first, so batteries drain and uptime grows from one run to the next, and the history and the live readings are about the same devices.
- **Running the same event twice changes nothing.** Readings are stamped with the scheduled time, so when AWS retries a run it replaces the readings instead of adding more.
- **A failed run fails loudly.** Errors aren't swallowed, so Lambda retries and the CloudWatch alarm goes off.
- **Status and time have their own index**, so finding active devices or a day's readings doesn't scan the whole table.

Live readings are archived in S3 by year, month, day and hour (`realtime/year=…/month=…/day=…/hour=…`), with one JSON reading per line, so a query tool such as Athena can read them and skip the hours it doesn't need.

## API

| Endpoint | What it does |
|---|---|
| `POST /telemetry/ingest` | Save one reading |
| `POST /telemetry/batch` | Save up to 500 readings |
| `POST /telemetry/query` | A device's readings, newest first, with an optional time range |
| `GET /devices/active` | Devices whose newest reading in the last 15 minutes says active. Change it with `?minutes=` |
| `GET /metrics/summary` | Average battery and link quality, and the number of anomalies, over the last 24 hours. Change it with `?hours=`, up to 168 |
| `GET /metrics/overview` | What the dashboard shows: totals, how they changed over time, and each device's newest reading. Also takes `?hours=` |
| `GET /dashboard` | The dashboard page |
| `GET /health` | Whether the service and its AWS connections work |

Every endpoint that touches data needs the key from `API_KEY`, sent in an `X-API-Key` header. Without a key set, the API refuses those requests instead of leaving them open. `/`, `/health` and the empty dashboard page are public. The dashboard asks for the key before it shows anything, and keeps it only until the browser tab is closed.

Readings are validated on the way in: a heart rate of 400 or a battery at 120% is rejected.

## Run it on your computer

You need Python 3.13. This part needs no AWS account.

```bash
git clone https://github.com/Kaustubhk28/wearable-telemetry-pipeline.git
cd wearable-telemetry-pipeline
pip install -r requirements-dev.txt

pytest tests              # AWS is simulated with moto
python data_simulator.py  # writes 7 days of readings to JSON and CSV
```

## Run it on AWS

This creates resources in your AWS account that can cost money. You need the [AWS CLI](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html), signed in, and PowerShell.

1. Create everything. The script shows which account it will use and asks before it starts.

   ```powershell
   .\deploy.ps1
   ```

2. Copy `.env.example` to `.env`. Fill in your credentials, the two names the script printed, and an `API_KEY`.

3. Load the history and start the API.

   ```bash
   python data_simulator.py
   python aws_pipeline.py
   uvicorn fastapi_service:app    # docs at http://localhost:8000/docs
   ```

   Or run the API in a container with `docker compose up --build`.

4. Open the dashboard at http://localhost:8000/dashboard and enter your `API_KEY`. Or ask the API directly:

   ```bash
   curl -H "X-API-Key: your-key" http://localhost:8000/metrics/summary
   ```

**To pause it**, run `.\deploy.ps1 -Paused`. The data stays, and nothing new is written.

**To remove it**, empty the bucket first: in the S3 console, select it and choose **Empty**. That also deletes the old versions of files it keeps, which `aws s3 rm` doesn't. Then delete the rest:

```bash
aws cloudformation delete-stack --stack-name wearable-telemetry-development
```

## Tests

154 tests run on every push, against AWS services simulated with moto. They cover the API, the Lambda function, the loader, the simulator, the numbers behind the dashboard and the CloudFormation template. The workflow also checks the template with cfn-lint, then builds the container and makes sure it starts and refuses requests without a key.

## Not done yet

- `deploy.ps1` and the template have been run against a simulated AWS, but not in a real account yet.
- There's one API key for everyone, with no accounts or rate limits. That's fine for a demo and not for real health data.
- `/metrics/summary` reads every reading in the time range. A large fleet would need totals kept as readings arrive.
- The index has only five status values, so a very large fleet would put too much traffic on each one.
- The API runs on your computer or in a container. The template doesn't host it.
