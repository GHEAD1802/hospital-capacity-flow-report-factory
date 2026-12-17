"""Medallion transformations: bronze -> silver -> gold, DQ gates, lineage.

Silver = contract-valid, de-duplicated, typed events with event-time
semantics (late flag vs the 2h watermark). Gold = KPI marts the report
factory reads. Every stage writes lineage/run metadata so any number in a
report can be traced back to a run, a table, and supporting records.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone

from .contracts import WATERMARK_LATENESS_MINUTES


def percentile(values: list[float], pct: float) -> float:
    """Nearest-rank percentile; transparent and dependency-free."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, int(round(pct / 100 * len(ordered))))
    return ordered[min(rank, len(ordered)) - 1]


SILVER_DDL = """
CREATE TABLE IF NOT EXISTS silver_events (
    event_id TEXT PRIMARY KEY,
    event_type TEXT NOT NULL,
    patient_id TEXT,
    unit TEXT NOT NULL,
    event_time TEXT NOT NULL,
    ingest_time TEXT NOT NULL,
    ingest_lag_minutes REAL NOT NULL,
    is_late INTEGER NOT NULL,
    triage_category INTEGER,
    schema_version INTEGER,
    wait_minutes REAL,
    boarding_minutes REAL,
    disposition TEXT,
    capacity INTEGER, occupied INTEGER, available INTEGER, cleaning INTEGER,
    planned_staff INTEGER, actual_staff INTEGER,
    run_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watermarks (
    run_id TEXT PRIMARY KEY,
    watermark_event_time TEXT NOT NULL,
    allowed_lateness_minutes INTEGER NOT NULL,
    late_events INTEGER NOT NULL,
    total_events INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lineage_runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    seed INTEGER, days INTEGER,
    stage TEXT NOT NULL,
    detail_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dq_results (
    run_id TEXT NOT NULL,
    check_name TEXT NOT NULL,
    status TEXT NOT NULL,           -- pass | warn | fail
    observed REAL NOT NULL,
    threshold REAL NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (run_id, check_name)
);
"""


def record_lineage(conn, run_id, stage, detail: dict, seed=None, days=None):
    conn.execute(
        "INSERT OR REPLACE INTO lineage_runs VALUES (?,?,?,?,?,?)",
        (run_id, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), seed, days,
         stage, json.dumps(detail, sort_keys=True)))


def build_silver(conn: sqlite3.Connection, run_id: str) -> dict:
    conn.executescript(SILVER_DDL)
    quarantined = {r[0] for r in conn.execute(
        "SELECT DISTINCT event_id FROM contract_violations WHERE run_id=?", (run_id,))}
    rows = conn.execute(
        "SELECT raw_json FROM bronze_events WHERE run_id=? ORDER BY ingest_seq",
        (run_id,)).fetchall()
    seen: set[str] = set()
    duplicates = late = inserted = 0
    max_event_time = None
    for (raw,) in rows:
        event = json.loads(raw)
        if event["event_id"] in quarantined:
            continue
        if event["event_id"] in seen:
            duplicates += 1
            continue
        seen.add(event["event_id"])
        payload = event.get("payload") or {}
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        lag = (datetime.strptime(event["ingest_time"], fmt)
               - datetime.strptime(event["event_time"], fmt)).total_seconds() / 60
        is_late = 1 if lag > WATERMARK_LATENESS_MINUTES else 0
        late += is_late
        max_event_time = max(max_event_time or event["event_time"], event["event_time"])
        conn.execute(
            "INSERT OR IGNORE INTO silver_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (event["event_id"], event["event_type"], event.get("patient_id"), event["unit"],
             event["event_time"], event["ingest_time"], round(lag, 1), is_late,
             event.get("triage_category"), event.get("schema_version"),
             payload.get("wait_minutes"), payload.get("boarding_minutes"),
             payload.get("disposition"), payload.get("capacity"), payload.get("occupied"),
             payload.get("available"), payload.get("cleaning"),
             payload.get("planned_staff"), payload.get("actual_staff"), run_id))
        inserted += 1
    # Watermark = latest event time seen minus allowed lateness. Events that
    # arrived after their event time + lateness are flagged late, not dropped:
    # operational reports prefer a flagged correction over a silent hole.
    if max_event_time:
        wm = (datetime.strptime(max_event_time, "%Y-%m-%dT%H:%M:%SZ")
              - timedelta(minutes=WATERMARK_LATENESS_MINUTES))
        conn.execute("INSERT OR REPLACE INTO watermarks VALUES (?,?,?,?,?)",
                     (run_id, wm.strftime("%Y-%m-%dT%H:%M:%SZ"),
                      WATERMARK_LATENESS_MINUTES, late, inserted))
    conn.commit()
    return {"silver_rows": inserted, "duplicates_removed": duplicates,
            "quarantined_events": len(quarantined), "late_events": late}


GOLD_DDL = """
CREATE TABLE IF NOT EXISTS gold_hourly_flow (
    hour TEXT PRIMARY KEY, arrivals INTEGER, discharges INTEGER,
    transfers INTEGER, net_flow INTEGER);
CREATE TABLE IF NOT EXISTS gold_wait_by_triage (
    triage_category INTEGER PRIMARY KEY, patients INTEGER,
    avg_wait_minutes REAL, p90_wait_minutes REAL, max_wait_minutes REAL);
CREATE TABLE IF NOT EXISTS gold_unit_occupancy (
    unit TEXT PRIMARY KEY, snapshots INTEGER, avg_occupancy_rate REAL,
    peak_occupancy_rate REAL, avg_available_beds REAL, avg_cleaning_beds REAL);
CREATE TABLE IF NOT EXISTS gold_boarding_by_destination (
    destination_unit TEXT PRIMARY KEY, transfers INTEGER,
    avg_boarding_minutes REAL, p90_boarding_minutes REAL, total_boarding_hours REAL);
CREATE TABLE IF NOT EXISTS gold_staffing_by_unit (
    unit TEXT PRIMARY KEY, shifts INTEGER, avg_fill_rate REAL, understaffed_shifts INTEGER);
CREATE TABLE IF NOT EXISTS gold_daily_kpis (
    day TEXT PRIMARY KEY, arrivals INTEGER, discharges INTEGER, transfers INTEGER,
    avg_wait_minutes REAL, avg_boarding_minutes REAL);
"""


def build_gold(conn: sqlite3.Connection, run_id: str) -> dict:
    conn.executescript(GOLD_DDL)
    for table in ("gold_hourly_flow", "gold_wait_by_triage", "gold_unit_occupancy",
                  "gold_boarding_by_destination", "gold_staffing_by_unit", "gold_daily_kpis"):
        conn.execute(f"DELETE FROM {table}")
    conn.execute("""
        INSERT INTO gold_hourly_flow
        SELECT substr(event_time,1,13) || ':00',
          SUM(event_type='arrival'), SUM(event_type='discharge'), SUM(event_type='transfer'),
          SUM(event_type='arrival') - SUM(event_type='discharge') - SUM(event_type='transfer')
        FROM silver_events WHERE run_id=?
          AND event_type IN ('arrival','discharge','transfer')
        GROUP BY 1 ORDER BY 1""", (run_id,))
    # Wait / boarding percentiles computed in Python (transparent nearest-rank).
    for triage, in conn.execute(
            "SELECT DISTINCT triage_category FROM silver_events WHERE run_id=?"
            " AND event_type='bed_assigned' AND triage_category IS NOT NULL", (run_id,)):
        waits = [r[0] for r in conn.execute(
            "SELECT wait_minutes FROM silver_events WHERE run_id=? AND event_type='bed_assigned'"
            " AND triage_category=? AND wait_minutes IS NOT NULL", (run_id, triage))]
        conn.execute("INSERT INTO gold_wait_by_triage VALUES (?,?,?,?,?)",
                     (triage, len(waits), round(sum(waits) / len(waits), 1),
                      round(percentile(waits, 90), 1), round(max(waits), 1)))
    conn.execute("""
        INSERT INTO gold_unit_occupancy
        SELECT unit, COUNT(*), ROUND(AVG(1.0*occupied/capacity),4),
               ROUND(MAX(1.0*occupied/capacity),4), ROUND(AVG(available),1), ROUND(AVG(cleaning),1)
        FROM silver_events WHERE run_id=? AND event_type='bed_state' AND capacity>0
        GROUP BY unit""", (run_id,))
    for (unit,) in conn.execute(
            "SELECT DISTINCT unit FROM silver_events WHERE run_id=? AND event_type='transfer'",
            (run_id,)):
        board = [r[0] for r in conn.execute(
            "SELECT boarding_minutes FROM silver_events WHERE run_id=? AND event_type='transfer'"
            " AND unit=? AND boarding_minutes IS NOT NULL", (run_id, unit))]
        conn.execute("INSERT INTO gold_boarding_by_destination VALUES (?,?,?,?,?)",
                     (unit, len(board), round(sum(board) / len(board), 1),
                      round(percentile(board, 90), 1), round(sum(board) / 60, 1)))
    conn.execute("""
        INSERT INTO gold_staffing_by_unit
        SELECT unit, COUNT(*), ROUND(AVG(1.0*actual_staff/planned_staff),4),
               SUM(1.0*actual_staff/planned_staff < 0.9)
        FROM silver_events WHERE run_id=? AND event_type='staffing_shift' AND planned_staff>0
        GROUP BY unit""", (run_id,))
    conn.execute("""
        INSERT INTO gold_daily_kpis
        SELECT substr(event_time,1,10),
          SUM(event_type='arrival'), SUM(event_type='discharge'), SUM(event_type='transfer'),
          ROUND(AVG(wait_minutes),1), ROUND(AVG(boarding_minutes),1)
        FROM silver_events WHERE run_id=? GROUP BY 1 ORDER BY 1""", (run_id,))
    conn.commit()
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
              for t in ("gold_hourly_flow", "gold_wait_by_triage", "gold_unit_occupancy",
                        "gold_boarding_by_destination", "gold_staffing_by_unit",
                        "gold_daily_kpis")}
    return counts


def run_dq_gates(conn: sqlite3.Connection, run_id: str, bronze_rows: int) -> list[dict]:
    """Data-quality gates. A 'fail' does not delete data — it lowers the
    confidence attached to every recommendation in the report."""
    conn.executescript(SILVER_DDL)
    silver = conn.execute("SELECT COUNT(*) FROM silver_events WHERE run_id=?",
                          (run_id,)).fetchone()[0]
    quarantined = conn.execute(
        "SELECT COUNT(DISTINCT event_id) FROM contract_violations WHERE run_id=?",
        (run_id,)).fetchone()[0]
    late = conn.execute("SELECT COALESCE(SUM(is_late),0) FROM silver_events WHERE run_id=?",
                        (run_id,)).fetchone()[0]
    arrivals = conn.execute(
        "SELECT COUNT(DISTINCT patient_id) FROM silver_events WHERE run_id=? AND event_type='arrival'",
        (run_id,)).fetchone()[0]
    completed = conn.execute(
        "SELECT COUNT(DISTINCT patient_id) FROM silver_events WHERE run_id=?"
        " AND event_type IN ('discharge','transfer')", (run_id,)).fetchone()[0]
    bad_occupancy = conn.execute(
        "SELECT COUNT(*) FROM silver_events WHERE run_id=? AND event_type='bed_state'"
        " AND (occupied<0 OR occupied>capacity)", (run_id,)).fetchone()[0]

    def gate(name, observed, warn_at, fail_at, detail):
        status = "fail" if observed > fail_at else ("warn" if observed > warn_at else "pass")
        conn.execute("INSERT OR REPLACE INTO dq_results VALUES (?,?,?,?,?,?)",
                     (run_id, name, status, round(observed, 4), fail_at, detail))
        return {"check_name": name, "status": status, "observed": round(observed, 4),
                "threshold": fail_at, "detail": detail}

    results = [
        gate("quarantine_rate", quarantined / max(bronze_rows, 1), 0.001, 0.01,
             f"{quarantined} contract-violating events quarantined of {bronze_rows} received"),
        gate("late_event_rate", late / max(silver, 1), 0.02, 0.10,
             f"{late} silver events arrived beyond the {WATERMARK_LATENESS_MINUTES}min watermark"),
        gate("incomplete_journey_rate", 1 - completed / max(arrivals, 1), 0.02, 0.10,
             f"{completed} of {arrivals} synthetic arrivals reached discharge/transfer in-window"),
        gate("occupancy_sanity_violations", float(bad_occupancy), 0, 0,
             f"{bad_occupancy} bed-state snapshots with occupied outside [0, capacity]"),
    ]
    conn.commit()
    return results


def dq_status_summary(results: list[dict]) -> str:
    if any(r["status"] == "fail" for r in results):
        return "FAIL — treat KPIs as indicative only"
    if any(r["status"] == "warn" for r in results):
        return "WARN — usable, with flagged caveats"
    return "PASS"
