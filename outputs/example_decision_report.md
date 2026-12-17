# Hospital Capacity & ED Flow — Shift / Executive Decision Report

> **SYNTHETIC DATA ONLY — independent personal portfolio project. No real patient data. Operational flow analytics only; not medical advice, diagnosis, or a clinical recommendation.**

- Run: `run-seed42-days30` · seed 42 · 30 synthetic days · DQ status: **WARN — usable, with flagged caveats** · overall confidence: **medium**

## Executive KPI summary

| KPI | Value | Evidence |
| --- | --- | --- |
| Synthetic arrivals | 9956 | gold_daily_kpis |
| Discharges | 6238 | gold_daily_kpis |
| Transfers (admissions/observation) | 3718 | gold_daily_kpis |
| Total boarding hours | 10342.6 | EV-BOARD-* |
| Days covered | 31 | gold_daily_kpis |

## Wait times by triage category (operational queue priority)

| Triage | Patients | Avg wait (min) | p90 wait (min) | Evidence |
| --- | --- | --- | --- | --- |
| 1 | 211 | 2.3 | 3.5 | EV-WAIT-T1 |
| 2 | 1313 | 16.7 | 25.8 | EV-WAIT-T2 |
| 3 | 4106 | 56.1 | 87.9 | EV-WAIT-T3 |
| 4 | 3149 | 101.1 | 159.0 | EV-WAIT-T4 |
| 5 | 1177 | 143.2 | 226.5 | EV-WAIT-T5 |

## Bed occupancy & boarding

| Unit | Avg occupancy | Peak | Avg available | Evidence |
| --- | --- | --- | --- | --- |
| ED | 80.2% | 100.0% | 8.1 | EV-OCC-ED |
| MEDSURG | 77.9% | 99.2% | 23.1 | EV-OCC-MEDSURG |
| ICU | 77.8% | 100.0% | 5.7 | EV-OCC-ICU |
| OBSERVATION | 77.4% | 100.0% | 4.9 | EV-OCC-OBSERVATION |
| TELEMETRY | 77.3% | 98.4% | 12.5 | EV-OCC-TELEMETRY |

| Boarding destination | Transfers | Avg boarding (min) | p90 boarding (min) | Boarding hours | Evidence |
| --- | --- | --- | --- | --- | --- |
| MEDSURG | 1378 | 169.4 | 296.6 | 3891.2 | EV-BOARD-MEDSURG |
| OBSERVATION | 955 | 167.5 | 284.7 | 2666.4 | EV-BOARD-OBSERVATION |
| TELEMETRY | 678 | 164.1 | 286.4 | 1853.9 | EV-BOARD-TELEMETRY |
| ICU | 707 | 163.9 | 281.8 | 1931.1 | EV-BOARD-ICU |

## Bottleneck evidence (ranked)

| Stage | Score /100 | Detail | Formula | Evidence |
| --- | --- | --- | --- | --- |
| Boarding to MEDSURG | 82.4 | p90 boarding 296.6 min; 3891.2 boarding-hours in window | p90 boarding / 360min ceiling x 100 | EV-BOARD-MEDSURG |
| ED waiting queue (triage 3) | 48.8 | p90 wait 87.9 min across 4106 patients | p90 wait / 180min target ceiling x 100 | EV-WAIT-T3 |
| Bed turnaround / cleaning (MEDSURG) | 43.8 | avg 3.5 beds in cleaning per snapshot | avg beds in cleaning / 8 x 100 | EV-OCC-MEDSURG |
| Staffing fill (ICU) | 38.9 | fill 90.3%; 35 shifts below 90% fill | (1 - fill rate) / 25pts x 100 | EV-STAFF-ICU |
| ED bed occupancy | 34.0 | avg 80.2%, peak 100.0%, avg 8.1 beds available | (avg occupancy - 70%) / 30pts x 100 | EV-OCC-ED |

Queue cross-check (Little's Law): arrival rate 13.38/hr x avg wait 74.3 min => ~16.6 people waiting on average.

## Wait-time risk forecast — next shift

- Forecast arrivals (next 8-hour shift): **109** (range 87-131)
- Risk score: **45.5/100 (elevated)** · components {'net_flow_pressure': 29.5, 'ed_occupancy': 34.0, 'boarding': 82.4, 'staffing_gap': 38.9}
- Method: mean hourly arrivals over the full window x 8, +/-20% band; risk = 0.30 net-flow pressure + 0.30 ED occupancy + 0.25 boarding p90 + 0.15 staffing gap (each 0-100)
- Evidence: EV-OCC-ED, EV-WAIT-T3 · confidence medium · DQ WARN — usable, with flagged caveats

## Recommendations (operational only)

### REC-01 — Activate flex-bed / flex-staffing coordination for peak hours

Coordinate opening flex ED spaces and flex staffing for the 10:00-20:00 peak window; re-check occupancy hourly against EV-OCC-ED.

- Trigger: ED avg occupancy 80.2% >= 80%
- Evidence: EV-OCC-ED, EV-WAIT-T3
- Confidence: medium · DQ status: WARN — usable, with flagged caveats
- Scope: operational coordination only — not a clinical recommendation

### REC-02 — Run twice-daily transfer-coordination huddles

Align ED, bed management, and receiving units on pending transfers; sequence bed cleaning to the longest-boarding destinations first.

- Trigger: p90 boarding 296.6 min >= 180 min
- Evidence: EV-BOARD-MEDSURG, EV-OCC-ED
- Confidence: medium · DQ status: WARN — usable, with flagged caveats
- Scope: operational coordination only — not a clinical recommendation

### REC-03 — Draw on the flex staffing pool for understaffed units

Prioritise flex-pool cover for ICU shifts forecast below 90% fill; publish the fill-rate evidence with the roster request.

- Trigger: ICU fill 90.3% < 92%
- Evidence: EV-STAFF-ICU
- Confidence: medium · DQ status: WARN — usable, with flagged caveats
- Scope: operational coordination only — not a clinical recommendation

### REC-04 — Pre-position capacity for the next shift

Brief the incoming shift on the forecast arrival range and net-flow pressure; stage transfer paperwork and bed-cleaning priority in advance.

- Trigger: wait-risk score 45.5 (elevated)
- Evidence: EV-OCC-ED, EV-WAIT-T3
- Confidence: medium · DQ status: WARN — usable, with flagged caveats
- Scope: operational coordination only — not a clinical recommendation

## Data-quality gates

| Check | Status | Observed | Fail threshold | Detail |
| --- | --- | --- | --- | --- |
| quarantine_rate | pass | 0.0001 | 0.01 | 5 contract-violating events quarantined of 54104 received |
| late_event_rate | warn | 0.04 | 0.1 | 2151 silver events arrived beyond the 120min watermark |
| incomplete_journey_rate | pass | 0.0 | 0.1 | 9956 of 9956 synthetic arrivals reached discharge/transfer in-window |
| occupancy_sanity_violations | pass | 0.0 | 0 | 0 bed-state snapshots with occupied outside [0, capacity] |

## Evidence index

| Evidence ID | Label | Value | Source table | Supporting records | Sample event IDs | Confidence |
| --- | --- | --- | --- | --- | --- | --- |
| EV-WAIT-T1 | Triage 1 wait (avg / p90 min) | 2.3 / 3.5 | gold_wait_by_triage | 211 | EVT-0000198, EVT-0000538, EVT-0000773 | medium |
| EV-WAIT-T2 | Triage 2 wait (avg / p90 min) | 16.7 / 25.8 | gold_wait_by_triage | 1313 | EVT-0000198, EVT-0000538, EVT-0000773 | medium |
| EV-WAIT-T3 | Triage 3 wait (avg / p90 min) | 56.1 / 87.9 | gold_wait_by_triage | 4106 | EVT-0000198, EVT-0000538, EVT-0000773 | medium |
| EV-WAIT-T4 | Triage 4 wait (avg / p90 min) | 101.1 / 159.0 | gold_wait_by_triage | 3149 | EVT-0000198, EVT-0000538, EVT-0000773 | medium |
| EV-WAIT-T5 | Triage 5 wait (avg / p90 min) | 143.2 / 226.5 | gold_wait_by_triage | 1177 | EVT-0000198, EVT-0000538, EVT-0000773 | medium |
| EV-OCC-ED | ED avg occupancy | 80.2% (peak 100.0%) | gold_unit_occupancy | 720 | EVT-0001761, EVT-0001762, EVT-0001763 | medium |
| EV-OCC-MEDSURG | MEDSURG avg occupancy | 77.9% (peak 99.2%) | gold_unit_occupancy | 720 | EVT-0001809, EVT-0001810, EVT-0001811 | medium |
| EV-OCC-ICU | ICU avg occupancy | 77.8% (peak 100.0%) | gold_unit_occupancy | 720 | EVT-0001857, EVT-0001858, EVT-0001859 | medium |
| EV-OCC-OBSERVATION | OBSERVATION avg occupancy | 77.4% (peak 100.0%) | gold_unit_occupancy | 720 | EVT-0001785, EVT-0001786, EVT-0001787 | medium |
| EV-OCC-TELEMETRY | TELEMETRY avg occupancy | 77.3% (peak 98.4%) | gold_unit_occupancy | 720 | EVT-0001833, EVT-0001834, EVT-0001835 | medium |
| EV-BOARD-MEDSURG | Boarding to MEDSURG (avg / p90 min) | 169.4 / 296.6 | gold_boarding_by_destination | 1378 | EVT-0001375, EVT-0000295, EVT-0000685 | medium |
| EV-BOARD-OBSERVATION | Boarding to OBSERVATION (avg / p90 min) | 167.5 / 284.7 | gold_boarding_by_destination | 955 | EVT-0000720, EVT-0001750, EVT-0001325 | medium |
| EV-BOARD-TELEMETRY | Boarding to TELEMETRY (avg / p90 min) | 164.1 / 286.4 | gold_boarding_by_destination | 678 | EVT-0000575, EVT-0001395, EVT-0000470 | medium |
| EV-BOARD-ICU | Boarding to ICU (avg / p90 min) | 163.9 / 281.8 | gold_boarding_by_destination | 707 | EVT-0001635, EVT-0001160, EVT-0001555 | medium |
| EV-STAFF-ICU | ICU staffing fill rate | 90.3% (35 understaffed shifts) | gold_staffing_by_unit | 90 | EVT-0001893, EVT-0001894, EVT-0001895 | medium |
| EV-STAFF-OBSERVATION | OBSERVATION staffing fill rate | 90.3% (35 understaffed shifts) | gold_staffing_by_unit | 90 | EVT-0001884, EVT-0001885, EVT-0001886 | medium |
| EV-STAFF-ED | ED staffing fill rate | 90.8% (53 understaffed shifts) | gold_staffing_by_unit | 90 | EVT-0001881, EVT-0001882, EVT-0001883 | medium |
| EV-STAFF-MEDSURG | MEDSURG staffing fill rate | 91.0% (30 understaffed shifts) | gold_staffing_by_unit | 90 | EVT-0001887, EVT-0001888, EVT-0001889 | medium |
| EV-STAFF-TELEMETRY | TELEMETRY staffing fill rate | 91.7% (20 understaffed shifts) | gold_staffing_by_unit | 90 | EVT-0001890, EVT-0001891, EVT-0001892 | medium |

---

### Lineage footer

- Run ID: `run-seed42-days30` · seed 42 · days 30
- Stage counts: {'generator': {'total_events': 54104, 'patients': 9956, 'days': 30, 'seed': 42, 'by_type': {'arrival': 10007, 'bed_assigned': 9997, 'bed_state': 3623, 'discharge': 6269, 'disposition_decision': 10010, 'mystery_event': 1, 'staffing_shift': 456, 'transfer': 3737, 'triage': 10004}, 'duplicates_injected': 269, 'contract_violations_injected': 5, 'schema_versions': {'1': 26994, '2': 27110}}, 'bronze': {'bronze_rows': 54104, 'violation_rows': 5, 'drift_fields': {'v2:arrival_mode': 5013, 'v2:bed_zone': 5012}}, 'silver': {'silver_rows': 53830, 'duplicates_removed': 269, 'quarantined_events': 5, 'late_events': 2151}, 'gold_rows': {'gold_hourly_flow': 731, 'gold_wait_by_triage': 5, 'gold_unit_occupancy': 5, 'gold_boarding_by_destination': 4, 'gold_staffing_by_unit': 5, 'gold_daily_kpis': 31}}
- Watermark: {'watermark_event_time': '2026-02-04T09:17:37Z', 'allowed_lateness_minutes': 120, 'late_events': 2151, 'total_events': 53830}
- Schema drift observed: {'v2:arrival_mode': 5013, 'v2:bed_zone': 5012}
- Pipeline: synthetic generator -> bronze (contracts/quarantine) -> silver (dedupe, watermark, late flags) -> gold KPI marts -> analytics -> this report.
- SYNTHETIC DATA ONLY — independent personal portfolio project. No real patient data. Operational flow analytics only; not medical advice, diagnosis, or a clinical recommendation.
