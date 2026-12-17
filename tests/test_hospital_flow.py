"""Unit + end-to-end tests (stdlib unittest only, synthetic data only)."""
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hospital_flow.analytics import analyse
from hospital_flow.cli import run_pipeline
from hospital_flow.contracts import is_late, load_bronze, validate_event
from hospital_flow.generator import generate_events
from hospital_flow.report import render_html, render_markdown
from hospital_flow.transformations import build_gold, build_silver, percentile, run_dq_gates


def small_db(days=4, seed=11):
    conn = sqlite3.connect(":memory:")
    gen = generate_events(days=days, seed=seed)
    bronze = load_bronze(conn, gen.events, "test-run")
    silver = build_silver(conn, "test-run")
    gold = build_gold(conn, "test-run")
    dq = run_dq_gates(conn, "test-run", bronze["bronze_rows"])
    return conn, gen, bronze, silver, gold, dq


class TestGenerator(unittest.TestCase):
    def test_deterministic_for_seed(self):
        a = generate_events(days=3, seed=7)
        b = generate_events(days=3, seed=7)
        self.assertEqual([e["event_id"] for e in a.events],
                         [e["event_id"] for e in b.events])
        self.assertEqual(a.stats["total_events"], b.stats["total_events"])

    def test_scale_and_event_mix(self):
        gen = generate_events(days=30, seed=42)
        self.assertGreater(gen.stats["total_events"], 40000)  # tens of thousands
        for etype in ("arrival", "triage", "bed_assigned", "bed_state",
                      "staffing_shift", "transfer", "discharge"):
            self.assertGreater(gen.stats["by_type"][etype], 0, etype)
        self.assertTrue(all(e["patient_id"].startswith("SYN-")
                            for e in gen.events if e["patient_id"]))

    def test_late_and_out_of_order_events_exist(self):
        gen = generate_events(days=7, seed=3)
        self.assertTrue(any(is_late(e) for e in gen.events
                            if e["event_type"] != "mystery_event"))
        event_times = [e["event_time"] for e in gen.events]
        self.assertNotEqual(event_times, sorted(event_times))  # ingest order


class TestContracts(unittest.TestCase):
    def base(self, **over):
        event = {"event_id": "EVT-1", "event_type": "arrival", "patient_id": "SYN-P-1",
                 "unit": "ED", "event_time": "2026-01-05T10:00:00Z",
                 "ingest_time": "2026-01-05T10:05:00Z", "triage_category": 3,
                 "schema_version": 1, "payload": {}}
        event.update(over)
        return event

    def test_valid_event_accepted(self):
        self.assertTrue(validate_event(self.base()).accepted)

    def test_invalid_triage_and_missing_patient_quarantined(self):
        self.assertFalse(validate_event(self.base(triage_category=9)).accepted)
        self.assertFalse(validate_event(self.base(patient_id=None)).accepted)
        self.assertFalse(validate_event(
            self.base(event_type="bed_assigned",
                      payload={"wait_minutes": -1})).accepted)

    def test_schema_drift_field_accepted_and_logged(self):
        result = validate_event(self.base(schema_version=2,
                                          payload={"arrival_mode": "walk_in"}))
        self.assertTrue(result.accepted)
        self.assertEqual(result.drift_fields, ["arrival_mode"])


class TestPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn, cls.gen, cls.bronze, cls.silver, cls.gold, cls.dq = small_db()

    def test_silver_dedupes_and_quarantines(self):
        self.assertEqual(self.silver["duplicates_removed"],
                         self.gen.stats["duplicates_injected"])
        self.assertEqual(self.silver["quarantined_events"],
                         self.gen.stats["contract_violations_injected"])
        ids = [r[0] for r in self.conn.execute("SELECT event_id FROM silver_events")]
        self.assertEqual(len(ids), len(set(ids)))

    def test_gold_marts_populated_and_sane(self):
        for table, count in self.gold.items():
            self.assertGreater(count, 0, table)
        for (rate,) in self.conn.execute(
                "SELECT avg_occupancy_rate FROM gold_unit_occupancy"):
            self.assertTrue(0 <= rate <= 1)
        waits = dict(self.conn.execute(
            "SELECT triage_category, avg_wait_minutes FROM gold_wait_by_triage"))
        self.assertLess(waits[1], waits[5])  # queue priority ordering holds

    def test_dq_gates_report_statuses(self):
        self.assertEqual(len(self.dq), 4)
        self.assertTrue(all(d["status"] in ("pass", "warn", "fail") for d in self.dq))
        occ = next(d for d in self.dq if d["check_name"] == "occupancy_sanity_violations")
        self.assertEqual(occ["status"], "pass")

    def test_percentile_nearest_rank(self):
        self.assertEqual(percentile([1, 2, 3, 4, 5, 6, 7, 8, 9, 10], 90), 9)
        self.assertEqual(percentile([], 90), 0.0)


class TestAnalyticsAndReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn, *_rest, cls.dq = small_db()
        cls.analysis = analyse(cls.conn, "test-run", cls.dq)
        cls.lineage = {"run_id": "test-run", "seed": 11, "days": 4,
                       "stage_counts": {}, "watermark": {}, "drift": {}}

    def test_recommendations_trace_to_evidence(self):
        evidence_ids = {e["evidence_id"] for e in self.analysis["evidence"]}
        self.assertTrue(self.analysis["recommendations"])
        for rec in self.analysis["recommendations"]:
            self.assertTrue(rec["evidence_ids"], rec)
            self.assertTrue(set(rec["evidence_ids"]) <= evidence_ids, rec)
            self.assertIn(rec["confidence"], ("high", "medium", "low"))
            self.assertIn("not a clinical", rec["scope"])

    def test_forecast_is_bounded_and_explained(self):
        f = self.analysis["forecast"]
        self.assertTrue(0 <= f["risk_score"] <= 100)
        self.assertLessEqual(f["forecast_arrivals_range"][0], f["forecast_arrivals"])
        self.assertLessEqual(f["forecast_arrivals"], f["forecast_arrivals_range"][1])
        self.assertIn("0.30", f["method"])  # transparent weights documented

    def test_bottlenecks_ranked_with_formulas(self):
        scores = [b["score"] for b in self.analysis["bottlenecks"]]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertTrue(all(b["formula"] and b["evidence_id"]
                            for b in self.analysis["bottlenecks"]))

    def test_reports_contain_required_sections(self):
        md = render_markdown(self.analysis, self.lineage, self.dq)
        html = render_html(self.analysis, self.lineage, self.dq)
        for section in ("SYNTHETIC DATA ONLY", "Executive KPI summary",
                        "Wait times by triage", "Bed occupancy",
                        "Bottleneck evidence", "Wait-time risk forecast",
                        "Recommendations (operational only)",
                        "Data-quality gates", "Evidence index", "Lineage footer",
                        "EV-OCC-ED", "Confidence:"):
            self.assertIn(section, md)
            self.assertIn(section.replace("**", ""), html.replace("**", ""))


class TestEndToEnd(unittest.TestCase):
    def test_run_pipeline_writes_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = run_pipeline(days=3, seed=5, output_dir=tmp)
            for key in ("db", "markdown", "html"):
                self.assertTrue(Path(summary["outputs"][key]).exists(), key)
            saved = json.loads((Path(tmp) / "run_summary.json").read_text())
            self.assertEqual(saved["run_id"], "run-seed5-days3")
            self.assertGreater(saved["dataset"]["total_events"], 3000)


if __name__ == "__main__":
    unittest.main()
