"""FeeClaw tests — 14 tests covering fee calc, variance, deadlines, parsers, engine, report, CLI e2e."""
import json
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from feeclaw.models import Order, SettlementLine, D
from feeclaw.fee_tables import parse_fee_tables_csv, load_fee_tables_dir, resolve_fee_rule
from feeclaw.parsers import parse_orders_csv, parse_settlements_csv
from feeclaw.engine import compute_expected_fees, audit
from feeclaw.report import write_reports, to_json

SAMPLES = Path(__file__).parent.parent / "samples"
FEE_TABLES = SAMPLES / "fee_tables"

ORDERS_CSV = (SAMPLES / "orders_sample.csv").read_bytes() if (SAMPLES / "orders_sample.csv").exists() else b""
SETTLEMENTS_CSV = (SAMPLES / "settlements_sample.csv").read_bytes() if (SAMPLES / "settlements_sample.csv").exists() else b""


# --- Fee table tests ---

class TestFeeTables:
    def test_parse_baseline(self):
        rules = parse_fee_tables_csv((FEE_TABLES / "shopee_lazada_sg_my_2026.csv").read_bytes())
        assert len(rules) == 10
        # electronics SG baseline
        e = [r for r in rules if r.category == "electronics" and r.market == "SG" and r.marketplace == "shopee" and not r.promo_id]
        assert e[0].commission_pct == Decimal("5.0")

    def test_resolve_promo_override(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        r = resolve_fee_rule(rules, "shopee", "electronics", "SG", date(2026, 3, 3), "3.3_MEGA")
        assert r is not None
        assert r.campaign_commission_override_pct == Decimal("3.0")

    def test_resolve_baseline_no_promo(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        r = resolve_fee_rule(rules, "shopee", "electronics", "SG", date(2026, 2, 15), "")
        assert r is not None
        assert r.commission_pct == Decimal("5.0")
        assert r.campaign_commission_override_pct is None

    def test_resolve_general_fallback(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        r = resolve_fee_rule(rules, "lazada", "general", "SG", date(2026, 3, 6), "")
        assert r is not None
        assert r.commission_pct == Decimal("7.0")

    def test_versioning_effective_date(self):
        csv = """marketplace,category,market,effective_from,effective_to,commission_pct,payment_fee_pct,shipping_subsidy_cap,voucher_seller_share_pct,source,version
shopee,general,SG,2026-01-01,2026-02-28,6.0,2.0,3.50,50,Old,2026-01-01
shopee,general,SG,2026-03-01,,5.0,2.0,3.50,50,New,2026-03-01
"""
        rules = parse_fee_tables_csv(csv)
        # early date picks old
        r1 = resolve_fee_rule(rules, "shopee", "general", "SG", date(2026, 1, 15), "")
        assert r1.version == "2026-01-01"
        r2 = resolve_fee_rule(rules, "shopee", "general", "SG", date(2026, 3, 10), "")
        assert r2.version == "2026-03-01"


# --- Expected fee calc tests ---

class TestExpectedFees:
    def test_electronics_baseline(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        o = Order(order_id="X1", marketplace="shopee", order_date=date(2026, 2, 15),
                  category="electronics", market="SG", gmv=Decimal("450"), campaign_id="")
        exp = compute_expected_fees(o, rules)
        assert exp.expected_commission == Decimal("22.50")  # 450 * 5%
        assert exp.expected_payment_fee == Decimal("9.00")  # 450 * 2%

    def test_promo_override_applied(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        o = Order(order_id="X2", marketplace="shopee", order_date=date(2026, 3, 3),
                  category="electronics", market="SG", gmv=Decimal("299"), campaign_id="3.3_MEGA",
                  campaign_discount=Decimal("25.00"))
        exp = compute_expected_fees(o, rules)
        assert exp.expected_commission == Decimal("8.97")  # 299 * 3.0% override
        assert exp.expected_campaign_credit == Decimal("25.00")

    def test_voucher_share(self):
        rules = load_fee_tables_dir(FEE_TABLES)
        o = Order(order_id="X3", marketplace="shopee", order_date=date(2026, 3, 4),
                  category="fashion", market="SG", gmv=Decimal("89"), voucher_total=Decimal("10"))
        exp = compute_expected_fees(o, rules)
        assert exp.expected_voucher_share == Decimal("5.00")  # 10 * 50%


# --- Parser tests ---

class TestParsers:
    def test_orders_parse(self):
        orders = parse_orders_csv(ORDERS_CSV)
        assert len(orders) == 11
        assert orders[0].order_id == "SP-10001"
        assert orders[0].gmv == Decimal("299.00")

    def test_settlements_parse(self):
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        assert len(settlements) == 10
        assert settlements[0].commission_charged == Decimal("14.95")

    def test_orders_flexible_headers(self):
        alt = b"order_number,platform,created_at,item_category,amount\nORD-99,shopee,2026-03-01,electronics,100.00\n"
        orders = parse_orders_csv(alt)
        assert len(orders) == 1
        assert orders[0].order_id == "ORD-99"


# --- Engine / variance / deadline tests ---

class TestEngine:
    def test_leak_classes_present(self):
        orders = parse_orders_csv(ORDERS_CSV)
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        rules = load_fee_tables_dir(FEE_TABLES)
        res = audit(orders, settlements, rules, today=date(2026, 4, 5))
        classes = set(f.leak_class for f in res.findings)
        assert "campaign_credit_missing" in classes
        assert "commission_tier_miscalc" in classes
        assert "shipping_subsidy_miscalc" in classes
        assert "voucher_cost_share_error" in classes
        assert "reimbursement_window_expiry" in classes

    def test_deadline_urgency(self):
        orders = parse_orders_csv(ORDERS_CSV)
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        rules = load_fee_tables_dir(FEE_TABLES)
        res = audit(orders, settlements, rules, today=date(2026, 4, 5))
        # SP-10001 campaign credit deadline = 2026-04-05 (30d from 2026-03-06) → urgent on 2026-04-05
        f = next(x for x in res.findings if x.order_id == "SP-10001" and x.leak_class == "campaign_credit_missing")
        assert f.urgency == "urgent"
        assert f.variance == Decimal("25.00")

    def test_tolerance_no_false_positive(self):
        # order with exact expected fees → no finding
        rules = load_fee_tables_dir(FEE_TABLES)
        o = Order(order_id="CLEAN-1", marketplace="shopee", order_date=date(2026, 2, 15),
                  category="electronics", market="SG", gmv=Decimal("100"))
        # expected: 100*5%=5.0 commission, 100*2%=2.0 payment, cap 3.50
        s = SettlementLine(order_id="CLEAN-1", marketplace="shopee",
                           settlement_date=date(2026, 2, 18),
                           commission_charged=Decimal("5.00"),
                           payment_fee_charged=Decimal("2.00"),
                           shipping_fee_charged=Decimal("3.50"))
        res = audit([o], [s], rules, today=date(2026, 2, 20))
        # should have no variance findings for this order
        assert not any(f.order_id == "CLEAN-1" for f in res.findings)

    def test_total_recoverable_nonzero(self):
        orders = parse_orders_csv(ORDERS_CSV)
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        rules = load_fee_tables_dir(FEE_TABLES)
        res = audit(orders, settlements, rules, today=date(2026, 4, 5))
        assert res.total_recoverable > Decimal("50")


# --- Report tests ---

class TestReport:
    def test_json_structure(self):
        orders = parse_orders_csv(ORDERS_CSV)
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        rules = load_fee_tables_dir(FEE_TABLES)
        res = audit(orders, settlements, rules, today=date(2026, 4, 5))
        payload = json.loads(to_json(res))
        assert "summary" in payload
        assert "findings" in payload
        assert payload["summary"]["finding_count"] == len(res.findings)
        assert Decimal(payload["summary"]["total_recoverable"]) > 0

    def test_html_written(self, tmp_path):
        orders = parse_orders_csv(ORDERS_CSV)
        settlements = parse_settlements_csv(SETTLEMENTS_CSV)
        rules = load_fee_tables_dir(FEE_TABLES)
        res = audit(orders, settlements, rules, today=date(2026, 4, 5))
        hpath, jpath = write_reports(res, tmp_path)
        html_text = hpath.read_text()
        assert "FeeClaw" in html_text
        assert "recoverable" in html_text.lower()
        assert jpath.exists()


# --- CLI e2e ---

class TestCLI:
    def test_cli_audit_e2e(self, tmp_path):
        from feeclaw.cli import main
        out = tmp_path / "out"
        rc = main([
            "audit",
            "--orders", str(SAMPLES / "orders_sample.csv"),
            "--settlements", str(SAMPLES / "settlements_sample.csv"),
            "--fee-tables", str(FEE_TABLES),
            "-o", str(out),
            "--today", "2026-04-05",
        ])
        assert rc == 0
        assert (out / "report.html").exists()
        assert (out / "report.json").exists()
        data = json.loads((out / "report.json").read_text())
        assert data["summary"]["finding_count"] >= 10
