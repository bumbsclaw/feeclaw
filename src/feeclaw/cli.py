"""FeeClaw CLI: `feeclaw audit orders.csv settlements.csv --fee-tables fee_tables/ -o out/`."""
from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from .fee_tables import load_fee_tables_dir
from .parsers import parse_orders_csv, parse_settlements_csv, load_csv_auto
from .engine import audit
from .report import write_reports


def _load_orders(paths: list[str]) -> list:
    orders = []
    for p in paths:
        path = Path(p)
        if not path.exists():
            sys.exit(f"error: file not found: {p}")
        o, s = load_csv_auto(path)
        # If auto detected as settlements, try explicit orders parse
        if not o and s:
            # might be a settlement file passed as orders — skip
            continue
        if o:
            orders.extend(o)
        else:
            # try explicit orders parsing (maybe auto misclassified)
            try:
                explicit = parse_orders_csv(path.read_bytes())
                orders.extend(explicit)
            except ValueError:
                pass
    return orders


def _load_settlements(paths: list[str]) -> list:
    settlements = []
    for p in paths:
        path = Path(p)
        if not path.exists():
            sys.exit(f"error: file not found: {p}")
        # try settlements parse directly
        try:
            sl = parse_settlements_csv(path.read_bytes())
            if sl:
                settlements.extend(sl)
                continue
        except ValueError:
            pass
        _, s = load_csv_auto(path)
        settlements.extend(s)
    return settlements


def main(argv=None):
    ap = argparse.ArgumentParser(prog="feeclaw",
                                 description="FeeClaw — Shopee/Lazada settlement ledger auditor")
    sub = ap.add_subparsers(dest="cmd", required=True)

    # audit command
    a = sub.add_parser("audit", help="audit settlement files vs fee tables")
    a.add_argument("inputs", nargs="*", help="CSV files (orders + settlements — auto-detected)")
    a.add_argument("--orders", dest="orders_files", nargs="*", default=[], help="order CSV(s) (explicit)")
    a.add_argument("--settlements", dest="settlement_files", nargs="*", default=[], help="settlement CSV(s) (explicit)")
    a.add_argument("--fee-tables", dest="fee_tables", default="fee_tables",
                   help="fee-tables directory or CSV file (default: fee_tables/)")
    a.add_argument("-o", "--out", default="out", help="output directory (default: out/)")
    a.add_argument("--today", default=None, help="override 'today' for deadline math (YYYY-MM-DD)")

    # serve
    s = sub.add_parser("serve", help="start the web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=5000)

    args = ap.parse_args(argv)

    if args.cmd == "serve":
        from .webapp import create_app
        app = create_app()
        print(f"FeeClaw UI → http://{args.host}:{args.port}")
        app.run(host=args.host, port=args.port, debug=False)
        return 0

    # audit path
    today = None
    if getattr(args, "today", None):
        from datetime import datetime
        today = datetime.strptime(args.today, "%Y-%m-%d").date()

    orders = []
    settlements = []

    # explicit flags take precedence
    if args.orders_files:
        for p in args.orders_files:
            orders.extend(parse_orders_csv(Path(p).read_bytes()))
    if args.settlement_files:
        for p in args.settlement_files:
            settlements.extend(parse_settlements_csv(Path(p).read_bytes()))

    # positional auto-detected inputs
    if args.inputs:
        for p in args.inputs:
            path = Path(p)
            # try to detect type
            text = path.read_bytes().decode("utf-8-sig", errors="replace")
            low = text.splitlines()[0].lower() if text.strip() else ""
            is_settlement = any(k in low for k in ["commission_charged", "commission_fee", "settlement", "payout_amount", "net_payout"])
            is_order = any(k in low for k in ["gmv", "gross_amount", "order_date", "order_time"]) and not is_settlement
            if is_settlement:
                settlements.extend(parse_settlements_csv(text))
            elif is_order:
                orders.extend(parse_orders_csv(text))
            else:
                # heuristic: try both
                try:
                    o = parse_orders_csv(text)
                    if o:
                        orders.extend(o)
                        continue
                except ValueError:
                    pass
                try:
                    sl = parse_settlements_csv(text)
                    settlements.extend(sl)
                except ValueError:
                    sys.exit(f"error: could not parse {p} as orders or settlements — check headers")

    if not orders and not settlements:
        sys.exit("error: no orders or settlements parsed — check input files and headers.\n"
                 "Try: feeclaw audit --orders orders.csv --settlements settlements.csv --fee-tables fee_tables/ -o out/")

    fee_tables_path = Path(args.fee_tables)
    # also try samples/fee_tables if default not found
    if not fee_tables_path.exists():
        alt = Path("samples/fee_tables")
        if alt.exists():
            fee_tables_path = alt
        else:
            # search relative to package
            alt2 = Path(__file__).parent.parent.parent / "samples" / "fee_tables"
            if alt2.exists():
                fee_tables_path = alt2
            else:
                sys.exit(f"error: fee tables not found: {args.fee_tables}")

    rules = load_fee_tables_dir(fee_tables_path)
    if not rules:
        sys.exit(f"error: no fee rules loaded from {fee_tables_path}")

    result = audit(orders, settlements, rules, today=today)
    outdir = Path(args.out)
    hpath, jpath = write_reports(result, outdir)

    total = result.total_recoverable
    n = len(result.findings)
    urgent = sum(1 for f in result.findings if f.urgency in ("expired", "urgent"))
    print(f"audited: {len(orders)} orders, {len(settlements)} settlements, {len(rules)} fee rules")
    print(f"findings: {n} leak(s), S${total:.2f} recoverable ({urgent} urgent/expiring)")
    if n:
        from collections import Counter
        by_class = Counter(f.leak_class for f in result.findings)
        for k, v in by_class.most_common():
            print(f"  · {k}: {v}")
    print(f"reports → {hpath} + {jpath}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
