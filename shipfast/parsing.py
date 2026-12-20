"""T1–T3: parsing helpers. Rules: TASKS.md and DATASET.md."""
from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

# Tashkent is UTC+5 all year (no daylight saving).
TASHKENT = dt.timezone(dt.timedelta(hours=5))

# ---------------------------------------------------------------------------- money
_EMPTY_TOKENS = {"", "-", "n/a", "na", "null", "none"}
_WS = re.compile(r"[\s\u00a0\u202f\u2009]+")
_CURRENCY_TOKENS = re.compile(r"so'm|som|uzs|usd|kzt", re.IGNORECASE)
_GROUPED = re.compile(r"[0-9]{1,3}(?:[.,][0-9]{3})+")   # 1,250,000 / 1.250
_TWO_PLACES = Decimal("0.01")


def _is_empty(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip().casefold() in _EMPTY_TOKENS)


def _check_grouping(int_part: str, sep: str) -> str:
    """'1,250,000' -> '1250000'; ValueError if the groups are wrong (first 1–3 digits, then exactly 3)."""
    if not _GROUPED.fullmatch(int_part) or any(ch not in "0123456789" + sep for ch in int_part):
        raise ValueError(f"bad thousands grouping: {int_part!r}")
    return int_part.replace(sep, "")


def _two_decimals(d: Decimal) -> Decimal:
    if d != d.quantize(_TWO_PLACES):           # more than 2 significant decimals
        raise ValueError(f"more than 2 decimals: {d}")
    return d.quantize(_TWO_PLACES)


def parse_amount(value) -> Decimal | None:
    """T1. A money string (or int/Decimal) -> Decimal with exactly 2 decimals, None if empty, ValueError if invalid."""
    if isinstance(value, bool):
        raise ValueError("bool is not an amount")
    if isinstance(value, int):
        return Decimal(value).quantize(_TWO_PLACES)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"not a finite amount: {value}")
        return _two_decimals(value)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"unsupported type: {type(value).__name__}")
    if _is_empty(value):
        return None

    s = _WS.sub("", value)
    s = s.replace("$", "")
    s = _CURRENCY_TOKENS.sub("", s)
    if not s:
        raise ValueError(f"no number in {value!r}")

    sign = ""
    if s.startswith("-"):
        sign, s = "-", s[1:]
    if not s or not re.fullmatch(r"[0-9.,]+", s) or not s[0].isdigit() or not s[-1].isdigit():
        raise ValueError(f"not an amount: {value!r}")

    has_dot, has_comma = "." in s, "," in s
    if has_dot and has_comma:
        dec_sep = "." if s.rfind(".") > s.rfind(",") else ","
        thou_sep = "," if dec_sep == "." else "."
        if s.count(dec_sep) != 1:
            raise ValueError(f"decimal separator twice: {value!r}")
        int_part, frac = s.split(dec_sep)
        if not 1 <= len(frac) <= 2:
            raise ValueError(f"bad decimals: {value!r}")
        int_part = _check_grouping(int_part, thou_sep)
        number = f"{int_part}.{frac}"
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        parts = s.split(sep)
        if len(parts) == 2 and 1 <= len(parts[1]) <= 2:
            number = f"{parts[0]}.{parts[1]}"               # decimal separator
        elif len(parts) > 2 or len(parts[1]) == 3:
            number = _check_grouping(s, sep)                # thousands separator
        else:
            raise ValueError(f"ambiguous separator: {value!r}")
    else:
        number = s

    try:
        d = Decimal(sign + number)
    except InvalidOperation as e:
        raise ValueError(f"not an amount: {value!r}") from e
    return d.quantize(_TWO_PLACES)


# ---------------------------------------------------------------------------- datetimes
_TIME = r"(?P<H>[0-9]{2}):(?P<M>[0-9]{2})(?::(?P<S>[0-9]{2}))?"
_ISO_DT = re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})[ Tt]" + _TIME
                     + r"(?P<frac>\.[0-9]{1,6})?\s*(?P<tz>[Zz]|[+-][0-9]{2}:?[0-9]{2})?")
_DMY_DT = re.compile(r"(?P<d>[0-9]{2})\.(?P<m>[0-9]{2})\.(?P<y>[0-9]{4})[ T]" + _TIME)
_MDY_DT = re.compile(r"(?P<m>[0-9]{2})/(?P<d>[0-9]{2})/(?P<y>[0-9]{4})[ T]" + _TIME)
_EPOCH = re.compile(r"[0-9]{9,11}")


def _to_tashkent_naive(t: dt.datetime) -> dt.datetime:
    if t.tzinfo is None:
        return t
    return t.astimezone(TASHKENT).replace(tzinfo=None)


def _tz_from(text: str) -> dt.timezone:
    if text in ("Z", "z"):
        return dt.timezone.utc
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    hours, minutes = int(digits[:2]), int(digits[2:])
    if hours > 23 or minutes > 59:
        raise ValueError(f"bad offset: {text}")
    return dt.timezone(sign * dt.timedelta(hours=hours, minutes=minutes))


def parse_datetime(value) -> dt.datetime | None:
    """T2. Any supported timestamp -> NAIVE datetime in Tashkent local time (UTC+5). None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return _to_tashkent_naive(value)
    if not isinstance(value, str):
        raise ValueError(f"unsupported type: {type(value).__name__}")
    s = value.strip()
    if not s:
        return None

    if _EPOCH.fullmatch(s):
        return dt.datetime.fromtimestamp(int(s), dt.timezone.utc).astimezone(TASHKENT).replace(tzinfo=None)

    m = _ISO_DT.fullmatch(s) or _DMY_DT.fullmatch(s) or _MDY_DT.fullmatch(s)
    if not m:
        raise ValueError(f"unsupported datetime: {value!r}")
    g = m.groupdict()
    micro = int((g.get("frac") or ".0")[1:].ljust(6, "0"))
    t = dt.datetime(int(g["y"]), int(g["m"]), int(g["d"]), int(g["H"]), int(g["M"]),
                    int(g["S"] or 0), micro)                   # impossible dates raise ValueError
    if g.get("tz"):
        t = t.replace(tzinfo=_tz_from(g["tz"]))
    return _to_tashkent_naive(t)


_ISO_D = re.compile(r"(?P<y>[0-9]{4})-(?P<m>[0-9]{2})-(?P<d>[0-9]{2})")
_DMY_D = re.compile(r"(?P<d>[0-9]{2})\.(?P<m>[0-9]{2})\.(?P<y>[0-9]{4})")
_MDY_D = re.compile(r"(?P<m>[0-9]{2})/(?P<d>[0-9]{2})/(?P<y>[0-9]{4})")


def parse_date(value) -> dt.date | None:
    """T2. YYYY-MM-DD, DD.MM.YYYY or MM/DD/YYYY -> date. None if empty."""
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        raise ValueError("expected a date, got a datetime")
    if isinstance(value, dt.date):
        return value
    if not isinstance(value, str):
        raise ValueError(f"unsupported type: {type(value).__name__}")
    s = value.strip()
    if not s:
        return None
    m = _ISO_D.fullmatch(s) or _DMY_D.fullmatch(s) or _MDY_D.fullmatch(s)
    if not m:
        raise ValueError(f"unsupported date: {value!r}")
    return dt.date(int(m["y"]), int(m["m"]), int(m["d"]))


# ---------------------------------------------------------------------------- weight, phone
_WEIGHT = re.compile(r"(?P<num>[0-9]+(?:[.,][0-9]+)?)\s*(?P<unit>kg|g)?", re.IGNORECASE)


def parse_weight(value) -> float | None:
    """T3. '1.5', '1,5', '2.25 kg', '1500g' -> kilograms rounded to 3 decimals. None if empty."""
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("bool is not a weight")
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 3)
    if not isinstance(value, str):
        raise ValueError(f"unsupported type: {type(value).__name__}")
    s = value.strip()
    if not s:
        return None
    m = _WEIGHT.fullmatch(s)
    if not m:
        raise ValueError(f"not a weight: {value!r}")
    kg = Decimal(m["num"].replace(",", "."))
    if (m["unit"] or "kg").lower() == "g":
        kg = kg / 1000
    return round(float(kg), 3)


def normalize_phone(value) -> str | None:
    """T3. Any Uzbek phone spelling -> '+998XXXXXXXXX', or None if it isn't a valid Uzbek number."""
    if value is None:
        return None
    digits = re.sub(r"[^0-9]", "", str(value))
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if len(digits) == 9:
        return "+998" + digits
    if len(digits) == 10 and digits.startswith("8"):
        return "+998" + digits[-9:]
    return None
