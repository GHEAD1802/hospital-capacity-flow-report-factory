"""Ingestion: data contracts, schema-drift handling, bronze load.

Contract rules are deliberately small and explicit. An event that breaks a
*hard* rule is quarantined (recorded, never silently dropped, never loaded
to silver). Schema drift that is *additive* (new optional fields in v2) is
accepted and logged, which is how a real feed evolves without breaking
consumers. Unknown fields are preserved in the bronze raw JSON.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

KNOWN_EVENT_TYPES = {
    "arrival", "triage", "bed_assigned", "disposition_decision",
    "transfer", "discharge", "bed_state", "staffing_shift",
}
KNOWN_UNITS = {"ED", "OBSERVATION", "MEDSURG", "TELEMETRY", "ICU"}
PATIENT_EVENT_TYPES = {"arrival", "triage", "bed_assigned",
                       "disposition_decision", "transfer", "discharge"}
# Fields introduced by schema v2 (additive drift). v1 events lack them.
V2_OPTIONAL_FIELDS = {"arrival_mode", "bed_zone"}
WATERMARK_LATENESS_MINUTES = 120  # events ingested >2h after event_time are "late"


@dataclass
class ContractResult:
    accepted: bool
    violations: list[str] = field(default_factory=list)
    drift_fields: list[str] = field(default_factory=list)


def _parse(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ")


def validate_event(event: dict) -> ContractResult:
    """Validate one event against the data contract."""
    violations: list[str] = []
    payload = event.get("payload") or {}
    if not event.get("event_id"):
        violations.append("missing_event_id")
    if event.get("event_type") not in KNOWN_EVENT_TYPES:
        violations.append(f"unknown_event_type:{event.get('event_type')}")
    if event.get("unit") not in KNOWN_UNITS:
        violations.append(f"unknown_unit:{event.get('unit')}")
    if event.get("event_type") in PATIENT_EVENT_TYPES and not event.get("patient_id"):
        violations.append("missing_patient_id")
    triage = event.get("triage_category")
    if triage is not None and triage not in (1, 2, 3, 4, 5):
        violations.append(f"invalid_triage_category:{triage}")
    wait = payload.get("wait_minutes")
    if wait is not None and (not isinstance(wait, (int, float)) or wait < 0):
        violations.append("negative_or_invalid_wait_minutes")
    boarding = payload.get("boarding_minutes")
    if boarding is not None and (not isinstance(boarding, (int, float)) or boarding < 0):
        violations.append("negative_or_invalid_boarding_minutes")
    for key in ("event_time", "ingest_time"):
        try:
            _parse(event[key])
        except (KeyError, TypeError, ValueError):
            violations.append(f"invalid_{key}")
    drift = sorted(set(payload) & V2_OPTIONAL_FIELDS)
    return ContractResult(accepted=not violations, violations=violations, drift_fields=drift)


def is_late(event: dict, watermark_minutes: int = WATERMARK_LATENESS_MINUTES) -> bool:
    """True when ingest lag exceeds the allowed-lateness watermark."""
    lag = (_parse(event["ingest_time"]) - _parse(event["event_time"])).total_seconds() / 60
    return lag > watermark_minutes


def event_fingerprint(event: dict) -> str:
    """Stable hash of the canonical event, used for lineage/dedupe auditing."""
    canonical = json.dumps(event, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


BRONZE_DDL = """
CREATE TABLE IF NOT EXISTS bronze_events (
    ingest_seq     INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT NOT NULL,
    event_type     TEXT,
    patient_id     TEXT,
    unit           TEXT,
    event_time     TEXT,
    ingest_time    TEXT,
    triage_category INTEGER,
    schema_version INTEGER,
    raw_json       TEXT NOT NULL,
    fingerprint    TEXT NOT NULL,
    run_id         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contract_violations (
    event_id   TEXT,
    violation  TEXT NOT NULL,
    raw_json   TEXT NOT NULL,
    run_id     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_drift_log (
    schema_version INTEGER,
    drift_field    TEXT NOT NULL,
    event_count    INTEGER NOT NULL,
    run_id         TEXT NOT NULL,
    PRIMARY KEY (schema_version, drift_field, run_id)
);
"""


def load_bronze(conn: sqlite3.Connection, events: list[dict], run_id: str) -> dict:
    """Load every received event to bronze; record violations + drift.

    Bronze is append-only and keeps duplicates and invalid rows verbatim —
    cleaning decisions happen in silver, with the evidence preserved here.
    """
    conn.executescript(BRONZE_DDL)
    drift_counts: dict[tuple[int, str], int] = {}
    violation_rows = 0
    for event in events:
        result = validate_event(event)
        raw = json.dumps(event, sort_keys=True)
        conn.execute(
            "INSERT INTO bronze_events (event_id, event_type, patient_id, unit,"
            " event_time, ingest_time, triage_category, schema_version, raw_json,"
            " fingerprint, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (event.get("event_id"), event.get("event_type"), event.get("patient_id"),
             event.get("unit"), event.get("event_time"), event.get("ingest_time"),
             event.get("triage_category"), event.get("schema_version"), raw,
             event_fingerprint(event), run_id))
        for violation in result.violations:
            conn.execute("INSERT INTO contract_violations VALUES (?,?,?,?)",
                         (event.get("event_id"), violation, raw, run_id))
            violation_rows += 1
        for drift_field in result.drift_fields:
            key = (event.get("schema_version") or 1, drift_field)
            drift_counts[key] = drift_counts.get(key, 0) + 1
    for (version, drift_field), count in sorted(drift_counts.items()):
        conn.execute("INSERT OR REPLACE INTO schema_drift_log VALUES (?,?,?,?)",
                     (version, drift_field, count, run_id))
    conn.commit()
    return {"bronze_rows": len(events), "violation_rows": violation_rows,
            "drift_fields": {f"v{v}:{f}": c for (v, f), c in sorted(drift_counts.items())}}
