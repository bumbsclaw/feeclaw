"""CSV parsers for orders and settlements."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .models import D, Order, SettlementLine


def _parse_date(s: str) -> date:
    s = (s or "").strip()
    if not s:
        raise ValueError("empty date")
    # Try multiple formats
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    # ISO datetime?
    try:
        return datetime.fromisoformat(s).date()
    except ValueError:
        pass
    raise ValueError(f"Unparseable date: {s!r}")


def _norm_header(k: str) -> str:
    return k.strip().lower().replace(" ", "_").replace("-", "_").replace("/", "_")


# Map flexible header names → canonical field
_ORDER_ALIASES = {
    "order_id": ["order_id", "orderid", "order_number", "order_no", "order_sn"],
    "marketplace": ["marketplace", "platform", "channel", "source"],
    "order_date": ["order_date", "order_time", "created_at", "creation_date", "date", "order_created"],
    "category": ["category", "product_category", "item_category", "cat"],
    "market": ["market", "country", "region", "ship_to_country"],
    "gmv": ["gmv", "gross_amount", "item_total", "order_amount", "total_amount", "amount", "price"],
    "shipping_fee_actual": ["shipping_fee_actual", "shipping_fee", "shipping", "delivery_fee"],
    "voucher_total": ["voucher_total", "voucher_amount", "voucher_value", "voucher_face_value"],
    "campaign_id": ["campaign_id", "promo_id", "promotion_id", "campaign"],
    "campaign_discount": ["campaign_discount", "campaign_amount", "promo_discount"],
    "quantity": ["quantity", "qty", "units"],
}

_SETTLEMENT_ALIASES = {
    "order_id": ["order_id", "orderid", "order_number", "order_no", "order_sn"],
    "marketplace": ["marketplace", "platform", "channel", "source"],
    "settlement_date": ["settlement_date", "payout_date", "settlement_time", "payout_time", "date"],
    "commission_charged": ["commission_charged", "commission_fee", "commission", "platform_commission"],
    "payment_fee_charged": ["payment_fee_charged", "payment_fee", "transaction_fee", "service_fee"],
    "shipping_fee_charged": ["shipping_fee_charged", "shipping_charged", "shipping_subsidy_charged", "logistics_fee"],
    "voucher_charged": ["voucher_charged", "voucher_cost", "voucher_fee", "voucher_seller_share"],
    "campaign_credit": ["campaign_credit", "campaign_reimbursement", "campaign_subsidy", "promo_credit"],
    "reimbursement_amount": ["reimbursement_amount", "reimbursement", "refund_credit"],
    "net_payout": ["net_payout", "payout_amount", "net_amount", "settlement_amount", "payout"],
}


def _build_col_map(headers: list[str], aliases: dict[str, list[str]]) -> dict[str, str]:
    """Map canonical field → actual header present in CSV."""
    norm_headers = {_norm_header(h): h for h in headers}
    col_map: dict[str, str] = {}
    for canon, alts in aliases.items():
        for alt in alts:
            if alt in norm_headers:
                col_map[canon] = norm_headers[alt]
                break
    return col_map


def _get(row: dict, col_map: dict, canon: str, default: str = "") -> str:
    hdr = col_map.get(canon)
    if hdr is None:
        return default
    return (row.get(hdr) or "").strip()


def parse_orders_csv(content: bytes | str) -> list[Order]:
    text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
    if not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []
    col_map = _build_col_map(reader.fieldnames, _ORDER_ALIASES)
    if "order_id" not in col_map:
        raise ValueError(f"Orders CSV missing order_id column. Headers: {reader.fieldnames}")
    if "gmv" not in col_map:
        raise ValueError(f"Orders CSV missing amount/gmv column. Headers: {reader.fieldnames}")
    orders: list[Order] = []
    for row in reader:
        oid = _get(row, col_map, "order_id")
        if not oid or oid.lower() in ("total", "summary"):
            continue
        mp = (_get(row, col_map, "marketplace") or "shopee").lower()
        date_str = _get(row, col_map, "order_date")
        if not date_str:
            continue
        try:
            od = _parse_date(date_str)
        except ValueError:
            continue
        cat = (_get(row, col_map, "category") or "general").lower()
        market = (_get(row, col_map, "market") or "SG").upper()
        gmv = D(_get(row, col_map, "gmv"))
        shipping_fee = D(_get(row, col_map, "shipping_fee_actual"))
        voucher_total = D(_get(row, col_map, "voucher_total"))
        campaign_id = _get(row, col_map, "campaign_id")
        campaign_discount = D(_get(row, col_map, "campaign_discount"))
        qty_raw = _get(row, col_map, "quantity", "1")
        try:
            qty = int(float(qty_raw)) if qty_raw else 1
        except ValueError:
            qty = 1
        orders.append(Order(
            order_id=oid, marketplace=mp, order_date=od, category=cat,
            market=market, gmv=gmv, shipping_fee_actual=shipping_fee,
            voucher_total=voucher_total, campaign_id=campaign_id,
            campaign_discount=campaign_discount, quantity=qty, raw=dict(row),
        ))
    return orders


def parse_settlements_csv(content: bytes | str) -> list[SettlementLine]:
    text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
    if not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        return []
    col_map = _build_col_map(reader.fieldnames, _SETTLEMENT_ALIASES)
    if "order_id" not in col_map:
        raise ValueError(f"Settlement CSV missing order_id column. Headers: {reader.fieldnames}")
    lines: list[SettlementLine] = []
    for row in reader:
        oid = _get(row, col_map, "order_id")
        if not oid or oid.lower() in ("total", "summary"):
            continue
        mp = (_get(row, col_map, "marketplace") or "shopee").lower()
        sd_str = _get(row, col_map, "settlement_date")
        try:
            sd = _parse_date(sd_str) if sd_str else date.today()
        except ValueError:
            sd = date.today()
        lines.append(SettlementLine(
            order_id=oid, marketplace=mp, settlement_date=sd,
            commission_charged=D(_get(row, col_map, "commission_charged")),
            payment_fee_charged=D(_get(row, col_map, "payment_fee_charged")),
            shipping_fee_charged=D(_get(row, col_map, "shipping_fee_charged")),
            voucher_charged=D(_get(row, col_map, "voucher_charged")),
            campaign_credit=D(_get(row, col_map, "campaign_credit")),
            reimbursement_amount=D(_get(row, col_map, "reimbursement_amount")),
            net_payout=D(_get(row, col_map, "net_payout")),
            raw=dict(row),
        ))
    return lines


def load_csv_auto(path: Path) -> tuple[list[Order], list[SettlementLine]]:
    """Heuristic loader: detect whether a CSV is orders or settlements by headers."""
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    if not text.strip():
        return [], []
    first_line = text.splitlines()[0].lower()
    # settlement markers
    settlement_markers = ["commission_charged", "commission_fee", "settlement", "payout"]
    if any(m in first_line for m in settlement_markers):
        return [], parse_settlements_csv(text)
    # default try orders first; if it has commission columns, it's settlements
    try:
        orders = parse_orders_csv(text)
        if orders:
            return orders, []
    except ValueError:
        pass
    return [], parse_settlements_csv(text)
