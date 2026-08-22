"""HTML + JSON report generation for FeeClaw."""
from __future__ import annotations

import html
import json
from collections import Counter
from datetime import datetime, date
from decimal import Decimal
from pathlib import Path

from .models import AuditResult, Finding

SEV_COLORS = {"critical": "#dc2626", "high": "#ea580c", "medium": "#a16207", "low": "#65a30d"}
URGENCY_COLORS = {"expired": "#dc2626", "urgent": "#ea580c", "soon": "#d97706", "ok": "#16a34a", "no_deadline": "#6b7280"}
LEAK_LABELS = {
    "commission_tier_miscalc": "Commission / Fee Tier",
    "shipping_subsidy_miscalc": "Shipping Subsidy",
    "campaign_credit_missing": "Campaign Credit",
    "reimbursement_window_expiry": "Reimbursement Window",
    "voucher_cost_share_error": "Voucher Cost-Share",
}


def _summary(result: AuditResult) -> dict:
    findings = result.findings
    by_class = Counter(f.leak_class for f in findings)
    by_urgency = Counter(f.urgency for f in findings)
    by_sev = Counter(f.severity for f in findings)
    total = result.total_recoverable
    return {
        "generated_at": str(result.generated_at),
        "orders_audited": len(result.orders),
        "settlements_audited": len(result.settlements),
        "finding_count": len(findings),
        "total_recoverable": str(total),
        "total_recoverable_cents": str(total),
        "by_leak_class": dict(by_class),
        "by_urgency": dict(by_urgency),
        "by_severity": dict(by_sev),
    }


def to_json(result: AuditResult) -> str:
    payload = {
        "summary": _summary(result),
        "findings": [
            {
                "order_id": f.order_id,
                "marketplace": f.marketplace,
                "leak_class": f.leak_class,
                "label": f.label,
                "expected": str(f.expected),
                "actual": str(f.actual),
                "variance": str(f.variance),
                "severity": f.severity,
                "deadline": str(f.deadline) if f.deadline else None,
                "days_until_deadline": f.days_until_deadline,
                "urgency": f.urgency,
                "fee_rule_cited": f.fee_rule_cited,
                "evidence": f.evidence,
                "order_date": str(f.order_date) if f.order_date else None,
                "settlement_date": str(f.settlement_date) if f.settlement_date else None,
            }
            for f in result.findings
        ],
        "orders": [
            {
                "order_id": o.order_id, "marketplace": o.marketplace,
                "order_date": str(o.order_date), "category": o.category,
                "market": o.market, "gmv": str(o.gmv),
            }
            for o in result.orders
        ],
    }
    return json.dumps(payload, indent=2)


def _claim_text(f: Finding) -> str:
    """Portal-ready claim draft snippet."""
    return (
        f"Order {html.escape(f.order_id)} ({html.escape(f.marketplace)}) — {html.escape(f.label)}.\n"
        f"Expected: S${f.expected:.2f} vs Charged: S${f.actual:.2f} → variance S${f.variance:.2f}.\n"
        f"Fee rule: {html.escape(f.fee_rule_cited)}.\n"
        f"Claim-by: {f.deadline} ({f.days_until_deadline} days, {f.urgency}).\n"
        f"Evidence: {html.escape(json.dumps(f.evidence))}"
    )


_CSS = """
body{font-family:-apple-system,'Segoe UI',Roboto,sans-serif;margin:0;background:#f8fafc;color:#0f172a}
.wrap{max-width:1100px;margin:0 auto;padding:28px 20px}
h1{font-size:26px;margin:0 0 2px}
.sub{color:#64748b;margin-bottom:18px;font-size:13px}
.banner{border-radius:12px;padding:14px 18px;margin-bottom:18px;font-weight:600;font-size:14px}
.banner-urgent{background:#fef2f2;border:1px solid #fecaca;color:#991b1b}
.banner-soon{background:#fffbeb;border:1px solid #fde68a;color:#92400e}
.banner-ok{background:#f0fdf4;border:1px solid #bbf7d0;color:#166534}
.banner-none{background:#f1f5f9;border:1px solid #e2e8f0;color:#475569}
.cards{display:flex;gap:12px;flex-wrap:wrap;margin-bottom:22px}
.card{background:#fff;border-radius:12px;padding:14px 18px;box-shadow:0 1px 3px rgba(0,0,0,.08);min-width:150px;flex:1}
.card .n{font-size:26px;font-weight:700}
.card .l{font-size:11px;color:#64748b;text-transform:uppercase;letter-spacing:.05em}
.card.bad .n{color:#dc2626}.card.warn .n{color:#d97706}.card.ok .n{color:#16a34a}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:12px;overflow:hidden;box-shadow:0 1px 3px rgba(0,0,0,.08)}
th{background:#f8fafc;text-align:left;font-size:11px;text-transform:uppercase;color:#64748b;padding:10px 12px;border-bottom:1px solid #e2e8f0}
td{padding:10px 12px;border-bottom:1px solid #f1f5f9;font-size:13px;vertical-align:top}
tr:last-child td{border-bottom:none}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:11px;font-weight:700}
.pill-critical{background:#fee2e2;color:#991b1b}
.pill-high{background:#ffedd5;color:#9a3412}
.pill-medium{background:#fef9c3;color:#854d0e}
.pill-low{background:#dcfce7;color:#166534}
.claim{margin-top:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;font-size:12px;white-space:pre-wrap;font-family:ui-monospace,monospace;color:#334155}
.claim-title{font-weight:700;font-size:11px;color:#475569;margin-bottom:4px}
.footer{margin-top:20px;color:#94a3b8;font-size:11px;text-align:center}
.mono{font-variant-numeric:tabular-nums}
"""

_HTML_SHELL = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>FeeClaw Audit Report</title>
<style>{css}</style></head><body><div class="wrap">
<h1>🐾 FeeClaw — Settlement Audit Report</h1>
<div class="sub">Shopee / Lazada per-order expected-vs-actual · generated {when} · {orders} orders · {settlements} settlements</div>
{banner}
{cards}
<table><thead><tr><th>Order</th><th>Marketplace</th><th>Leak Class</th><th>Finding</th>
<th style="text-align:right">Expected</th><th style="text-align:right">Actual</th><th style="text-align:right">Variance</th>
<th>Deadline</th><th>Severity</th></tr></thead>
<tbody>{rows}</tbody></table>
<div class="footer">FeeClaw v0.1 · Audit-grade evidence — verify flagged variances against source settlement files before filing. No money is moved by this tool; platform credits seller directly, FeeClaw invoices separately. Fee tables: versioned CSVs in fee_tables/.</div>
</div></body></html>"""


def _banner_html(result: AuditResult) -> str:
    f = result.findings
    if not f:
        return '<div class="banner banner-ok">✅ No variances found — ledger matches fee schedules within tolerance.</div>'
    total = result.total_recoverable
    urgent = sum(1 for x in f if x.urgency in ("expired", "urgent"))
    soon = sum(1 for x in f if x.urgency == "soon")
    if urgent > 0:
        # find earliest deadline
        earliest = min((x.deadline for x in f if x.deadline and x.urgency in ("expired", "urgent")), default=None)
        date_str = f" — earliest deadline {earliest}" if earliest else ""
        label = "EXPIRED" if any(x.urgency == "expired" for x in f) else "expiring this week"
        return f'<div class="banner banner-urgent">⏰ S${total:.2f} recoverable — {urgent} claim(s) {label}{date_str}! File before deadline.</div>'
    elif soon > 0:
        return f'<div class="banner banner-soon">⚠️ S${total:.2f} recoverable — {soon} claim(s) expiring within 30 days. File soon.</div>'
    else:
        return f'<div class="banner banner-ok">💰 S${total:.2f} recoverable found across {len(f)} finding(s).</div>'


def _cards_html(result: AuditResult) -> str:
    s = _summary(result)
    total = Decimal(s["total_recoverable"])
    n = s["finding_count"]
    crit = s["by_severity"].get("critical", 0)
    high = s["by_severity"].get("high", 0)
    return f"""
<div class="cards">
<div class="card bad"><div class="n">S${total:.2f}</div><div class="l">recoverable</div></div>
<div class="card warn"><div class="n">{n}</div><div class="l">findings</div></div>
<div class="card"><div class="n">{crit + high}</div><div class="l">critical + high</div></div>
<div class="card"><div class="n">{s['orders_audited']}</div><div class="l">orders audited</div></div>
</div>"""


def _row_html(f: Finding) -> str:
    urg_color = URGENCY_COLORS.get(f.urgency, "#6b7280")
    deadline_str = f"{f.deadline}" if f.deadline else "—"
    if f.days_until_deadline is not None:
        if f.urgency == "expired":
            dl_detail = f'<div style="color:{urg_color};font-weight:700;font-size:11px">expired {-f.days_until_deadline}d ago</div>'
        elif f.urgency == "urgent":
            dl_detail = f'<div style="color:{urg_color};font-weight:700;font-size:11px">{f.days_until_deadline}d left</div>'
        else:
            dl_detail = f'<div style="color:{urg_color};font-size:11px">{f.days_until_deadline}d left</div>'
    else:
        dl_detail = ""
    leak_label = LEAK_LABELS.get(f.leak_class, f.leak_class)
    claim_id = f"claim-{html.escape(f.order_id)}-{html.escape(f.leak_class)}"
    return (
        f"<tr>"
        f"<td class='mono'>{html.escape(f.order_id)}</td>"
        f"<td>{html.escape(f.marketplace)}</td>"
        f"<td><span style='font-size:12px'>{html.escape(leak_label)}</span><div style='font-size:10px;color:#94a3b8'>{html.escape(f.leak_class)}</div></td>"
        f"<td>{html.escape(f.label)}<div class='claim'><div class='claim-title'>📋 Claim pack — {html.escape(f.order_id)}</div>{html.escape(_claim_text(f))}</div>"
        f"<div style='font-size:11px;color:#64748b;margin-top:6px'>Rule: {html.escape(f.fee_rule_cited)}</div></td>"
        f"<td class='mono' style='text-align:right'>S${f.expected:.2f}</td>"
        f"<td class='mono' style='text-align:right'>S${f.actual:.2f}</td>"
        f"<td class='mono' style='text-align:right;font-weight:700;color:#dc2626'>S${f.variance:.2f}</td>"
        f"<td><div class='mono' style='font-size:12px'>{deadline_str}</div>{dl_detail}</td>"
        f"<td><span class='pill pill-{f.severity}'>{f.severity}</span><div style='font-size:10px;margin-top:4px;color:{urg_color};font-weight:600'>{f.urgency}</div></td>"
        f"</tr>"
    )


def write_reports(result: AuditResult, outdir: Path) -> tuple[Path, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    jpath = outdir / "report.json"
    hpath = outdir / "report.html"
    jpath.write_text(to_json(result))
    when = str(result.generated_at)
    banner = _banner_html(result)
    cards = _cards_html(result)
    if result.findings:
        rows = "".join(_row_html(f) for f in result.findings)
    else:
        rows = "<tr><td colspan=9 style='text-align:center;color:#64748b;padding:24px'>No findings — all orders within tolerance. ✅</td></tr>"
    hpath.write_text(_HTML_SHELL.format(
        css=_CSS, when=when, banner=banner, cards=cards, rows=rows,
        orders=len(result.orders), settlements=len(result.settlements),
    ))
    return hpath, jpath
