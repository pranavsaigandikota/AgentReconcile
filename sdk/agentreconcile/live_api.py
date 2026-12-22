"""Authenticated API and durable records for live investigations."""

from dataclasses import asdict
from functools import lru_cache
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import sqlite3
from threading import BoundedSemaphore, Lock
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints

from .live import Investigator
from .live_models import BedrockModel, GatewayModel, OllamaModel
from .telemetry import ActuatorTelemetry, CloudWatchTelemetry

router = APIRouter(prefix="/live", tags=["Live investigations"])
slots = BoundedSemaphore(2)
LOG = logging.getLogger(__name__)


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=8, max_length=1500)]
    strategy: Literal["selective", "full_rerun"] = "selective"


class RecordStore:
    def __init__(self, database_path, dsn):
        self.database_path = Path(database_path)
        self.dsn = dsn
        self.initialized = False
        self.schema_lock = Lock()

    def connect(self):
        if self.dsn:
            import psycopg
            return psycopg.connect(self.dsn, connect_timeout=5, options="-c statement_timeout=10000 -c lock_timeout=3000")
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(self.database_path, timeout=5)

    def operation(self, statement, arguments=(), many=False):
        connection = self.connect()
        try:
            if not self.initialized:
                self.initialize(connection)
            if self.dsn:
                statement = statement.replace("?", "%s")
            cursor = connection.execute(statement, arguments)
            answer = [json.loads(row[0]) for row in cursor.fetchall()] if many else None
            connection.commit()
            return answer
        finally:
            connection.close()

    def initialize(self, connection):
        with self.schema_lock:
            if self.initialized:
                return
            if self.dsn:
                connection.execute("SELECT pg_advisory_xact_lock(28482, 41695)")
            connection.execute("""CREATE TABLE IF NOT EXISTS live_investigations
                               (id TEXT PRIMARY KEY, checked_at TEXT NOT NULL, payload TEXT NOT NULL)""")
            connection.execute("""CREATE INDEX IF NOT EXISTS live_investigations_recent
                               ON live_investigations (checked_at DESC)""")
            connection.commit()
            self.initialized = True

    def save(self, record):
        self.operation("INSERT INTO live_investigations (id, checked_at, payload) VALUES (?, ?, ?)",
                       (record.id, record.checked_at, json.dumps(asdict(record), allow_nan=False)))

    def list(self):
        records = self.operation("SELECT payload FROM live_investigations ORDER BY checked_at DESC LIMIT 25", many=True)
        return [{key: item[key] for key in (
            "id", "target", "model", "status", "checked_at", "elapsed_ms", "repairs")} for item in records]

    def get(self, run_id):
        items = self.operation("SELECT payload FROM live_investigations WHERE id = ?", (str(run_id),), many=True)
        return items[0] if items else None


def authorize(authorization):
    token = os.getenv("AR_LIVE_TOKEN", "")
    if len(token) < 24:
        raise HTTPException(503, "Live investigations are not enabled")
    expected = hashlib.sha256(f"Bearer {token}".encode()).digest()
    candidate = hashlib.sha256((authorization or "").encode()).digest()
    if not hmac.compare_digest(expected, candidate):
        raise HTTPException(401, "Live investigation credentials required")


@lru_cache
def services():
    provider = os.getenv("AR_LIVE_PROVIDER", "")
    region = os.getenv("AWS_REGION", "us-east-1")
    source = os.getenv("AR_LIVE_TELEMETRY", "actuator")
    if provider == "bedrock" or source == "cloudwatch":
        import boto3
        from botocore.config import Config
        cloud = boto3.Session(region_name=region)
        read_config = Config(connect_timeout=3, read_timeout=8, retries={"total_max_attempts": 1})
    if provider == "ollama":
        model = OllamaModel(os.getenv("AR_OLLAMA_URL", "http://127.0.0.1:11434"),
                            os.environ["AR_LIVE_MODEL"])
    elif provider == "gateway":
        model = GatewayModel(os.getenv("AR_ENGINE_URL", "http://127.0.0.1:8080"),
                             os.environ["AR_LIVE_MODEL"], os.environ["AR_TOKEN"])
    elif provider == "bedrock":
        config = Config(connect_timeout=3, read_timeout=13, retries={"total_max_attempts": 1})
        model = BedrockModel(cloud.client("bedrock-runtime", config=config), os.environ["AR_LIVE_MODEL"])
    else:
        raise ValueError("A live model provider must be configured")
    if source == "cloudwatch":
        telemetry = CloudWatchTelemetry(
            cloud.client("ecs", config=read_config), cloud.client("elbv2", config=read_config),
            cloud.client("cloudwatch", config=read_config), cloud.client("logs", config=read_config),
            os.environ["AR_LIVE_ECS_CLUSTER"], os.environ["AR_LIVE_ECS_SERVICE"], os.environ["AR_LIVE_ALB_SUFFIX"],
            os.environ["AR_LIVE_TARGET_GROUP"], os.environ["AR_LIVE_LOG_GROUP"],
        )
    elif source == "actuator":
        telemetry = ActuatorTelemetry(os.getenv("AR_ENGINE_URL", "http://127.0.0.1:8080"))
    else:
        raise ValueError("Unknown telemetry provider")
    dsn = os.getenv("AR_LIVE_DB_DSN", "")
    if not dsn and os.getenv("AR_LIVE_DB_HOST"):
        from psycopg.conninfo import make_conninfo
        dsn = make_conninfo(host=os.environ["AR_LIVE_DB_HOST"],
                            dbname=os.getenv("AR_LIVE_DB_NAME", "agentreconcile"),
                            user=os.getenv("AR_LIVE_DB_USER", "agentreconcile"),
                            password=os.environ["AR_LIVE_DB_PASSWORD"],
                            sslmode=os.getenv("AR_LIVE_DB_SSLMODE", "require"),
                            sslrootcert=os.getenv("AR_LIVE_DB_SSLROOTCERT", "/app/rds-ca.pem"))
    return Investigator(telemetry, model, seconds=42 if provider == "bedrock" else 120), RecordStore(
        os.getenv("AR_LIVE_DB_PATH", ".agentreconcile/live.sqlite3"), dsn,
    )


def configured():
    try:
        return services()
    except (KeyError, ValueError, OSError) as error:
        LOG.error("Live investigation configuration failed type=%s", type(error).__name__)
        raise HTTPException(503, "Live investigation service configuration is incomplete") from error


@router.get("/settings")
def settings(authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    investigator, _ = configured()
    return {"target": investigator.telemetry.target, "provider": investigator.model.provider,
            "model": investigator.model.model, "tools": investigator.telemetry.tools}


@router.post("/runs")
def investigate(request: InvestigationRequest, authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    investigator, store = configured()
    if not slots.acquire(blocking=False):
        raise HTTPException(429, "The live investigation queue is full")
    try:
        record = investigator.run(request.question, request.strategy)
        store.save(record)
        return asdict(record)
    except Exception as error:
        LOG.error("Live investigation failed type=%s", type(error).__name__)
        raise HTTPException(502, "The live investigation provider or record store is unavailable") from error
    finally:
        slots.release()


@router.get("/runs")
def list_runs(authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    _, store = configured()
    return store.list()


@router.get("/runs/{run_id}")
def get_run(run_id: UUID, authorization: Annotated[str | None, Header()] = None):
    authorize(authorization)
    _, store = configured()
    record = store.get(run_id)
    if record is None:
        raise HTTPException(404, "Live investigation not found")
    return record
