"""Minimal Flask web UI for FeeClaw: upload CSVs → audit report."""
from __future__ import annotations

from datetime import date
from pathlib import Path

from flask import Flask, request, send_file, render_template_string

from .fee_tables import load_fee_tables_dir
from .parsers import parse_orders_csv, parse_settlements_csv
from .engine import audit
from .report import write_reports

_UPLOAD_FORM = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>FeeClaw</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{font-family:-apple-system,'Segoe UI',Roboto,sans-serif;background:#f8fafc;margin:0}
.wrap{max-width:720px;margin:40px auto;padding:0 20px}
.card{background:#fff;border-radius:14px;box-shadow:0 1px 4px rgba(0,0,0,.08);padding:32px}
h1{margin:0 0 4px;font-size:24px}.sub{color:#64748b;margin-bottom:24px;font-size:13px}
label{display:block;font-weight:600;margin:16px 0 4px;font-size:13px}
input[type=file],input[type=date]{width:100%;padding:8px;border:1px solid #d1d5db;border-radius:8px;box-sizing:border-box}
button{margin-top:20px;width:100%;padding:12px;background:#0f172a;color:#fff;border:0;border-radius:10px;font-size:15px;font-weight:600;cursor:pointer}
button:hover{background:#1e293b}
.hint{font-size:11px;color:#94a3b8;margin-top:2px}
.badge{display:inline-block;background:#0f172a;color:#fff;font-size:10px;padding:2px 8px;border-radius:999px;vertical-align:middle}
.api{margin-top:20px;background:#f1f5f9;border-radius:8px;padding:12px;font-size:11px;color:#334155}
.api code{background:#e2e8f0;padding:1px 5px;border-radius:4px}
</style></head><body><div class="wrap"><div class="card">
<h1>🐾 FeeClaw <span class="badge">v0.1</span></h1><div class="sub">Shopee / Lazada settlement auditor — per-order expected-vs-actual vs versioned fee tables</div>
<form method="post" action="/audit" enctype="multipart/form-data">
<label>1 · Orders CSV</label>
<input type="file" name="orders" accept=".csv,text/csv" required>
<div class="hint">Columns: order_id, marketplace, order_date, category, market, gmv, ... (header-flexible — see README)</div>
<label>2 · Settlements CSV</label>
<input type="file" name="settlements" accept=".csv,text/csv" required>
<div class="hint">Columns: order_id, commission_charged, payment_fee_charged, shipping_fee_charged, voucher_charged, campaign_credit, settlement_date</div>
<label>3 · Fee tables (optional — uses bundled samples if omitted)</label>
<input type="file" name="fee_tables" accept=".csv,text/csv">
<div class="hint">Versioned marketplace fee schedule CSV</div>
<label>As-of date (for deadline math, optional)</label>
<input type="date" name="today">
<div class="hint">Defaults to today; set to demo date to reproduce sample urgency banner</div>
<button type="submit">Audit →</button>
</form>
<div class="api"><b>CLI equivalent</b><br>
<code>feeclaw audit --orders orders.csv --settlements settlements.csv --fee-tables fee_tables/ -o out/</code><br><br>
<b>API shape (future)</b> — Shopee OpenPlatform <code>/api/v2/finance/settlement</code> + Lazada <code>/finance/payout/detail/get</code> → normalized to same CSVs. No scraping; official endpoints only.</div>
</div></div></body></html>
"""


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024

    @app.get("/")
    def index():
        return render_template_string(_UPLOAD_FORM)

    @app.post("/audit")
    def do_audit():
        f_orders = request.files.get("orders")
        f_settlements = request.files.get("settlements")
        f_fee = request.files.get("fee_tables")
        today_str = (request.form.get("today") or "").strip()

        if not f_orders or not f_orders.filename:
            return "orders CSV is required", 400
        if not f_settlements or not f_settlements.filename:
            return "settlements CSV is required", 400

        try:
            orders = parse_orders_csv(f_orders.read())
        except ValueError as e:
            return f"orders parse error: {e}", 400
        try:
            settlements = parse_settlements_csv(f_settlements.read())
        except ValueError as e:
            return f"settlements parse error: {e}", 400

        if f_fee and f_fee.filename:
            from .fee_tables import parse_fee_tables_csv
            rules = parse_fee_tables_csv(f_fee.read())
        else:
            # try bundled samples
            bundled = Path(__file__).parent.parent.parent / "samples" / "fee_tables"
            bundled2 = Path("samples/fee_tables")
            if bundled.exists():
                rules = load_fee_tables_dir(bundled)
            elif bundled2.exists():
                rules = load_fee_tables_dir(bundled2)
            else:
                return "fee tables not found — upload one or ensure samples/fee_tables exists", 400

        today = None
        if today_str:
            try:
                from datetime import datetime
                today = datetime.strptime(today_str, "%Y-%m-%d").date()
            except ValueError:
                return "invalid date format for 'today' (use YYYY-MM-DD)", 400

        result = audit(orders, settlements, rules, today=today)
        outdir = Path(app.instance_path) / "reports"
        hpath, _ = write_reports(result, outdir)
        return send_file(hpath)

    return app


if __name__ == "__main__":
    create_app().run(debug=False)
