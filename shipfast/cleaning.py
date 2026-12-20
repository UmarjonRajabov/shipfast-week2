"""T4: shipment cleaning."""
from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

from .parsing import normalize_phone, parse_amount, parse_date, parse_datetime, parse_weight  # noqa: F401

CLEAN_COLUMNS = ["shipment_id", "customer_phone", "carrier_code", "origin_city", "dest_city", "created_at",
                 "promised_date", "weight_kg", "cost", "currency", "status", "updated_at"]


def load_reference(data_dir) -> tuple[list[dict], dict]:
    """Given: returns (carriers, cities) from carriers.json and cities.json."""
    d = pathlib.Path(data_dir)
    carriers = json.loads((d / "carriers.json").read_text(encoding="utf-8"))["carriers"]
    cities = json.loads((d / "cities.json").read_text(encoding="utf-8"))
    return carriers, cities


def read_shipments(path) -> pd.DataFrame:
    """Given: every column as a string, empty cells as "" (not NaN)."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")


VALID_STATUSES = {"created", "in_transit", "delivered", "cancelled", "lost"}
REJECT_COLUMNS = ["row", "shipment_id", "reason"]


def normalize_status(value: str) -> str:
    """trim, lower-case, '-' and spaces -> '_', 'canceled' -> 'cancelled' (DATASET.md §1)."""
    s = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    return "cancelled" if s == "canceled" else s


def build_city_lookup(cities: dict) -> dict:
    """Map casefolded canonical name and every casefolded alias -> canonical name."""
    lookup = {}
    for canonical, aliases in cities.items():
        lookup[canonical.strip().casefold()] = canonical
        for alias in aliases:
            lookup[str(alias).strip().casefold()] = canonical
    return lookup


def _try(func, value):
    """Call a parser. Returns (ok, result): ok is False when the parser raised ValueError."""
    try:
        return True, func(value)
    except (ValueError, TypeError, ArithmeticError):
        return False, None


def _validate(r: dict, carrier_codes: set, city_lookup: dict):
    """Check one kept row in the order of TASKS.md. Returns (reason, clean_values)."""
    ok_created, created_at = _try(parse_datetime, r["created_at"])
    ok_promised, promised_date = _try(parse_date, r["promised_date"])
    if not ok_created or created_at is None or not ok_promised:
        return "BAD_DATE", None

    ok, weight = _try(parse_weight, r["weight_kg"])
    if not ok or weight is None or weight <= 0:
        return "BAD_WEIGHT", None

    ok, cost = _try(parse_amount, r["cost"])
    if not ok or cost is None or cost <= 0:
        return "BAD_COST", None

    carrier = str(r["carrier_code"]).strip().upper()
    if carrier not in carrier_codes:
        return "UNKNOWN_CARRIER", None

    origin = city_lookup.get(str(r["origin_city"]).strip().casefold())
    dest = city_lookup.get(str(r["dest_city"]).strip().casefold())
    if origin is None or dest is None:
        return "UNKNOWN_CITY", None

    status = normalize_status(r["status"])
    if status not in VALID_STATUSES:
        return "BAD_STATUS", None

    ok, phone = _try(normalize_phone, r["customer_phone"])   # an invalid phone never rejects a row
    return None, {
        "shipment_id": r["_sid"],
        "customer_phone": phone if ok else None,
        "carrier_code": carrier,
        "origin_city": origin,
        "dest_city": dest,
        "created_at": created_at,
        "promised_date": promised_date,
        "weight_kg": float(weight),
        "cost": cost,
        "currency": str(r["currency"]).strip().upper(),
        "status": status,
        "updated_at": r["_updated"],
    }


def clean_shipments(raw: pd.DataFrame, carriers: list[dict], cities: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """T4. Returns (clean, rejects). See TASKS.md for the exact rules, columns and order."""
    carrier_codes = {str(c["code"]).strip().upper() for c in carriers}
    city_lookup = build_city_lookup(cities)

    df = raw.reset_index(drop=True).copy()
    df["_row"] = range(1, len(df) + 1)                       # n-th data row, counting from 1
    df["_sid"] = df["shipment_id"].astype(str).str.strip()

    rejects = []
    # Step 1: missing id
    missing = df["_sid"] == ""
    for row in df.loc[missing, "_row"]:
        rejects.append({"row": int(row), "shipment_id": "", "reason": "MISSING_ID"})
    df = df.loc[~missing].copy()

    # Step 2: latest version per id; same updated_at -> the later row in the file wins
    df["_updated"] = [dt.datetime.fromisoformat(str(v).strip()) for v in df["updated_at"]]
    df = df.sort_values(["_sid", "_updated", "_row"], kind="mergesort")
    latest = df.drop_duplicates("_sid", keep="last")

    # Step 3: validate the kept row
    clean_rows = []
    for r in latest.to_dict("records"):
        reason, values = _validate(r, carrier_codes, city_lookup)
        if reason:
            rejects.append({"row": int(r["_row"]), "shipment_id": r["_sid"], "reason": reason})
        else:
            clean_rows.append(values)

    clean = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    clean = clean.sort_values("shipment_id", kind="mergesort").reset_index(drop=True)
    clean["promised_date"] = clean["promised_date"].astype(object).where(clean["promised_date"].notna(), None)
    clean["customer_phone"] = clean["customer_phone"].astype(object).where(clean["customer_phone"].notna(), None)

    rej = pd.DataFrame(rejects, columns=REJECT_COLUMNS)
    rej = rej.sort_values("row", kind="mergesort").reset_index(drop=True)
    rej["row"] = rej["row"].astype(int)
    return clean, rej
