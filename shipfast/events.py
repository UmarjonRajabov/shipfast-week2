"""T5–T6: tracking events and delivery metrics."""
from __future__ import annotations

import datetime as dt
import json
import pathlib

import pandas as pd

TASHKENT = dt.timezone(dt.timedelta(hours=5))
EVENT_FIELDS = ["event_id", "shipment_id", "type", "ts"]
METRIC_COLUMNS = ["shipment_id", "delivered_at", "transit_hours", "on_time"]


def parse_event_ts(value) -> dt.datetime:
    """ISO timestamp with Z / +05:00 / +03:00 -> naive Tashkent datetime. Raises ValueError if unparsable."""
    if not isinstance(value, str):
        raise ValueError("ts must be a string")
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    ts = dt.datetime.fromisoformat(s)
    if ts.tzinfo is None:            # no offset: already Tashkent local time
        return ts
    return ts.astimezone(TASHKENT).replace(tzinfo=None)


def _parse_line(line: str):
    """Returns the event dict, or None if the line is a bad line (DATASET.md §3)."""
    try:
        obj = json.loads(line)
    except (json.JSONDecodeError, ValueError):
        return None
    if not isinstance(obj, dict):
        return None
    for field in EVENT_FIELDS:
        v = obj.get(field)
        if v is None or (isinstance(v, str) and v.strip() == ""):
            return None
    try:
        ts = parse_event_ts(obj["ts"])
    except (ValueError, TypeError):
        return None
    return {"event_id": str(obj["event_id"]), "shipment_id": str(obj["shipment_id"]),
            "type": str(obj["type"]), "ts": ts}


def read_events(folder) -> tuple[pd.DataFrame, dict]:
    """T5. Read every *.jsonl file in folder -> (events DataFrame, stats dict)."""
    files = sorted((p for p in pathlib.Path(folder).iterdir() if p.is_file() and p.suffix == ".jsonl"),
                   key=lambda p: p.name)
    stats = {"files": len(files), "lines": 0, "bad_lines": 0, "duplicates": 0, "events": 0}
    seen = set()
    rows = []
    for path in files:                                   # file-name order
        for raw_line in path.read_bytes().splitlines():  # top to bottom
            try:
                line = raw_line.decode("utf-8")
            except UnicodeDecodeError:
                line = None
            if line is not None and line.strip() == "":
                continue                                 # blank lines are skipped, not counted
            stats["lines"] += 1
            event = _parse_line(line) if line is not None else None
            if event is None:
                stats["bad_lines"] += 1
                continue
            if event["event_id"] in seen:                # keep the first occurrence
                stats["duplicates"] += 1
                continue
            seen.add(event["event_id"])
            rows.append(event)

    events = pd.DataFrame(rows, columns=EVENT_FIELDS)
    events = events.sort_values(["ts", "event_id"], kind="mergesort").reset_index(drop=True)
    stats["events"] = len(events)
    return events, stats


def _none_if_missing(v):
    return None if v is None or (not isinstance(v, (str, bool)) and pd.isna(v)) else v


def delivery_metrics(clean: pd.DataFrame, events: pd.DataFrame) -> pd.DataFrame:
    """T6. One row per clean shipment: shipment_id, delivered_at, transit_hours, on_time."""
    # earliest 'delivered' event per shipment that is not before created_at
    created = clean[["shipment_id", "created_at"]].copy()
    created["created_at"] = pd.to_datetime(created["created_at"])
    delivered = events.loc[events["type"] == "delivered", ["shipment_id", "ts"]].copy()
    delivered["ts"] = pd.to_datetime(delivered["ts"])
    joined = delivered.merge(created, on="shipment_id", how="inner")
    joined = joined.loc[joined["ts"] >= joined["created_at"]]
    first_delivery = joined.groupby("shipment_id")["ts"].min().to_dict()

    rows = []
    for r in clean.sort_values("shipment_id", kind="mergesort").to_dict("records"):
        delivered_at = first_delivery.get(r["shipment_id"])
        if r["status"] == "cancelled":                   # cancelled: never delivered
            delivered_at = None
        created_at = pd.Timestamp(r["created_at"]).to_pydatetime()
        promised = _none_if_missing(r.get("promised_date"))
        if delivered_at is not None:
            delivered_at = pd.Timestamp(delivered_at).to_pydatetime()
            transit = round((delivered_at - created_at).total_seconds() / 3600, 2)
        else:
            transit = None
        if delivered_at is not None and promised is not None:
            if isinstance(promised, dt.datetime):
                promised = promised.date()
            on_time = bool(delivered_at.date() <= promised)
        else:
            on_time = None
        rows.append({"shipment_id": r["shipment_id"], "delivered_at": delivered_at,
                     "transit_hours": transit, "on_time": on_time})

    out = pd.DataFrame(rows, columns=METRIC_COLUMNS).astype(object)
    return out.where(out.notna(), None).reset_index(drop=True)
