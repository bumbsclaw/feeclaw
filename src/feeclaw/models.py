"""FeeClaw data models."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Optional


def D(v) -> Decimal:
    if v is None or v == "":
        return Decimal("0")
    return Decimal(str(v).strip().replace(",", "").replace("$", "").replace("S$", ""))


@dataclass
class FeeRule:
    """One versioned fee-schedule row."""
    marketplace: str          # shopee | lazada
    category: str             # e.g. electronics, fashion, health_beauty, general
    market: str               # SG | MY | etc.
    effective_from: date
    effective_to: Optional[date]   # None = open-ended
    commission_pct: Decimal   # e.g. 5.5 means 5.5%
    payment_fee_pct: Decimal  # e.g. 2.0
    shipping_subsidy_cap: Decimal  # max seller shipping subsidy
    voucher_seller_share_pct: Decimal  # seller share of voucher cost
    campaign_commission_override_pct: Optional[Decimal] = None  # promo override
    promo_id: str = ""        # e.g. "3.3_MEGA" — empty = baseline
    source: str = ""          # citation string e.g. "Shopee Fee Schedule v2026-03-01 §2.1"
    version: str = ""         # table version label

    def is_effective(self, d: date) -> bool:
        if d < self.effective_from:
            return False
        if self.effective_to and d > self.effective_to:
            return False
        return True

    @property
    def commission_rate(self) -> Decimal:
        return self.commission_pct / Decimal("100")

    @property
    def payment_fee_rate(self) -> Decimal:
        return self.payment_fee_pct / Decimal("100")

    @property
    def voucher_rate(self) -> Decimal:
        return self.voucher_seller_share_pct / Decimal("100")


@dataclass
class Order:
    order_id: str
    marketplace: str
    order_date: date
    category: str
    market: str               # SG | MY
    gmv: Decimal              # gross merchandise value
    shipping_fee_actual: Decimal = Decimal("0")
    voucher_total: Decimal = Decimal("0")  # total voucher face value
    campaign_id: str = ""     # campaign/promo the order was in
    campaign_discount: Decimal = Decimal("0")  # campaign discount amount
    quantity: int = 1
    raw: dict = field(default_factory=dict)


@dataclass
class SettlementLine:
    order_id: str
    marketplace: str
    settlement_date: date
    commission_charged: Decimal = Decimal("0")
    payment_fee_charged: Decimal = Decimal("0")
    shipping_fee_charged: Decimal = Decimal("0")
    voucher_charged: Decimal = Decimal("0")  # what was deducted for voucher cost-share
    campaign_credit: Decimal = Decimal("0")  # credits applied (0 = not applied)
    campaign_credit_expected: Decimal = Decimal("0")  # for reference
    reimbursement_amount: Decimal = Decimal("0")  # any reimbursement already credited
    net_payout: Decimal = Decimal("0")
    raw: dict = field(default_factory=dict)


@dataclass
class ExpectedFees:
    order_id: str
    expected_commission: Decimal
    expected_payment_fee: Decimal
    expected_shipping: Decimal
    expected_voucher_share: Decimal
    expected_campaign_credit: Decimal
    fee_rule: Optional[FeeRule] = None


@dataclass
class Finding:
    order_id: str
    marketplace: str
    leak_class: str           # commission_tier_miscalc | shipping_subsidy_miscalc | campaign_credit_missing | reimbursement_window_expiry | voucher_cost_share_error
    label: str                # human-readable title
    expected: Decimal
    actual: Decimal
    variance: Decimal         # expected - actual if overcharge, or missing credit amount
    severity: str             # critical | high | medium | low
    deadline: Optional[date]  # claim-by date
    days_until_deadline: Optional[int]
    urgency: str              # expired | urgent (<7d) | soon (<30d) | ok | no_deadline
    fee_rule_cited: str       # citation like "Shopee Fee Schedule v2026-03-01 §2.1 (5.5%)"
    evidence: dict = field(default_factory=dict)  # extra fields for claim pack
    order_date: Optional[date] = None
    settlement_date: Optional[date] = None


@dataclass
class AuditResult:
    findings: list[Finding]
    orders: list[Order]
    settlements: list[SettlementLine]
    expected_map: dict  # order_id -> ExpectedFees
    generated_at: datetime = field(default_factory=datetime.now)

    @property
    def total_recoverable(self) -> Decimal:
        return sum((f.variance for f in self.findings if f.variance > 0), Decimal("0"))

    @property
    def by_marketplace(self) -> dict:
        from collections import Counter
        c = Counter(f.marketplace for f in self.findings)
        return dict(c)

    @property
    def by_leak_class(self) -> dict:
        from collections import Counter
        c = Counter(f.leak_class for f in self.findings)
        return dict(c)
