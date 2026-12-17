"""CLI: generate -> bronze -> silver -> gold -> DQ -> analytics -> reports.

Usage:
    PYTHONPATH=src python -m hospital_flow --days 30 --seed 42 \
        --output-dir outputs/run

Writes hospital_flow.db, decision_report.md, decision_report.html, and
run_summary.json into the output directory. Synthetic data only.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import SYNTHETIC_DISCLAIMER
from .analytics import analyse
from .contracts import load_bronze
from .generator import generate_events
from .report import render_html, render_markdown
from .transformations import build_gold, build_silver, record_lineage, run_dq_gates


def run_pipeline(days: int = 30, seed: int = 42, output_dir: str | Path = "outputs/run",
                 base_arrivals_per_day: int = 340) -> dict:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    run_id = f"run-seed{seed}-days{days}"
    db_path = output / "hospital_flow.db"
    if db_path.exists():
        db_path.unlink()  # each run is a clean, reproducible rebuild
    conn = sqlite3.connect(db_path)
    try:
        generated = generate_events(days=days, seed=seed,
                                    base_arrivals_per_day=base_arrivals_per_day)
        bronze = load_bronze(conn, generated.events, run_id)
        silver = build_silver(conn, run_id)
        gold = build_gold(conn, run_id)
        dq = run_dq_gates(conn, run_id, bronze["bronze_rows"])
        analysis = analyse(conn, run_id, dq)
        watermark = conn.execute(
            "SELECT watermark_event_time, allowed_lateness_minutes, late_events,"
            " total_events FROM watermarks WHERE run_id=?", (run_id,)).fetchone()
        stage_counts = {"generator": generated.stats, "bronze": bronze,
                        "silver": silver, "gold_rows": gold}
        record_lineage(conn, run_id, "complete", stage_counts, seed=seed, days=days)
        conn.commit()
        lineage = {"run_id": run_id, "seed": seed, "days": days,
                   "stage_counts": stage_counts,
                   "watermark": ({"watermark_event_time": watermark[0],
                                  "allowed_lateness_minutes": watermark[1],
                                  "late_events": watermark[2],
                                  "total_events": watermark[3]} if watermark else None),
                   "drift": bronze["drift_fields"]}
        (output / "decision_report.md").write_text(
            render_markdown(analysis, lineage, dq), encoding="utf-8")
        (output / "decision_report.html").write_text(
            render_html(analysis, lineage, dq), encoding="utf-8")
        summary = {
            "disclaimer": SYNTHETIC_DISCLAIMER,
            "run_id": run_id, "seed": seed, "days": days,
            "dataset": generated.stats, "bronze": bronze, "silver": silver,
            "gold_rows": gold, "dq": dq, "dq_status": analysis["dq_status"],
            "totals": analysis["totals"], "forecast": analysis["forecast"],
            "bottlenecks": analysis["bottlenecks"],
            "recommendations": analysis["recommendations"],
            "outputs": {"db": str(db_path),
                        "markdown": str(output / "decision_report.md"),
                        "html": str(output / "decision_report.html")},
        }
        (output / "run_summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8")
        return summary
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Hospital capacity / ED flow Decision Report Factory (synthetic data only)")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--base-arrivals-per-day", type=int, default=340)
    parser.add_argument("--output-dir", default="outputs/run")
    args = parser.parse_args(argv)
    summary = run_pipeline(days=args.days, seed=args.seed, output_dir=args.output_dir,
                           base_arrivals_per_day=args.base_arrivals_per_day)
    print(SYNTHETIC_DISCLAIMER)
    print(json.dumps({k: summary[k] for k in
                      ("run_id", "dataset", "silver", "dq_status", "totals", "outputs")},
                     indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
