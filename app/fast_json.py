"""JSON answers without FastAPI's jsonable_encoder (owner, 23 Dec 2026: "charts turant open hojaye", "market open ho tab koi latency nhi aani
chahiye"). The app's trading decisions and its web answers share ONE event loop, so every millisecond an answer spends in Python is a
millisecond a live price or a decision waits.

A dict returned by an endpoint is turned into JSON in two steps: jsonable_encoder walks every value in Python, then json.dumps writes the
text. For a Top Bottom snapshot (250 daily candles) the walk took 19 ms, for every 2-second poll of every open page; json.dumps of the same
dict wrote the same bytes in 2.5 ms. `dumps` writes exactly what JSONResponse writes (same options); a value json cannot write itself (a
datetime, a set, a pydantic model, a numpy number) is converted as jsonable_encoder converts it, and if the fast way still fails (a dict
with datetime keys, say) jsonable_encoder itself is used, so every answer that worked before still works, byte for byte.

`cached`: an object served many times between its rebuilds is written once. Only for objects that are REPLACED, never edited, when they
change (an engine snapshot: engine.refresh_one builds a new dict at every evaluation)."""
from __future__ import annotations

import dataclasses
import datetime as dt
import decimal
import enum
import json
import pathlib
import uuid

from fastapi.encoders import jsonable_encoder
from starlette.responses import Response

_OPTS = {"ensure_ascii": False, "allow_nan": False, "indent": None, "separators": (",", ":")}      # starlette JSONResponse.render


def _default(o):
    if isinstance(o, (dt.datetime, dt.date, dt.time)):
        return o.isoformat()
    if isinstance(o, dt.timedelta):
        return o.total_seconds()
    if isinstance(o, decimal.Decimal):
        return int(o) if o.as_tuple().exponent >= 0 else float(o)
    if isinstance(o, enum.Enum):
        return o.value
    if isinstance(o, (set, frozenset)):
        return list(o)
    if isinstance(o, (pathlib.PurePath, uuid.UUID)):
        return str(o)
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return dataclasses.asdict(o)
    if hasattr(o, "model_dump"):
        return o.model_dump(mode="json", by_alias=True)          # as jsonable_encoder
    if hasattr(o, "dtype") and hasattr(o, "tolist"):              # a numpy number or array
        return o.tolist()
    raise TypeError(f"{type(o).__name__} is not JSON serializable")


def dumps(obj) -> bytes:
    """The bytes JSONResponse(obj) would send."""
    try:
        return json.dumps(obj, default=_default, **_OPTS).encode("utf-8")
    except (TypeError, ValueError):
        return json.dumps(jsonable_encoder(obj), **_OPTS).encode("utf-8")      # as before (a NaN still fails here, as it did)


def response(obj, status_code: int = 200) -> Response:
    return Response(dumps(obj), status_code=status_code, media_type="application/json")


_CACHE: dict[str, tuple[object, bytes]] = {}


def cached(key: str, obj) -> bytes:
    """dumps(obj), written once per object: the cache holds the object itself, so a new object (even one at the same address) is written anew."""
    hit = _CACHE.get(key)
    if hit is not None and hit[0] is obj:
        return hit[1]
    body = dumps(obj)
    if len(_CACHE) > 2000:
        _CACHE.clear()
    _CACHE[key] = (obj, body)
    return body


def cached_response(key: str, obj) -> Response:
    return Response(cached(key, obj), media_type="application/json")
