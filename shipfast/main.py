"""T10: the pipeline.

    python -m shipfast.main --data data --out out --api-url http://localhost:8000 --api-key dev-key [--dsn ...]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
from decimal import Decimal

import pandas as pd

from .api import ApiClient
from .cleaning import CLEAN_COLUMNS, clean_shipments, load_reference, read_shipments
from .events import read_events, delivery_metrics
from .report import REPORT_COLUMNS, carrier_report


def _missing(v) -> bool:
    if v is None:
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def fmt_datetime(v) -> str:
    return "" if _missing(v) else pd.Timestamp(v).strftime("%Y-%m-%d %H:%M:%S")


def fmt_date(v) -> str:
    if _missing(v):
        return ""
    if isinstance(v, (dt.datetime, pd.Timestamp)):
        v = pd.Timestamp(v).date()
    return v.isoformat()


def fmt_number(places: int):
    def f(v) -> str:
        if _missing(v):
            return ""
        if isinstance(v, Decimal):
            return f"{v.quantize(Decimal(1).scaleb(-places))}"
        return f"{float(v):.{places}f}"
    return f


def fmt_bool(v) -> str:
    return "" if _missing(v) else ("true" if bool(v) else "false")


def fmt_text(v) -> str:
    return "" if _missing(v) else str(v)


def write_csv(df: pd.DataFrame, columns: list[str], formats: dict, path: pathlib.Path) -> None:
    out = pd.DataFrame({c: [formats.get(c, fmt_text)(v) for v in df[c]] for c in columns}, columns=columns)
    out.to_csv(path, index=False, encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-key", required=True)
    ap.add_argument("--dsn", help="optional: also load the clean shipments into PostgreSQL")
    a = ap.parse_args(argv)

    data, out = pathlib.Path(a.data), pathlib.Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    # 1. reference data + shipments -> clean / rejects
    carriers, cities = load_reference(data)
    raw = read_shipments(data / "shipments.csv")
    clean, rejects = clean_shipments(raw, carriers, cities)
    print(f"shipments: {len(raw)} rows read, {len(clean)} clean, {len(rejects)} rejected")

    # 2. events -> delivery metrics
    events, stats = read_events(data / "events")
    metrics = delivery_metrics(clean, events)
    print(f"events: {stats}")

    # 3. carrier report with exchange rates from the API
    client = ApiClient(a.api_url, a.api_key)
    report = carrier_report(clean, metrics, carriers, client.get_rate)

    # 4. customers
    customers = client.get_all_customers()
    print(f"customers: {len(customers)}")

    # 5. optional load into PostgreSQL
    if a.dsn:
        from .load import load_shipments
        load_shipments(clean, a.dsn)
        print("loaded clean shipments into PostgreSQL")

    write_csv(clean, CLEAN_COLUMNS, {
        "created_at": fmt_datetime, "updated_at": fmt_datetime, "promised_date": fmt_date,
        "weight_kg": fmt_number(3), "cost": fmt_number(2)}, out / "clean_shipments.csv")
    write_csv(rejects, ["row", "shipment_id", "reason"], {}, out / "rejects.csv")
    write_csv(metrics, ["shipment_id", "delivered_at", "transit_hours", "on_time"], {
        "delivered_at": fmt_datetime, "transit_hours": fmt_number(2), "on_time": fmt_bool},
        out / "delivery_metrics.csv")
    write_csv(report, REPORT_COLUMNS, {
        "on_time_rate": fmt_number(4), "avg_transit_hours": fmt_number(2), "revenue_usd": fmt_number(2)},
        out / "carrier_report.csv")

    summary = {
        "rows_read": int(len(raw)),
        "clean": int(len(clean)),
        "rejected": int(len(rejects)),
        "rejects_by_reason": {k: int(v) for k, v in sorted(rejects["reason"].value_counts().items())},
        "events": {k: int(v) for k, v in stats.items()},
        "customers": len(customers),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
