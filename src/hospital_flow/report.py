"""Decision Report Factory: shift/executive report generation.

Renders the same evidence-linked content as Markdown and standalone HTML.
Every KPI section cites evidence IDs; every recommendation carries its
evidence IDs, confidence, and data-quality status; the footer carries
lineage (run id, seed, stage counts, watermark). Synthetic-data disclaimer
is prominent at the top of both formats.
"""
from __future__ import annotations

import html

from . import SYNTHETIC_DISCLAIMER


def _md_table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines)


def render_markdown(analysis: dict, lineage: dict, dq_results: list[dict]) -> str:
    t, f = analysis["totals"], analysis["forecast"]
    parts = [
        "# Hospital Capacity & ED Flow — Shift / Executive Decision Report",
        "",
        f"> **{SYNTHETIC_DISCLAIMER}**",
        "",
        f"- Run: `{lineage['run_id']}` · seed {lineage['seed']} · "
        f"{lineage['days']} synthetic days · DQ status: **{analysis['dq_status']}** · "
        f"overall confidence: **{analysis['confidence']}**",
        "",
        "## Executive KPI summary",
        "",
        _md_table(["KPI", "Value", "Evidence"],
                  [["Synthetic arrivals", t["arrivals"], "gold_daily_kpis"],
                   ["Discharges", t["discharges"], "gold_daily_kpis"],
                   ["Transfers (admissions/observation)", t["transfers"], "gold_daily_kpis"],
                   ["Total boarding hours", t["total_boarding_hours"], "EV-BOARD-*"],
                   ["Days covered", t["days_covered"], "gold_daily_kpis"]]),
        "",
        "## Wait times by triage category (operational queue priority)",
        "",
        _md_table(["Triage", "Patients", "Avg wait (min)", "p90 wait (min)", "Evidence"],
                  [[w["triage_category"], w["patients"], w["avg_wait_minutes"],
                    w["p90_wait_minutes"], f"EV-WAIT-T{w['triage_category']}"]
                   for w in analysis["waits"]]),
        "",
        "## Bed occupancy & boarding",
        "",
        _md_table(["Unit", "Avg occupancy", "Peak", "Avg available", "Evidence"],
                  [[o["unit"], f"{o['avg_occupancy_rate']:.1%}", f"{o['peak_occupancy_rate']:.1%}",
                    o["avg_available_beds"], f"EV-OCC-{o['unit']}"]
                   for o in analysis["occupancy"]]),
        "",
        _md_table(["Boarding destination", "Transfers", "Avg boarding (min)",
                   "p90 boarding (min)", "Boarding hours", "Evidence"],
                  [[b["destination_unit"], b["transfers"], b["avg_boarding_minutes"],
                    b["p90_boarding_minutes"], b["total_boarding_hours"],
                    f"EV-BOARD-{b['destination_unit']}"] for b in analysis["boarding"]]),
        "",
        "## Bottleneck evidence (ranked)",
        "",
        _md_table(["Stage", "Score /100", "Detail", "Formula", "Evidence"],
                  [[b["stage"], b["score"], b["detail"], b["formula"], b["evidence_id"]]
                   for b in analysis["bottlenecks"]]),
        "",
        f"Queue cross-check (Little's Law): arrival rate "
        f"{analysis['queue_check']['arrival_rate_per_hour']}/hr x avg wait "
        f"{analysis['queue_check']['overall_avg_wait_minutes']} min => "
        f"~{analysis['queue_check']['littles_law_queue_estimate']} people waiting on average.",
        "",
        "## Wait-time risk forecast — next shift",
        "",
        f"- Forecast arrivals ({f['horizon']}): **{f['forecast_arrivals']}** "
        f"(range {f['forecast_arrivals_range'][0]}-{f['forecast_arrivals_range'][1]})",
        f"- Risk score: **{f['risk_score']}/100 ({f['risk_band']})** · "
        f"components {f['components']}",
        f"- Method: {f['method']}",
        f"- Evidence: {', '.join(f['evidence_ids'])} · confidence {f['confidence']} · "
        f"DQ {f['dq_status']}",
        "",
        "## Recommendations (operational only)",
        "",
    ]
    for r in analysis["recommendations"]:
        parts += [
            f"### {r['recommendation_id']} — {r['title']}",
            "",
            r["action"],
            "",
            f"- Trigger: {r['trigger']}",
            f"- Evidence: {', '.join(r['evidence_ids']) or 'n/a'}",
            f"- Confidence: {r['confidence']} · DQ status: {r['dq_status']}",
            f"- Scope: {r['scope']}",
            "",
        ]
    parts += [
        "## Data-quality gates",
        "",
        _md_table(["Check", "Status", "Observed", "Fail threshold", "Detail"],
                  [[d["check_name"], d["status"], d["observed"], d["threshold"], d["detail"]]
                   for d in dq_results]),
        "",
        "## Evidence index",
        "",
        _md_table(["Evidence ID", "Label", "Value", "Source table", "Supporting records",
                   "Sample event IDs", "Confidence"],
                  [[e["evidence_id"], e["label"], e["value"], e["source_table"],
                    e["supporting_records"], ", ".join(e["sample_event_ids"]), e["confidence"]]
                   for e in analysis["evidence"]]),
        "",
        "---",
        "",
        "### Lineage footer",
        "",
        f"- Run ID: `{lineage['run_id']}` · seed {lineage['seed']} · days {lineage['days']}",
        f"- Stage counts: {lineage['stage_counts']}",
        f"- Watermark: {lineage.get('watermark')}",
        f"- Schema drift observed: {lineage.get('drift')}",
        "- Pipeline: synthetic generator -> bronze (contracts/quarantine) -> "
        "silver (dedupe, watermark, late flags) -> gold KPI marts -> analytics -> this report.",
        f"- {SYNTHETIC_DISCLAIMER}",
        "",
    ]
    return "\n".join(parts)


def render_html(analysis: dict, lineage: dict, dq_results: list[dict]) -> str:
    """Standalone HTML rendering of the same report (no external assets)."""
    md = render_markdown(analysis, lineage, dq_results)
    # Minimal, safe Markdown-to-HTML for the structures this module emits:
    # headings, tables, bullets, blockquote, paragraphs. All text escaped.
    out, in_table, in_list = [], False, False

    def close_blocks():
        nonlocal in_table, in_list
        if in_table:
            out.append("</table>"); in_table = False
        if in_list:
            out.append("</ul>"); in_list = False

    for line in md.splitlines():
        esc = html.escape(line)
        if line.startswith("| ") and "---" not in line:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if not in_table:
                out.append("<table>"); in_table = True
                out.append("<tr>" + "".join(f"<th>{html.escape(c)}</th>" for c in cells) + "</tr>")
            else:
                out.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in cells) + "</tr>")
            continue
        if line.startswith("|"):
            continue
        if in_table:
            out.append("</table>"); in_table = False
        if line.startswith("- "):
            if not in_list:
                out.append("<ul>"); in_list = True
            out.append(f"<li>{esc[2:]}</li>")
            continue
        if in_list:
            out.append("</ul>"); in_list = False
        if line.startswith("### "):
            out.append(f"<h3>{esc[4:]}</h3>")
        elif line.startswith("## "):
            out.append(f"<h2>{esc[3:]}</h2>")
        elif line.startswith("# "):
            out.append(f"<h1>{esc[2:]}</h1>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{esc[2:]}</blockquote>")
        elif line.strip() == "---":
            out.append("<hr>")
        elif line.strip():
            out.append(f"<p>{esc}</p>")
    close_blocks()
    body = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Hospital Capacity &amp; ED Flow — Decision Report (Synthetic)</title>
<style>
body{{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;line-height:1.5}}
table{{border-collapse:collapse;margin:1rem 0;width:100%}}
th,td{{border:1px solid #ccc;padding:.4rem .6rem;text-align:left;font-size:.92rem}}
blockquote{{border-left:4px solid #c0392b;background:#fdf2f2;padding:.8rem 1rem}}
h1{{font-size:1.6rem}} h2{{margin-top:2rem}}
</style></head><body>
{body}
</body></html>
"""
