"""
traffic_probe_pipeline — reference Airflow DAG for the capstone.

This DAG simulates a daily traffic data pipeline that:
1. Fetches probe data from the traffic-api
2. Validates the data schema
3. Loads it into the data warehouse

Failures in step 1 occur when the traffic-api is unhealthy (bad deployment).
"""

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator

import urllib.request
import json

TRAFFIC_API_URL = "http://cicd-traffic-api:8000"


def fetch_probe_data(**context):
    """Fetch probe data from the traffic-api. Fails if the API is unhealthy."""
    with urllib.request.urlopen(f"{TRAFFIC_API_URL}/probes", timeout=10) as r:
        data = json.loads(r.read())
    if not data:
        raise ValueError("traffic-api returned empty probe data")
    context["ti"].xcom_push(key="probe_count", value=len(data.get("probes", [])))


def validate_schema(**context):
    """Validate the probe data schema."""
    count = context["ti"].xcom_pull(key="probe_count")
    if count == 0:
        raise ValueError("No probe records to validate")


def load_to_warehouse(**context):
    """Load validated probe data to the data warehouse (simulated)."""
    count = context["ti"].xcom_pull(key="probe_count")
    print(f"Loaded {count} probe records to warehouse")


with DAG(
    dag_id="traffic_probe_pipeline",
    description="Daily traffic probe data ingestion pipeline",
    schedule_interval="@daily",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    default_args={
        "retries": 0,  # Agent handles retries — no Airflow-level retries
        "retry_delay": timedelta(minutes=5),
    },
    tags=["traffic", "data-pipeline"],
) as dag:

    fetch = PythonOperator(
        task_id="fetch_probe_data",
        python_callable=fetch_probe_data,
    )

    validate = PythonOperator(
        task_id="validate_schema",
        python_callable=validate_schema,
    )

    load = PythonOperator(
        task_id="load_to_warehouse",
        python_callable=load_to_warehouse,
    )

    fetch >> validate >> load
