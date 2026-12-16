"""Offline raw-price execution marks for the next-open stress test.

One unit starts as one original share. On the first quoted ex-date, old
shareholders receive the archived conversion and reinvest cash at that raw
open, without taxes, fees or payment delay. Some cash events are inferred
from vendor adjustments, so this is conditional on the archived action table.
None of the total-return history's placeholder opens are used.
"""
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path

import numpy as np

from v10_live.data import _load_seed
from v12_live.constants import ASSETS


EXTENSION = Path(__file__).with_name("raw_extension.json")
RAW_SHA256 = "1d39225c8a841dd5f0ab3f27cce5e6d97ea10f99e7dfe5187efdfcf2632c105e"


def _extension():
    raw = EXTENSION.read_bytes()
    if sha256(raw).hexdigest() != RAW_SHA256:
        raise ValueError("Raw execution extension checksum mismatch")
    return json.loads(raw)


def _rows(seed, extension, code):
    actions = seed["assets"][code]
    split = {e["date"]: float(e["ratio_exact"]) for e in actions["split_events"]}
    cash = {e["date"]: e["cash_per_old_share"] for e in actions["cash_events"]}
    for date, opening, close, _ in seed["raw"][code]:
        yield date, opening, close, split.get(date, 1.), cash.get(date, 0.)
    yield from extension["assets"][code]


def _marks(rows):
    """Use the previous own quote for both anchors, including after gaps."""
    shares = signal_close = 1.
    previous = previous_close = None
    for date, opening, close, split, cash in rows:
        if (not all(map(isfinite, (opening, close, split, cash)))
                or min(opening, close, split) <= 0 or cash < 0
                or (previous is not None and date <= previous)):
            raise ValueError("Invalid raw prices, action or date on " + date)
        # The open includes entitlements earned by yesterday's units. A
        # purchase at this mark receives just the raw open-to-close return.
        shares *= split + cash / opening
        open_mark = shares * opening
        comparable = np.nan
        if previous_close is not None:
            comparable = signal_close * (split * opening + cash) / previous_close
            # Reconstruct the separate close-reinvestment index for tomorrow.
            signal_close *= (split * close + cash) / previous_close
        yield date, open_mark, shares * close, comparable
        previous, previous_close = date, close


def prices(meta):
    """Return execution opens, closes, and opens in signal TR units.

    All three matrices follow meta's date and asset axes. Absent quotes and
    out-of-universe cells stay NaN. The first own quote has no previous close,
    so a signal-comparable open is undefined only there among observed bars.
    """
    seed, extension = _load_seed(), _extension()
    dates, assets = meta["dates"], meta["assets"]
    if (seed["manifest_hash"] != extension["seed_sha256"]
            or meta.get("completed_cache_sha256", extension["cache_sha256"]) != extension["cache_sha256"]
            or meta.get("provisional_date") or dates[-1] > extension["end"]
            or list(dates) != sorted(set(dates)) or len(set(assets)) != len(assets)):
        raise ValueError("Incompatible execution and signal snapshots")
    positions = {date: i for i, date in enumerate(dates)}
    marks = np.full((3, len(dates), len(assets)), np.nan)
    for j, code in enumerate(assets):
        if code not in ASSETS:
            continue
        for date, opening, close, comparable in _marks(_rows(seed, extension, code)):
            if date in positions:
                marks[:, positions[date], j] = opening, close, comparable
            if date >= dates[-1]:
                break
    return tuple(marks)
