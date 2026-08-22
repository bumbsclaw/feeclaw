"""Fee table loader — versioned CSV → list[FeeRule]."""
from __future__ import annotations

import csv
import io
from datetime import date
from decimal import Decimal
from pathlib import Path

from .models import D, FeeRule


def _parse_date(s: str) -> date | None:
    s = (s or "").strip()
    if not s or s.lower() in ("", "none", "null", "open", "ongoing"):
        return None
    # Support YYYY-MM-DD and DD/MM/YYYY
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d", "%d-%m-%Y"):
        try:
            from datetime import datetime
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unparseable date: {s!r}")


def _parse_pct(s: str) -> Decimal:
    s = (s or "").strip().replace("%", "")
    if not s:
        return Decimal("0")
    return Decimal(s)


def parse_fee_tables_csv(content: bytes | str) -> list[FeeRule]:
    """Parse a fee-schedule CSV into FeeRules.

    Expected headers (case-insensitive, flexible):
      marketplace, category, market, effective_from, effective_to,
      commission_pct, payment_fee_pct, shipping_subsidy_cap,
      voucher_seller_share_pct, campaign_commission_override_pct,
      promo_id, source, version
    Missing optional cols default to 0 / "".
    """
    text = content.decode("utf-8-sig") if isinstance(content, bytes) else content
    if not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text))
    # normalize header keys: lower + underscores
    def norm(k: str) -> str:
        return k.strip().lower().replace(" ", "_").replace("-", "_")
    rules: list[FeeRule] = []
    for i, row in enumerate(reader, start=2):
        nrow = {norm(k): (v or "").strip() for k, v in row.items() if k}
        # skip empty rows
        if not any(nrow.values()):
            continue
        marketplace = nrow.get("marketplace", "shopee").lower()
        category = nrow.get("category", "general").lower()
        market = nrow.get("market", "SG").upper()
        eff_from = _parse_date(nrow.get("effective_from", "") or "2020-01-01")
        eff_to = _parse_date(nrow.get("effective_to", ""))
        commission_pct = _parse_pct(nrow.get("commission_pct", "0"))
        payment_fee_pct = _parse_pct(nrow.get("payment_fee_pct", "0"))
        shipping_cap = D(nrow.get("shipping_subsidy_cap", "0"))
        voucher_share = _parse_pct(nrow.get("voucher_seller_share_pct", "0"))
        override_raw = nrow.get("campaign_commission_override_pct", "")
        override = _parse_pct(override_raw) if override_raw.strip() else None
        promo_id = nrow.get("promo_id", "")
        source = nrow.get("source", "")
        version = nrow.get("version", "")
        rules.append(FeeRule(
            marketplace=marketplace,
            category=category,
            market=market,
            effective_from=eff_from,
            effective_to=eff_to,
            commission_pct=commission_pct,
            payment_fee_pct=payment_fee_pct,
            shipping_subsidy_cap=shipping_cap,
            voucher_seller_share_pct=voucher_share,
            campaign_commission_override_pct=override,
            promo_id=promo_id,
            source=source,
            version=version,
        ))
    return rules


def load_fee_tables_dir(path: Path | str) -> list[FeeRule]:
    """Load all CSV files in a directory (or a single file) as fee rules."""
    p = Path(path)
    rules: list[FeeRule] = []
    if p.is_file():
        rules.extend(parse_fee_tables_csv(p.read_bytes()))
    elif p.is_dir():
        for f in sorted(p.glob("*.csv")):
            rules.extend(parse_fee_tables_csv(f.read_bytes()))
            # also support FeeTables nested?
        # recurse one level for nested dirs? not needed
    else:
        raise FileNotFoundError(f"Fee tables path not found: {p}")
    return rules


def resolve_fee_rule(rules: list[FeeRule], order_marketplace: str, order_category: str,
                     order_market: str, order_date: date,
                     campaign_id: str = "") -> FeeRule | None:
    """Pick the best matching FeeRule for an order.

    Priority:
      1. marketplace + category + market + campaign (promo override)
      2. marketplace + category + market baseline
      3. marketplace + general category + market
    Most-recent effective_from wins within priority tier.
    """
    mp = order_marketplace.lower()
    cat = order_category.lower()
    mkt = order_market.upper()

    def candidates(promo_match: bool, cat_match: str) -> list[FeeRule]:
        out = []
        for r in rules:
            if r.marketplace != mp:
                continue
            if r.market != mkt:
                continue
            if cat_match != "any" and r.category != cat_match:
                continue
            if not r.is_effective(order_date):
                continue
            if promo_match:
                if not r.promo_id or r.promo_id.lower() != campaign_id.lower():
                    continue
            else:
                # baseline: no promo_id or promo_id irrelevant (baseline rows have empty promo_id)
                # we allow either, but promo rows only match when explicitly requested
                pass
            out.append(r)
        return out

    # Tier 1: promo-specific match (if campaign_id given)
    if campaign_id:
        cands = candidates(promo_match=True, cat_match=cat)
        if not cands:
            cands = candidates(promo_match=True, cat_match="general")
        if cands:
            return max(cands, key=lambda r: r.effective_from)

    # Tier 2: category-specific baseline
    cands = [r for r in rules if r.marketplace == mp and r.market == mkt
             and r.category == cat and r.is_effective(order_date)
             and not r.promo_id]  # baseline rows
    if not cands:
        # also consider rules with empty category as general fallback
        cands = [r for r in rules if r.marketplace == mp and r.market == mkt
                 and r.category == "general" and r.is_effective(order_date)]
    if cands:
        return max(cands, key=lambda r: r.effective_from)
    # Last resort: any marketplace+market match
    cands = [r for r in rules if r.marketplace == mp and r.market == mkt and r.is_effective(order_date)]
    if cands:
        return max(cands, key=lambda r: r.effective_from)
    return None
