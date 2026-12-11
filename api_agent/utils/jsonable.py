"""Convert DuckDB result values into plain JSON-compatible Python values."""

from __future__ import annotations

import base64
import datetime as dt
import math
import uuid
from decimal import Decimal
from typing import Any


def _decimal(value: Decimal) -> float | str | None:
    if not value.is_finite():
        return None
    as_float = float(value)
    # Keep a JSON number when it round-trips exactly; otherwise keep the exact digits.
    return as_float if Decimal(repr(as_float)) == value else str(value)


def _bytes(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return "base64:" + base64.b64encode(value).decode("ascii")


def to_jsonable(value: Any) -> Any:
    """Recursively convert ``value`` so ``json.dumps(..., allow_nan=False)`` accepts it.

    - date/datetime/time -> ISO 8601 string
    - Decimal -> float when exact, else string
    - timedelta, UUID -> string
    - bytes -> UTF-8 text, or ``"base64:..."`` when not valid UTF-8
    - NaN/Infinity -> None (not representable in JSON)
    - tuple/set -> list; dict keys -> str
    """
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, (dt.date, dt.time)):  # datetime is a date subclass
        return value.isoformat()
    if isinstance(value, Decimal):
        return _decimal(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _bytes(bytes(value))
    if isinstance(value, (dt.timedelta, uuid.UUID)):
        return str(value)
    return str(value)
