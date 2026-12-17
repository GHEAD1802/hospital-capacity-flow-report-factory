"""Scoring & analytics: queue/bottleneck analysis, wait-risk forecast,
and evidence-linked operational recommendations.

Every output carries evidence IDs that resolve to a gold-mart row plus
supporting silver record counts/samples. Recommendations are operational
only (staffing flex, transfer coordination, bed-turnaround coordination) —
never clinical. Scores are simple, documented, weighted formulas: a
reviewer can recompute every number by hand from the gold tables.
"""
from __future__ import annotations

import sqlite3

from .transformations import dq_status_summary


def _rows(conn, sql, params=()):
    cur = conn.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _sample_ids(conn, run_id, event_type, unit=None, limit=3):
    sql = ("SELECT event_id FROM silver_events WHERE run_id=? AND event_type=?")
    params: list = [run_id, event_type]
    if unit:
        sql += " AND unit=?"
        params.append(unit)
    sql += " ORDER BY event_time LIMIT ?"
    params.append(limit)
    return [r[0] for r in conn.execute(sql, params)]


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


def analyse(conn: sqlite3.Connection, run_id: str, dq_results: list[dict]) -> dict:
    dq_status = dq_status_summary(dq_results)
    confidence = "high" if dq_status == "PASS" else ("medium" if dq_status.startswith("WARN") else "low")

    waits = _rows(conn, "SELECT * FROM gold_wait_by_triage ORDER BY triage_category")
    occupancy = _rows(conn, "SELECT * FROM gold_unit_occupancy ORDER BY avg_occupancy_rate DESC")
    boarding = _rows(conn, "SELECT * FROM gold_boarding_by_destination ORDER BY avg_boarding_minutes DESC")
    staffing = _rows(conn, "SELECT * FROM gold_staffing_by_unit ORDER BY avg_fill_rate")
    daily = _rows(conn, "SELECT * FROM gold_daily_kpis ORDER BY day")
    hourly = _rows(conn, "SELECT * FROM gold_hourly_flow ORDER BY hour")

    totals = {
        "arrivals": sum(d["arrivals"] or 0 for d in daily),
        "discharges": sum(d["discharges"] or 0 for d in daily),
        "transfers": sum(d["transfers"] or 0 for d in daily),
        "days_covered": len(daily),
        "total_boarding_hours": round(sum(b["total_boarding_hours"] for b in boarding), 1),
    }

    # ---- Evidence registry: every KPI/recommendation cites these IDs ----
    evidence: list[dict] = []

    def add_evidence(eid, label, value, source_table, event_type, unit=None, records=None):
        evidence.append({
            "evidence_id": eid, "label": label, "value": value,
            "source_table": source_table, "supporting_records": records,
            "sample_event_ids": _sample_ids(conn, run_id, event_type, unit),
            "dq_status": dq_status, "confidence": confidence,
        })

    for w in waits:
        add_evidence(f"EV-WAIT-T{w['triage_category']}",
                     f"Triage {w['triage_category']} wait (avg / p90 min)",
                     f"{w['avg_wait_minutes']} / {w['p90_wait_minutes']}",
                     "gold_wait_by_triage", "bed_assigned", "ED", w["patients"])
    for o in occupancy:
        add_evidence(f"EV-OCC-{o['unit']}", f"{o['unit']} avg occupancy",
                     f"{o['avg_occupancy_rate']:.1%} (peak {o['peak_occupancy_rate']:.1%})",
                     "gold_unit_occupancy", "bed_state", o["unit"], o["snapshots"])
    for b in boarding:
        add_evidence(f"EV-BOARD-{b['destination_unit']}",
                     f"Boarding to {b['destination_unit']} (avg / p90 min)",
                     f"{b['avg_boarding_minutes']} / {b['p90_boarding_minutes']}",
                     "gold_boarding_by_destination", "transfer",
                     b["destination_unit"], b["transfers"])
    for s in staffing:
        add_evidence(f"EV-STAFF-{s['unit']}", f"{s['unit']} staffing fill rate",
                     f"{s['avg_fill_rate']:.1%} ({s['understaffed_shifts']} understaffed shifts)",
                     "gold_staffing_by_unit", "staffing_shift", s["unit"], s["shifts"])

    # ---- Bottleneck scoring (0-100, transparent normalisations) ---------
    bottlenecks: list[dict] = []
    ed_occ = next((o for o in occupancy if o["unit"] == "ED"), None)
    wait_t3 = next((w for w in waits if w["triage_category"] == 3), None)
    worst_boarding = boarding[0] if boarding else None
    worst_staffing = staffing[0] if staffing else None
    if wait_t3:
        bottlenecks.append({
            "stage": "ED waiting queue (triage 3)", "evidence_id": "EV-WAIT-T3",
            "score": round(_clamp(wait_t3["p90_wait_minutes"] / 180 * 100), 1),
            "formula": "p90 wait / 180min target ceiling x 100",
            "detail": f"p90 wait {wait_t3['p90_wait_minutes']} min across {wait_t3['patients']} patients"})
    if worst_boarding:
        bottlenecks.append({
            "stage": f"Boarding to {worst_boarding['destination_unit']}",
            "evidence_id": f"EV-BOARD-{worst_boarding['destination_unit']}",
            "score": round(_clamp(worst_boarding["p90_boarding_minutes"] / 360 * 100), 1),
            "formula": "p90 boarding / 360min ceiling x 100",
            "detail": f"p90 boarding {worst_boarding['p90_boarding_minutes']} min; "
                      f"{worst_boarding['total_boarding_hours']} boarding-hours in window"})
    if ed_occ:
        bottlenecks.append({
            "stage": "ED bed occupancy", "evidence_id": "EV-OCC-ED",
            "score": round(_clamp((ed_occ["avg_occupancy_rate"] - 0.70) / 0.30 * 100), 1),
            "formula": "(avg occupancy - 70%) / 30pts x 100",
            "detail": f"avg {ed_occ['avg_occupancy_rate']:.1%}, peak {ed_occ['peak_occupancy_rate']:.1%}, "
                      f"avg {ed_occ['avg_available_beds']} beds available"})
    if worst_staffing:
        bottlenecks.append({
            "stage": f"Staffing fill ({worst_staffing['unit']})",
            "evidence_id": f"EV-STAFF-{worst_staffing['unit']}",
            "score": round(_clamp((1 - worst_staffing["avg_fill_rate"]) / 0.25 * 100), 1),
            "formula": "(1 - fill rate) / 25pts x 100",
            "detail": f"fill {worst_staffing['avg_fill_rate']:.1%}; "
                      f"{worst_staffing['understaffed_shifts']} shifts below 90% fill"})
    if occupancy:
        cleaning_worst = max(occupancy, key=lambda o: o["avg_cleaning_beds"])
        bottlenecks.append({
            "stage": f"Bed turnaround / cleaning ({cleaning_worst['unit']})",
            "evidence_id": f"EV-OCC-{cleaning_worst['unit']}",
            "score": round(_clamp(cleaning_worst["avg_cleaning_beds"] / 8 * 100), 1),
            "formula": "avg beds in cleaning / 8 x 100",
            "detail": f"avg {cleaning_worst['avg_cleaning_beds']} beds in cleaning per snapshot"})
    bottlenecks.sort(key=lambda b: -b["score"])

    # Queue check via Little's Law (L = lambda x W) on the ED waiting queue:
    # a sanity cross-check that observed waits and arrival rate are coherent.
    days = max(totals["days_covered"], 1)
    arrival_rate_per_hour = totals["arrivals"] / (days * 24)
    overall_avg_wait = (sum(w["avg_wait_minutes"] * w["patients"] for w in waits)
                        / max(sum(w["patients"] for w in waits), 1))
    queue_estimate = arrival_rate_per_hour * (overall_avg_wait / 60)

    # ---- Wait-time risk forecast for the next shift (transparent model) --
    recent = hourly[-24:] if len(hourly) >= 24 else hourly
    recent_arrivals = sum(h["arrivals"] or 0 for h in recent)
    recent_outflow = sum((h["discharges"] or 0) + (h["transfers"] or 0) for h in recent)
    net_pressure = recent_arrivals - recent_outflow
    avg_hourly_arrivals = (sum(h["arrivals"] or 0 for h in hourly) / max(len(hourly), 1))
    forecast_arrivals_8h = avg_hourly_arrivals * 8
    risk_components = {
        "net_flow_pressure": round(_clamp(50 + net_pressure / 4), 1),
        "ed_occupancy": round(_clamp(((ed_occ["avg_occupancy_rate"] - 0.70) / 0.30 * 100)
                                     if ed_occ else 0), 1),
        "boarding": round(_clamp(worst_boarding["p90_boarding_minutes"] / 360 * 100)
                          if worst_boarding else 0, 1),
        "staffing_gap": round(_clamp((1 - worst_staffing["avg_fill_rate"]) / 0.25 * 100)
                              if worst_staffing else 0, 1),
    }
    risk_score = round(0.30 * risk_components["net_flow_pressure"]
                       + 0.30 * risk_components["ed_occupancy"]
                       + 0.25 * risk_components["boarding"]
                       + 0.15 * risk_components["staffing_gap"], 1)
    forecast = {
        "horizon": "next 8-hour shift",
        "forecast_arrivals": round(forecast_arrivals_8h),
        "forecast_arrivals_range": [round(forecast_arrivals_8h * 0.8),
                                    round(forecast_arrivals_8h * 1.2)],
        "method": "mean hourly arrivals over the full window x 8, +/-20% band; "
                  "risk = 0.30 net-flow pressure + 0.30 ED occupancy + "
                  "0.25 boarding p90 + 0.15 staffing gap (each 0-100)",
        "risk_score": risk_score,
        "risk_band": "high" if risk_score >= 65 else ("elevated" if risk_score >= 45 else "moderate"),
        "components": risk_components,
        "recent_24h": {"arrivals": recent_arrivals, "outflow": recent_outflow,
                       "net": net_pressure},
        "evidence_ids": [e for e in ("EV-OCC-ED", "EV-WAIT-T3") if any(
            x["evidence_id"] == e for x in evidence)],
        "confidence": confidence, "dq_status": dq_status,
    }

    # ---- Operational recommendations (evidence-linked, non-clinical) -----
    recommendations: list[dict] = []

    def recommend(rid, title, action, evidence_ids, trigger):
        recommendations.append({
            "recommendation_id": rid, "title": title, "action": action,
            "evidence_ids": evidence_ids, "trigger": trigger,
            "confidence": confidence, "dq_status": dq_status,
            "scope": "operational coordination only — not a clinical recommendation",
        })

    if ed_occ and ed_occ["avg_occupancy_rate"] >= 0.80:
        recommend("REC-01", "Activate flex-bed / flex-staffing coordination for peak hours",
                  "Coordinate opening flex ED spaces and flex staffing for the "
                  "10:00-20:00 peak window; re-check occupancy hourly against EV-OCC-ED.",
                  ["EV-OCC-ED", "EV-WAIT-T3"],
                  f"ED avg occupancy {ed_occ['avg_occupancy_rate']:.1%} >= 80%")
    if worst_boarding and worst_boarding["p90_boarding_minutes"] >= 180:
        recommend("REC-02", "Run twice-daily transfer-coordination huddles",
                  "Align ED, bed management, and receiving units on pending transfers; "
                  "sequence bed cleaning to the longest-boarding destinations first.",
                  [f"EV-BOARD-{worst_boarding['destination_unit']}", "EV-OCC-ED"],
                  f"p90 boarding {worst_boarding['p90_boarding_minutes']} min >= 180 min")
    if worst_staffing and worst_staffing["avg_fill_rate"] < 0.92:
        recommend("REC-03", "Draw on the flex staffing pool for understaffed units",
                  f"Prioritise flex-pool cover for {worst_staffing['unit']} shifts forecast "
                  "below 90% fill; publish the fill-rate evidence with the roster request.",
                  [f"EV-STAFF-{worst_staffing['unit']}"],
                  f"{worst_staffing['unit']} fill {worst_staffing['avg_fill_rate']:.1%} < 92%")
    if forecast["risk_band"] in ("elevated", "high"):
        recommend("REC-04", "Pre-position capacity for the next shift",
                  "Brief the incoming shift on the forecast arrival range and net-flow "
                  "pressure; stage transfer paperwork and bed-cleaning priority in advance.",
                  forecast["evidence_ids"],
                  f"wait-risk score {risk_score} ({forecast['risk_band']})")
    if not recommendations:
        recommend("REC-00", "No capacity intervention triggered",
                  "Continue hourly occupancy/boarding monitoring; thresholds not breached "
                  "in this window.", ["EV-OCC-ED"] if ed_occ else [],
                  "all operational thresholds within bounds")

    return {
        "totals": totals, "waits": waits, "occupancy": occupancy, "boarding": boarding,
        "staffing": staffing, "daily": daily, "evidence": evidence,
        "bottlenecks": bottlenecks,
        "queue_check": {
            "arrival_rate_per_hour": round(arrival_rate_per_hour, 2),
            "overall_avg_wait_minutes": round(overall_avg_wait, 1),
            "littles_law_queue_estimate": round(queue_estimate, 1),
            "method": "L = lambda x W (arrival rate/hr x avg wait in hours)"},
        "forecast": forecast, "recommendations": recommendations,
        "dq_status": dq_status, "confidence": confidence,
    }
