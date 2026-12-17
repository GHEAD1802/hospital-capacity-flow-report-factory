# Hospital Capacity & ED Flow — Decision Report Factory

> **SYNTHETIC DATA ONLY — independent personal portfolio project.**
> No real patient data. Operational flow analytics only: this project does
> **not** provide medical advice, diagnosis, triage guidance, or any clinical
> recommendation. Triage category appears only as an operational
> queue-priority label, the way a flow dashboard buckets a waiting room.
> All numbers below come from a seeded synthetic generator, not a hospital.

## The industry problem

Emergency departments are queueing systems under pressure: arrivals surge by
hour, downstream beds free up unevenly, admitted patients *board* in the ED
waiting for an inpatient bed, staffing fill varies by shift, and the data
describing all of this arrives late, duplicated, and with drifting schemas.
Operations teams get dashboards full of numbers they cannot trace — when a
manager asks "why do you say boarding is our bottleneck, and how much do you
trust that?", a chart alone cannot answer.

## The distinctive angle: an evidence-linked Decision Report Factory

Instead of another dashboard, this project is a small **report factory**:
every KPI and every operational recommendation in the generated shift /
executive report traces to

- an **evidence ID** (e.g. `EV-BOARD-MEDSURG`, `EV-OCC-ED`) resolving to a
  gold-mart row,
- **supporting record counts and sample event IDs** in silver,
- a **data-quality status** from explicit DQ gates,
- a **confidence** level derived from that DQ status, and
- a **lineage footer** (run ID, seed, stage counts, watermark, schema drift).

Recommendations are operational coordination only — flex staffing, transfer
huddles, bed-cleaning sequencing, next-shift pre-positioning — each with its
trigger threshold stated, so a reviewer can recompute why it fired. This is a
design angle, not a claim of uniqueness or of production impact: it is a
local, synthetic, stdlib-only demonstration.

## Architecture

```mermaid
flowchart LR
    GEN["Deterministic synthetic generator<br/>arrivals, triage, beds, staffing,<br/>transfers/discharges<br/>+ late / duplicate / drift / invalid events"]
    BRONZE["Bronze (SQLite)<br/>append-only raw events<br/>contract violations quarantined<br/>schema-drift log"]
    SILVER["Silver<br/>deduped, typed, event-time<br/>2h watermark, late flags"]
    GOLD["Gold KPI marts<br/>hourly flow, wait by triage,<br/>occupancy, boarding, staffing, daily KPIs"]
    DQ["DQ gates<br/>quarantine / late /<br/>incomplete journey / occupancy sanity"]
    AN["Analytics<br/>bottleneck scores, Little's-law<br/>queue check, wait-risk forecast,<br/>evidence-linked recommendations"]
    RPT["Decision Report Factory<br/>HTML + Markdown<br/>evidence IDs, confidence,<br/>DQ status, lineage footer"]
    GEN --> BRONZE --> SILVER --> GOLD --> AN --> RPT
    SILVER --> DQ --> AN
    GOLD --> DQ
```

Optional sketches for how this maps to production tooling live in
`examples/` (Airflow / Kafka / PySpark) and `sql/models/` (dbt-style SQL).
They are **labelled not executed** — the runnable core is Python standard
library + SQLite only, with no third-party dependencies.

## Data model

One event stream, medallion layers in a single SQLite database:

| Layer | Tables | Contents |
|---|---|---|
| Bronze | `bronze_events`, `contract_violations`, `schema_drift_log` | Every received event verbatim (raw JSON + fingerprint), quarantined contract violations, additive-drift field counts |
| Silver | `silver_events`, `watermarks`, `lineage_runs`, `dq_results` | Contract-valid, de-duplicated, typed events; ingest lag + late flag vs the 2-hour watermark; run lineage; DQ gate results |
| Gold | `gold_hourly_flow`, `gold_wait_by_triage`, `gold_unit_occupancy`, `gold_boarding_by_destination`, `gold_staffing_by_unit`, `gold_daily_kpis` | KPI marts the analytics and report layers read |

Event types: `arrival`, `triage`, `bed_assigned`, `disposition_decision`,
`transfer`, `discharge`, `bed_state` (hourly occupancy snapshots per unit),
`staffing_shift` (planned vs actual per unit/shift). Units: ED, OBSERVATION,
MEDSURG, TELEMETRY, ICU. Schema v2 (second half of the window) adds optional
`arrival_mode` / `bed_zone` fields to exercise additive schema drift.

**Event-time processing:** events are emitted in *ingest* order, so event
times arrive out of order; ~4% arrive beyond the 2-hour allowed-lateness
watermark and are flagged `is_late` in silver rather than dropped — an
operational report prefers a flagged correction over a silent hole.

**Data contracts:** unknown event type/unit, missing patient ID on patient
events, triage category outside 1–5, or negative wait/boarding times are
hard violations → quarantined with the raw record preserved. Additive v2
fields are accepted and logged in `schema_drift_log`.

## Algorithms (all transparent, recomputable by hand)

- **Percentiles:** nearest-rank p90 for wait and boarding times.
- **Bottleneck scores (0–100):** each stage normalised against a stated
  ceiling, e.g. boarding = p90 boarding / 360 min × 100; ED occupancy =
  (avg occupancy − 70%) / 30 pts × 100; staffing = (1 − fill rate) / 25 pts × 100.
- **Queue cross-check:** Little's Law, `L = λ × W` (arrival rate/hr × average
  wait in hours), sanity-checking observed waits against arrival pressure.
- **Wait-time risk forecast (next 8-hour shift):** forecast arrivals = mean
  hourly arrivals × 8 with a ±20% band; risk score = 0.30·net-flow pressure
  + 0.30·ED occupancy + 0.25·boarding p90 + 0.15·staffing gap, each component
  0–100 with its formula printed in the report. This is a deliberately simple,
  explainable model — not a validated predictor.
- **Recommendations:** threshold-triggered operational actions (flex-bed /
  flex-staffing coordination, transfer-coordination huddles, flex-pool cover,
  next-shift pre-positioning), each citing evidence IDs, trigger, confidence,
  and DQ status. No causal or outcome claims are made.
- **Confidence:** derived from DQ gates — PASS → high, WARN → medium,
  FAIL → low — so dirty data visibly downgrades every recommendation.

## What the report contains

Executive KPI summary · wait times by triage category · bed occupancy and
boarding by destination · ranked bottleneck evidence with formulas · Little's
Law queue check · next-shift wait-risk forecast with method · operational
recommendations with evidence IDs / confidence / DQ status · DQ gate results ·
full evidence index (source table, supporting records, sample event IDs) ·
lineage footer. Committed examples: `outputs/example_decision_report.md`,
`outputs/example_decision_report.html`, `outputs/example_run_summary.json`.

Example run (seed 42, 30 synthetic days): 54,104 events generated for 9,956
synthetic patients; 269 duplicates removed and 5 contract violations
quarantined in silver (53,830 silver rows); 2,151 late events flagged;
DQ status WARN (late-event rate), so report confidence is *medium* — by design.

## How to run

```bash
# Full run: 30 synthetic days, ~54k events, writes DB + HTML/Markdown reports
PYTHONPATH=src python -m hospital_flow --days 30 --seed 42 --output-dir outputs/run

# Smaller/faster window
PYTHONPATH=src python -m hospital_flow --days 7 --seed 7 --output-dir outputs/run

# Tests (15 unit + end-to-end, stdlib unittest)
PYTHONPATH=src python -m unittest discover -s tests -v

# Docker
docker build -t hospital-flow . && docker run --rm hospital-flow
```

No installs are needed: Python 3.10+ standard library + SQLite only
(`requirements.txt` is intentionally empty of dependencies). A small sample
extract is in `data/sample/`; the full dataset is generated deterministically
at runtime and never committed. CI (`.github/workflows/ci.yml`) runs the
tests plus a smoke pipeline run.

Project layout: `src/hospital_flow/` — `generator.py` (synthetic events),
`contracts.py` (ingestion/contracts/bronze), `transformations.py`
(silver/gold/DQ/lineage), `analytics.py` (scoring/forecast/recommendations),
`report.py` (HTML/Markdown factory), `cli.py` (pipeline runner).

## Limitations, safety & ethics

- **Synthetic only.** Distributions (arrival curves, waits, boarding) are
  invented for demonstration; they are not calibrated to any real facility and
  must not be used for real capacity, staffing, or clinical decisions.
- **No clinical content.** Nothing here advises on diagnosis, treatment, or
  individual patient prioritisation. Recommendations are operational
  coordination suggestions inside a simulation.
- **Simple models.** The forecast and bottleneck scores are transparent
  heuristics chosen for explainability, not validated predictors; no causal,
  accuracy, scale, or business-impact claims are made.
- **Local scale.** SQLite + stdlib by design. The Airflow/Kafka/PySpark/dbt
  files are unexecuted sketches of a scale-out path, not evidence of
  production deployment.
- **Privacy by construction:** synthetic IDs (`SYN-P-…`) only; there is no
  real patient data anywhere in the repo, and the design (quarantine +
  lineage + evidence IDs) is what would matter if real, governed data were
  ever involved — under proper approvals this project does not have or claim.

## Resume bullets (truthful, portfolio-scoped)

- Built a synthetic hospital ED capacity/flow analytics pipeline (Python
  stdlib + SQLite) generating ~54k deterministic events across arrivals,
  bed state, staffing, transfers, and discharges, with injected late,
  duplicate, schema-drift, and contract-violating records.
- Implemented medallion bronze/silver/gold layers with data contracts and
  quarantine, event-time watermarking with late-event flags, DQ gates, and
  lineage/run metadata tables.
- Designed an evidence-linked "Decision Report Factory" generating HTML +
  Markdown shift/executive reports where every KPI and operational
  recommendation traces to evidence IDs, supporting records, DQ status, and
  confidence; bottleneck scoring, a Little's-Law queue check, and a
  transparent weighted wait-risk forecast included.
- Covered the pipeline with 15 unit/end-to-end tests, Docker, and GitHub
  Actions CI; optional dbt-style SQL and Airflow/Kafka/PySpark sketches
  clearly labelled as not executed.

## LinkedIn post draft (not posted)

> I built a small "Decision Report Factory" for hospital ED flow — entirely
> on synthetic data, no real patient data, operational analytics only.
>
> The idea I wanted to explore: dashboards show numbers, but managers ask
> "why do you believe that, and how much do you trust it?" So every KPI and
> recommendation in the generated shift report traces to an evidence ID,
> supporting records, a data-quality status, and a confidence level — with a
> lineage footer (run, seed, watermark, schema drift).
>
> Under the hood: a deterministic generator (~54k events: arrivals, bed
> state, staffing, transfers) with late/duplicate/drift/invalid records
> injected on purpose; bronze → silver → gold in SQLite; data contracts with
> quarantine; a 2-hour event-time watermark; DQ gates that visibly downgrade
> recommendation confidence; bottleneck scoring and a transparent,
> hand-recomputable wait-risk forecast.
>
> Python stdlib + SQLite only, 15 tests, Docker + CI. It's a portfolio
> project, not a production system — but the evidence-trail pattern is one I
> want to carry into real data work.
>
> #DataEngineering #AnalyticsEngineering #Python #DataQuality
