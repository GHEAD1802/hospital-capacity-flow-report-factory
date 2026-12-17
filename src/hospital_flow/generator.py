"""Deterministic synthetic event generator.

Produces tens of thousands of operational flow events at runtime so no
massive dataset needs to be committed. Everything here is invented:
synthetic patient ids, synthetic units, synthetic timestamps. There is
no real patient data and no clinical content — triage category is used
only as an operational queue-priority label (1 = seen first .. 5 = last),
exactly as a flow dashboard would bucket waiting-room queues.

Injected realism (all deterministic for a given seed):
  * late events (ingest_time well after event_time) and, because events
    are emitted in ingest order, out-of-order event times;
  * exact duplicates (same event_id) for de-duplication to remove;
  * schema drift: schema_version 2 events carry extra optional fields
    (``arrival_mode`` / ``bed_zone``) that v1 events do not;
  * a small number of contract violations (invalid triage category,
    missing patient id, negative wait) for the contract layer to quarantine.
"""
from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

UNITS = ("ED", "OBSERVATION", "MEDSURG", "TELEMETRY", "ICU")
# Total synthetic bed capacity per unit (operational planning numbers only).
UNIT_CAPACITY = {"ED": 48, "OBSERVATION": 24, "MEDSURG": 120, "TELEMETRY": 64, "ICU": 28}
# Relative arrival intensity by hour of day (peak late morning -> evening).
HOUR_WEIGHTS = [3, 2, 2, 2, 2, 3, 5, 7, 9, 11, 13, 14, 14, 13, 13, 13, 12, 12, 11, 10, 9, 8, 6, 4]
TRIAGE_WEIGHTS = [0.02, 0.13, 0.42, 0.31, 0.12]  # categories 1..5


@dataclass
class GenerationResult:
    events: list[dict]
    stats: dict = field(default_factory=dict)


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def generate_events(days: int = 30, seed: int = 42,
                    base_arrivals_per_day: int = 340,
                    start: datetime | None = None) -> GenerationResult:
    """Generate synthetic flow events in *ingest* order (out-of-order by event time)."""
    if days < 1:
        raise ValueError("days must be >= 1")
    rng = random.Random(seed)
    start = start or datetime(2026, 1, 5, tzinfo=timezone.utc)
    events: list[dict] = []
    seq = 0

    def emit(event_type, event_time, patient_id, unit, triage, payload, schema_version):
        nonlocal seq
        seq += 1
        # Ingest delay: mostly minutes, ~5% late by hours (watermark exercise).
        roll = rng.random()
        if roll < 0.04:
            delay_min = rng.uniform(130, 480)      # late: beyond 2h watermark
        elif roll < 0.12:
            delay_min = rng.uniform(35, 120)       # slow but within watermark
        else:
            delay_min = rng.uniform(1, 30)
        events.append({
            "event_id": f"EVT-{seq:07d}",
            "event_type": event_type,
            "patient_id": patient_id,
            "unit": unit,
            "event_time": _iso(event_time),
            "ingest_time": _iso(event_time + timedelta(minutes=delay_min)),
            "triage_category": triage,
            "schema_version": schema_version,
            "source_system": "synthetic_flow_feed",
            "payload": payload,
        })

    patient_seq = 0
    for day in range(days):
        day_start = start + timedelta(days=day)
        weekend = day_start.weekday() >= 5
        # Weekend / mid-week demand shape + noise, deterministic per seed.
        demand_factor = (0.88 if weekend else 1.0) * rng.uniform(0.92, 1.10)
        arrivals_today = max(1, int(round(base_arrivals_per_day * demand_factor)))
        schema_version = 2 if day >= days // 2 else 1  # mid-run schema drift

        for _ in range(arrivals_today):
            patient_seq += 1
            pid = f"SYN-P-{patient_seq:06d}"
            hour = rng.choices(range(24), weights=HOUR_WEIGHTS)[0]
            arrival = day_start + timedelta(hours=hour, minutes=rng.uniform(0, 59))
            triage = rng.choices([1, 2, 3, 4, 5], weights=TRIAGE_WEIGHTS)[0]
            peak = 1.35 if 10 <= hour <= 20 else 0.8
            payload = {"arrival_source": rng.choice(["walk_in", "ambulance", "referral"])}
            if schema_version == 2:
                payload["arrival_mode"] = payload["arrival_source"]  # drift: new field
            emit("arrival", arrival, pid, "ED", triage, payload, schema_version)

            triage_time = arrival + timedelta(minutes=rng.uniform(4, 28))
            emit("triage", triage_time, pid, "ED", triage,
                 {"queue_priority": triage}, schema_version)

            # Wait for an ED bed: lower-acuity (higher category) waits longer,
            # and waits stretch at peak hours. Operational queueing only.
            base_wait = {1: 2, 2: 14, 3: 48, 4: 86, 5: 124}[triage]
            wait_min = max(1.0, rng.gauss(base_wait * peak, base_wait * 0.45))
            bed_time = triage_time + timedelta(minutes=wait_min)
            bed_payload = {"bed_id": f"ED-BED-{rng.randint(1, UNIT_CAPACITY['ED']):02d}",
                           "wait_minutes": round(wait_min, 1)}
            if schema_version == 2:
                bed_payload["bed_zone"] = rng.choice(["A", "B", "C"])  # drift field
            emit("bed_assigned", bed_time, pid, "ED", triage, bed_payload, schema_version)

            treatment_min = rng.uniform(45, 300) * (1.25 if triage <= 2 else 1.0)
            decision_time = bed_time + timedelta(minutes=treatment_min)
            roll = rng.random()
            disposition = "discharge" if roll < 0.62 else ("admit" if roll < 0.90 else "observation")
            emit("disposition_decision", decision_time, pid, "ED", triage,
                 {"disposition": disposition}, schema_version)

            if disposition == "discharge":
                emit("discharge", decision_time + timedelta(minutes=rng.uniform(10, 70)),
                     pid, "ED", triage, {"disposition": "discharge"}, schema_version)
            else:
                dest = "OBSERVATION" if disposition == "observation" else rng.choice(
                    ["MEDSURG", "MEDSURG", "TELEMETRY", "ICU"])
                # Boarding: decision -> physical transfer. Longer in the evening
                # and on weekends, when downstream beds free up more slowly.
                boarding = rng.uniform(25, 240) * (1.5 if 16 <= hour <= 23 else 1.0) \
                    * (1.25 if weekend else 1.0)
                emit("transfer", decision_time + timedelta(minutes=boarding),
                     pid, dest, triage,
                     {"from_unit": "ED", "to_unit": dest,
                      "boarding_minutes": round(boarding, 1)}, schema_version)

        # Hourly bed-state snapshots per unit (occupancy / cleaning / available).
        for unit in UNITS:
            capacity = UNIT_CAPACITY[unit]
            for hour in range(24):
                t = day_start + timedelta(hours=hour)
                day_curve = 0.62 + 0.28 * (1 - abs(hour - 15) / 15)  # fills by afternoon
                occ_rate = min(0.99, max(0.25, rng.gauss(day_curve, 0.07)
                                         + (0.05 if unit == "ED" and 10 <= hour <= 20 else 0)))
                occupied = int(round(capacity * occ_rate))
                cleaning = rng.randint(0, max(1, capacity // 16))
                emit("bed_state", t, None, unit, None,
                     {"capacity": capacity, "occupied": occupied,
                      "cleaning": cleaning,
                      "available": max(0, capacity - occupied - cleaning)},
                     schema_version)
        # Staffing shifts: 3 per unit per day (operational roster counts only).
        for unit in UNITS:
            for shift, hour in (("night", 0), ("day", 8), ("evening", 16)):
                planned = max(2, UNIT_CAPACITY[unit] // 6)
                actual = max(1, int(round(planned * rng.uniform(0.78, 1.05))))
                emit("staffing_shift", day_start + timedelta(hours=hour), None, unit, None,
                     {"shift": shift, "planned_staff": planned, "actual_staff": actual},
                     schema_version)

    # --- Deterministic anomalies -------------------------------------------
    # Exact duplicates (~0.5%): same event_id, bronze keeps, silver dedupes.
    dup_count = max(1, len(events) // 200)
    for src in rng.sample(events, dup_count):
        events.append(dict(src, payload=dict(src["payload"])))
    # Contract violations the ingestion layer must quarantine.
    bad_base = start + timedelta(days=max(0, days - 1), hours=12)
    violations = [
        ("arrival", None, "ED", 3, {"arrival_source": "walk_in"}),          # missing patient
        ("triage", "SYN-P-BAD01", "ED", 9, {"queue_priority": 9}),          # invalid triage
        ("bed_assigned", "SYN-P-BAD02", "ED", 4, {"bed_id": "ED-BED-01",
                                                  "wait_minutes": -12.0}),  # negative wait
        ("arrival", "SYN-P-BAD03", "NOWHERE", 3, {}),                       # unknown unit
        ("mystery_event", "SYN-P-BAD04", "ED", 3, {}),                      # unknown type
    ]
    for i, (etype, pid, unit, triage, payload) in enumerate(violations):
        seq += 1
        events.append({
            "event_id": f"EVT-BAD-{i + 1:03d}", "event_type": etype, "patient_id": pid,
            "unit": unit, "event_time": _iso(bad_base + timedelta(minutes=i)),
            "ingest_time": _iso(bad_base + timedelta(minutes=i + 5)),
            "triage_category": triage, "schema_version": 2,
            "source_system": "synthetic_flow_feed", "payload": payload,
        })

    # Emit in ingest order => event times arrive out of order downstream.
    events.sort(key=lambda e: (e["ingest_time"], e["event_id"]))
    stats = {
        "total_events": len(events),
        "patients": patient_seq,
        "days": days,
        "seed": seed,
        "by_type": dict(sorted(Counter(e["event_type"] for e in events).items())),
        "duplicates_injected": dup_count,
        "contract_violations_injected": len(violations),
        "schema_versions": dict(sorted(Counter(str(e["schema_version"]) for e in events).items())),
    }
    return GenerationResult(events=events, stats=stats)
