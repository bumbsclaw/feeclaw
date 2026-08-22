"""FeeClaw audit engine: expected-fee calc, variance detection, deadline tracking."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP

from .fee_tables import resolve_fee_rule
from .models import AuditResult, ExpectedFees, FeeRule, Finding, Order, SettlementLine


# --- Config ---
TOLERANCE_ABS = Decimal("0.05")   # 5 cents — ignore rounding
TOLERANCE_PCT = Decimal("0.005")  # 0.5% relative tolerance
REIMBURSEMENT_WINDOW_DAYS = 90    # most Shopee/Lazada windows (campaign-specific may differ)
CAMPAIGN_CREDIT_WINDOW_DAYS = 30  # campaign credits should post within 30d
DEFAULT_CLAIM_WINDOW_DAYS = 60    # generic overcharge claim window

# Per-leak-class deadlines (days from settlement_date)
CLAIM_WINDOWS: dict[str, int] = {
    "commission_tier_miscalc": 60,
    "shipping_subsidy_miscalc": 45,
    "campaign_credit_missing": 30,
    "reimbursement_window_expiry": 90,
    "voucher_cost_share_error": 60,
}


def _money(v: Decimal) -> Decimal:
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _variance_significant(expected: Decimal, actual: Decimal,
                          tol_abs: Decimal = TOLERANCE_ABS,
                          tol_pct: Decimal = TOLERANCE_PCT) -> bool:
    diff = abs(expected - actual)
    if diff <= tol_abs:
        return False
    base = max(abs(expected), abs(actual))
    if base > 0 and diff / base <= tol_pct:
        return False
    return diff > tol_abs


def compute_expected_fees(order: Order, rules: list[FeeRule]) -> ExpectedFees:
    rule = resolve_fee_rule(rules, order.marketplace, order.category,
                            order.market, order.order_date, order.campaign_id)
    if not rule:
        # No rule → zero expectations (flag as no_rule finding upstream if settlement shows charges)
        return ExpectedFees(order_id=order.order_id,
                            expected_commission=Decimal("0"),
                            expected_payment_fee=Decimal("0"),
                            expected_shipping=Decimal("0"),
                            expected_voucher_share=Decimal("0"),
                            expected_campaign_credit=Decimal("0"))

    # Commission: GMV * rate (override if promo)
    if rule.campaign_commission_override_pct is not None and order.campaign_id and rule.promo_id.lower() == order.campaign_id.lower():
        comm_rate = rule.campaign_commission_override_pct / Decimal("100")
    else:
        comm_rate = rule.commission_rate
    expected_commission = _money(order.gmv * comm_rate)

    expected_payment_fee = _money(order.gmv * rule.payment_fee_rate)

    # Shipping: subsidy cap — expected charge is min(actual shipping, cap)? Actually seller should not be charged beyond cap.
    # The "expected_shipping" is the fair charge = min(shipping_fee_actual, cap) or cap itself if no actual?
    # For audit: if actual charged > cap, variance exists.
    expected_shipping = rule.shipping_subsidy_cap  # the cap is what seller should be charged at most

    expected_voucher_share = _money(order.voucher_total * rule.voucher_rate)

    # Campaign credit: if order was in a campaign, expected credit equals campaign_discount (platform should reimburse)
    expected_campaign_credit = _money(order.campaign_discount) if order.campaign_id else Decimal("0")

    return ExpectedFees(
        order_id=order.order_id,
        expected_commission=expected_commission,
        expected_payment_fee=expected_payment_fee,
        expected_shipping=expected_shipping,
        expected_voucher_share=expected_voucher_share,
        expected_campaign_credit=expected_campaign_credit,
        fee_rule=rule,
    )


def _deadline(base_date: date, leak_class: str) -> date:
    window = CLAIM_WINDOWS.get(leak_class, DEFAULT_CLAIM_WINDOW_DAYS)
    return base_date + timedelta(days=window)


def _urgency(deadline: date, today: date) -> tuple[str, int]:
    days_left = (deadline - today).days
    if days_left < 0:
        return "expired", days_left
    elif days_left <= 7:
        return "urgent", days_left
    elif days_left <= 30:
        return "soon", days_left
    else:
        return "ok", days_left


def _severity_for_variance(variance: Decimal, deadline_urgency: str) -> str:
    if variance >= Decimal("50"):
        return "critical" if deadline_urgency in ("urgent", "expired") else "high"
    elif variance >= Decimal("10"):
        return "high" if deadline_urgency in ("urgent", "expired") else "medium"
    elif variance >= Decimal("1"):
        return "medium"
    return "low"


def audit(orders: list[Order], settlements: list[SettlementLine],
          rules: list[FeeRule], today: date | None = None) -> AuditResult:
    if today is None:
        today = date.today()

    # Index settlements by order_id
    settlement_by_order: dict[str, SettlementLine] = {}
    for s in settlements:
        settlement_by_order[s.order_id] = s

    expected_map: dict[str, ExpectedFees] = {}
    findings: list[Finding] = []

    for order in orders:
        expected = compute_expected_fees(order, rules)
        expected_map[order.order_id] = expected
        settlement = settlement_by_order.get(order.order_id)

        if not settlement:
            # Missing settlement — may still flag campaign credit missing if applicable?
            # Not enough data to flag miscalc; just note expected for drill-down
            continue

        rule_citation = ""
        if expected.fee_rule:
            r = expected.fee_rule
            rule_citation = f"{r.source or r.marketplace + ' Fee Schedule'} v{r.version or r.effective_from} §{r.category} ({r.commission_pct}% comm, {r.payment_fee_pct}% pay-fee)"

        # 1. Commission tier miscalc
        if _variance_significant(expected.expected_commission, settlement.commission_charged):
            variance = settlement.commission_charged - expected.expected_commission
            if variance > 0:  # overcharged
                dl = _deadline(settlement.settlement_date, "commission_tier_miscalc")
                urg, days_left = _urgency(dl, today)
                findings.append(Finding(
                    order_id=order.order_id, marketplace=order.marketplace,
                    leak_class="commission_tier_miscalc",
                    label="Commission overcharged — wrong tier/promo rate applied",
                    expected=expected.expected_commission,
                    actual=settlement.commission_charged,
                    variance=_money(variance),
                    severity=_severity_for_variance(_money(variance), urg),
                    deadline=dl, days_until_deadline=days_left, urgency=urg,
                    fee_rule_cited=rule_citation,
                    evidence={"gmv": str(order.gmv), "category": order.category,
                              "market": order.market, "campaign_id": order.campaign_id,
                              "settlement_date": str(settlement.settlement_date)},
                    order_date=order.order_date, settlement_date=settlement.settlement_date,
                ))

        # 2. Payment fee miscalc (often lumped with commission — flag separately)
        if _variance_significant(expected.expected_payment_fee, settlement.payment_fee_charged):
            variance = settlement.payment_fee_charged - expected.expected_payment_fee
            if variance > 0:
                dl = _deadline(settlement.settlement_date, "commission_tier_miscalc")
                urg, days_left = _urgency(dl, today)
                findings.append(Finding(
                    order_id=order.order_id, marketplace=order.marketplace,
                    leak_class="commission_tier_miscalc",
                    label="Payment/transaction fee overcharged",
                    expected=expected.expected_payment_fee,
                    actual=settlement.payment_fee_charged,
                    variance=_money(variance),
                    severity=_severity_for_variance(_money(variance), urg),
                    deadline=dl, days_until_deadline=days_left, urgency=urg,
                    fee_rule_cited=rule_citation,
                    evidence={"gmv": str(order.gmv), "category": order.category},
                    order_date=order.order_date, settlement_date=settlement.settlement_date,
                ))

        # 3. Shipping subsidy miscalc — charged > cap
        if settlement.shipping_fee_charged > 0 and expected.expected_shipping > 0:
            if settlement.shipping_fee_charged > expected.expected_shipping + TOLERANCE_ABS:
                variance = settlement.shipping_fee_charged - expected.expected_shipping
                dl = _deadline(settlement.settlement_date, "shipping_subsidy_miscalc")
                urg, days_left = _urgency(dl, today)
                findings.append(Finding(
                    order_id=order.order_id, marketplace=order.marketplace,
                    leak_class="shipping_subsidy_miscalc",
                    label="Shipping fee over cap — subsidy not applied",
                    expected=expected.expected_shipping,
                    actual=settlement.shipping_fee_charged,
                    variance=_money(variance),
                    severity=_severity_for_variance(_money(variance), urg),
                    deadline=dl, days_until_deadline=days_left, urgency=urg,
                    fee_rule_cited=rule_citation,
                    evidence={"shipping_fee_actual": str(order.shipping_fee_actual),
                              "cap": str(expected.expected_shipping)},
                    order_date=order.order_date, settlement_date=settlement.settlement_date,
                ))

        # 4. Campaign credit not applied
        if expected.expected_campaign_credit > 0:
            # If campaign_credit is 0 (or much less than expected), it's missing
            if settlement.campaign_credit < expected.expected_campaign_credit - TOLERANCE_ABS:
                variance = expected.expected_campaign_credit - settlement.campaign_credit
                dl = _deadline(settlement.settlement_date, "campaign_credit_missing")
                urg, days_left = _urgency(dl, today)
                findings.append(Finding(
                    order_id=order.order_id, marketplace=order.marketplace,
                    leak_class="campaign_credit_missing",
                    label="Campaign credit not applied — reimbursement not credited",
                    expected=expected.expected_campaign_credit,
                    actual=settlement.campaign_credit,
                    variance=_money(variance),
                    severity=_severity_for_variance(_money(variance), urg),
                    deadline=dl, days_until_deadline=days_left, urgency=urg,
                    fee_rule_cited=rule_citation,
                    evidence={"campaign_id": order.campaign_id,
                              "campaign_discount": str(order.campaign_discount)},
                    order_date=order.order_date, settlement_date=settlement.settlement_date,
                ))

        # 5. Voucher cost-share error
        if order.voucher_total > 0 or settlement.voucher_charged > 0:
            if _variance_significant(expected.expected_voucher_share, settlement.voucher_charged):
                variance = settlement.voucher_charged - expected.expected_voucher_share
                if variance > 0:
                    dl = _deadline(settlement.settlement_date, "voucher_cost_share_error")
                    urg, days_left = _urgency(dl, today)
                    findings.append(Finding(
                        order_id=order.order_id, marketplace=order.marketplace,
                        leak_class="voucher_cost_share_error",
                        label="Voucher cost-share overcharged — wrong seller share ratio",
                        expected=expected.expected_voucher_share,
                        actual=settlement.voucher_charged,
                        variance=_money(variance),
                        severity=_severity_for_variance(_money(variance), urg),
                        deadline=dl, days_until_deadline=days_left, urgency=urg,
                        fee_rule_cited=rule_citation,
                        evidence={"voucher_total": str(order.voucher_total),
                                  "expected_share": str(expected.expected_voucher_share)},
                        order_date=order.order_date, settlement_date=settlement.settlement_date,
                    ))

    # 6. Reimbursement window expiry — orders with NO settlement > window days ago are at risk
    for order in orders:
        if order.order_id in settlement_by_order:
            continue
        # No settlement at all — reimbursement window ticking
        dl = order.order_date + timedelta(days=REIMBURSEMENT_WINDOW_DAYS)
        urg, days_left = _urgency(dl, today)
        if urg in ("expired", "urgent", "soon"):
            findings.append(Finding(
                order_id=order.order_id, marketplace=order.marketplace,
                leak_class="reimbursement_window_expiry",
                label="Order without settlement — reimbursement window closing" if urg != "expired" else "Order without settlement — window EXPIRED",
                expected=Decimal("0"),
                actual=Decimal("0"),
                variance=Decimal("0"),
                severity="high" if urg == "expired" else "medium",
                deadline=dl, days_until_deadline=days_left, urgency=urg,
                fee_rule_cited="Platform reimbursement policy — 90-day filing window",
                evidence={"order_date": str(order.order_date), "gmv": str(order.gmv)},
                order_date=order.order_date, settlement_date=None,
            ))

    # Sort findings: urgency first, then variance descending
    urgency_rank = {"expired": 0, "urgent": 1, "soon": 2, "ok": 3, "no_deadline": 4}
    findings.sort(key=lambda f: (urgency_rank.get(f.urgency, 4), -f.variance))

    return AuditResult(findings=findings, orders=orders, settlements=settlements,
                       expected_map=expected_map, generated_at=today)
