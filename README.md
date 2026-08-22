# FeeClaw — Shopee / Lazada Settlement Ledger Auditor

**Your March flash-sale reimbursements expire Friday — S$82.09 in claims filed today.**

FeeClaw rebuilds the per-order *true* ledger for Shopee and Lazada settlement files, compares expected-vs-actual fees against versioned fee tables (by marketplace × category × promo × market), and produces portal-ready claim packs with deadlines, variance proofs and fee-rule citations. CSV-first onboarding; no live API needed for day-one value.

No money is moved. The platform credits the seller; FeeClaw invoices its fee separately — MAS PSA §2 clean.

---

## Gauntlet story

Round 6 ran 16 ideas → 8 *all-WOUND* shortlist → two adversarial juries → independent ranking.

| Rank | Idea | Score | Verdict |
|------|------|-------|---------|
| **#1** | **FeeClaw** | **64.9 / 100** | WOUND — BUILD pilot-gated |
| #2 | CPFCheck | 53.7 | WOUND — bundle anchor |
| #3 | FreightSurch | 50.5 | WOUND — narrow |

FeeClaw won because it was the **only** WOUND with a SEA-empty but globally-validated wedge (GETIDA proves 25% contingency for marketplace settlement audit on Amazon), a deadline-driven demo (90-day backfill → portal-filed tickets before expiry), and a compounding data moat (versioned fee-schedule library). Every other candidate was SG-capped lifestyle math with no new budget line.

**Honest score:** 64.9 STILL does not clear the 68.5 category-creator bar (R5 precedent). Wow is *real conditional* — the day-one backfill is forensic deadline urgency, not theatrical AI — but it is a *geographic port* of an occupied Amazon mechanism, not a new category. Shopee/Lazada could add fee-transparency; BigSeller/Ginee could ship anomaly detection.

### Three UNVERIFIED flags — your acceptance gates

1. **1–3% GMV leakage exists (S$500–3K per 90-day backfill)** — if avg < S$1K, KILL. *Verify:* 10-seller 90-day backfill.
2. **Portal tickets succeed at ≥30%** — draft-only = gloss. *Verify:* file 1 ticket per seller end-to-end, confirm credit memo.
3. **Fee-table versioning maintainable weekly without manual RCA** — if >2 hrs/week, KILL. *Verify:* track update time for 4 consecutive promo weeks.

**Honest ceilings & kill gates:** S$250–700K ARR band (venture-adjacent, the only one in the cohort). KILL if backfill avg < S$1K, win-rate < 30%, or weekly table maintenance needs manual RCA.

---

## Quick start

```bash
pip install -e .

# Audit with explicit file roles
feeclaw audit --orders samples/orders_sample.csv \
              --settlements samples/settlements_sample.csv \
              --fee-tables samples/fee_tables -o out/ --today 2026-04-05

# Or drop CSVs positionally (auto-detected)
feeclaw audit samples/orders_sample.csv samples/settlements_sample.csv --fee-tables samples/fee_tables -o out/

# Web UI
feeclaw serve  # → http://127.0.0.1:5000
```

Output: `out/report.html` (per-order drill-down + claim packs + deadline banner) and `out/report.json` (machine-readable).

## Sample run

```
$ feeclaw audit --orders samples/orders_sample.csv --settlements samples/settlements_sample.csv --fee-tables samples/fee_tables -o out --today 2026-04-05
audited: 11 orders, 10 settlements, 10 fee rules
findings: 15 leak(s), S$82.09 recoverable (5 urgent/expiring)
  · campaign_credit_missing: 4
  · commission_tier_miscalc: 4
  · voucher_cost_share_error: 4
  · shipping_subsidy_miscalc: 2
  · reimbursement_window_expiry: 1
reports → out/report.html + out/report.json
```

Banner: **⏰ S$82.09 recoverable — 5 claim(s) expiring this week!** (S$25 campaign credit for SP-10001 expires 2026-04-05 itself — the wow moment is urgency).

### Leak classes exercised by samples

| Leak class | Example in samples | Variance |
|---|---|---|
| Commission tier miscalc (promo override ignored) | SP-10001 Shopee electronics 299×5% charged, expected 3% during 3.3_MEGA | S$5.98 |
| Shipping subsidy miscalc (cap not applied) | SP-10006 cap S$3.50, charged S$5.80 | S$2.30 |
| Campaign credit missing | SP-10001 S$25, SP-10002 S$8, SP-10006 S$10, SP-10009 S$6 | S$49.00 |
| Voucher cost-share error | SP-10005 lazada voucher S$20 charged S$14 vs 50% | S$4.00 |
| Reimbursement window expiry | SP-10011 (Jan order) no settlement — 90-day window closing | — |

---

## CSV contracts

### Orders — `order_id, marketplace, order_date, category, market, gmv, ...`
Headers are flexible (see `src/feeclaw/parsers.py` for aliases). Minimal:
```csv
order_id,marketplace,order_date,category,market,gmv,shipping_fee_actual,voucher_total,campaign_id,campaign_discount
SP-1,shopee,2026-03-03,electronics,SG,299.00,4.50,0,3.3_MEGA,25.00
```

### Settlements — `order_id, marketplace, settlement_date, commission_charged, payment_fee_charged, shipping_fee_charged, voucher_charged, campaign_credit, ...`
```csv
order_id,marketplace,settlement_date,commission_charged,campaign_credit
SP-1,shopee,2026-03-06,14.95,0
```

### Fee tables — `marketplace, category, market, effective_from, effective_to, commission_pct, payment_fee_pct, shipping_subsidy_cap, voucher_seller_share_pct, campaign_commission_override_pct, promo_id, source, version`
```csv
marketplace,category,market,effective_from,commission_pct,payment_fee_pct,shipping_subsidy_cap,voucher_seller_share_pct,campaign_commission_override_pct,promo_id
shopee,electronics,SG,2026-01-01,5.0,2.0,3.50,50,, 
shopee,electronics,SG,2026-03-01,5.0,2.0,3.50,50,3.0,3.3_MEGA
```

Versioning: most-recent `effective_from` wins. Promo overrides only apply when the order's `campaign_id` matches `promo_id`.

## Deadline & urgency model

Per-leak-class claim windows: campaign credits 30d, shipping 45d, commission/voucher 60d, reimbursement 90d from `settlement_date` (or `order_date` for missing settlements). Urgency: `expired` (<0d), `urgent` (≤7d), `soon` (≤30d), `ok`. Banner urgency drives the wow.

## API shape (future — not required for v0.1)

```
Shopee OpenPlatform:
  POST /api/v2/shop/get_shop_info
  GET  /api/v2/finance/settlement  →  normalized to Order + Settlement CSVs

Lazada OpenPlatform:
  GET /finance/payout/detail/get
  GET /finance/transaction/detail/get
```

v0.1 is **CSV-first** — sellers export settlement + order reports from Seller Centre and drop them in. API adapters slot in behind the same parsers without changing engine/report.

## Project layout

```
feeclaw/
├── src/feeclaw/      — engine, models, parsers, fee_tables, report, cli, webapp
├── samples/          — realistic synthetic Shopee/Lazada orders + settlements + fee tables
├── tests/            — 18 pytest tests (fee calc, variance, deadlines, parsers, CLI e2e)
├── .github/workflows/ci.yml
└── pyproject.toml
```

## Development

```bash
pip install -e .[dev]
pytest -q              # 18 tests
feeclaw audit --help
feeclaw serve --port 5000
```

## Honest math

Wounds: platform drift weekly, portal win-rate mediation, BigSeller/Ginee absorption. Moat is versioned fee-table library that compounds per marketplace/category/promo — the only compounding moat in the cohort — but it must be maintained weekly without manual RCA or it becomes a treadmill. Do not claim generic "AI anomaly detection" — the product is forensic expected-vs-actual math.

---

*Built from venture-lab Round 6 gauntlet — FeeClaw #1 (64.9/100), pilot-gated. See `research/FINAL_RANKING_R2.md` and `research/dossier_FeeClaw.md` for evidence.*
