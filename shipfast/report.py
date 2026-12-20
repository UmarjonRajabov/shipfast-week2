"""T8: carrier report."""
from __future__ import annotations

import math

import pandas as pd

REPORT_COLUMNS = ["carrier_code", "carrier_name", "shipments", "delivered", "on_time_rate",
                  "avg_transit_hours", "revenue_usd"]


def _missing(v) -> bool:
    if v is None:
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def carrier_report(clean: pd.DataFrame, metrics: pd.DataFrame, carriers: list[dict], get_rate) -> pd.DataFrame:
    """T8. One row per carrier in carriers.json, sorted by carrier_code. get_rate(date, currency) -> float."""
    m = {r["shipment_id"]: r for r in metrics.to_dict("records")} if len(metrics) else {}
    by_carrier: dict[str, list] = {}
    for rec in clean.to_dict("records"):
        if str(rec["status"]).strip().lower() == "cancelled":   # excluded from every column
            continue
        rec = {**rec, **{k: v for k, v in m.get(rec["shipment_id"], {}).items() if k != "shipment_id"}}
        by_carrier.setdefault(str(rec["carrier_code"]).strip().upper(), []).append(rec)

    rows = []
    for c in sorted(carriers, key=lambda c: str(c["code"]).strip().upper()):
        code = str(c["code"]).strip().upper()
        recs = by_carrier.get(code, [])
        delivered = [r for r in recs if not _missing(r.get("delivered_at"))]
        judged = [r for r in recs if not _missing(r.get("on_time"))]
        on_time = sum(1 for r in judged if bool(r["on_time"]))
        hours = [float(r["transit_hours"]) for r in delivered if not _missing(r.get("transit_hours"))]
        revenue = math.fsum(
            float(r["cost"]) / float(get_rate(pd.Timestamp(r["created_at"]).date(), str(r["currency"]).strip().upper()))
            for r in recs)
        rows.append({
            "carrier_code": code,
            "carrier_name": c.get("name"),
            "shipments": len(recs),
            "delivered": len(delivered),
            "on_time_rate": round(on_time / len(judged), 4) if judged else None,
            "avg_transit_hours": round(math.fsum(hours) / len(hours), 2) if hours else None,
            "revenue_usd": round(revenue, 2) if recs else 0.0,
        })

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS)
    for col in ("on_time_rate", "avg_transit_hours"):           # keep None as None, not NaN
        df[col] = pd.Series([r[col] for r in rows], dtype=object)
    return df
