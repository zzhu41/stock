"""Pinned close-only V13 inputs and trailing features on each ETF's own quotes.

Distances, changes and drawdowns are fractions. Ranks compare the observation
with the previous 250 defined observations, ties at midrank. Insufficient
history stays NaN. vol20 retains the original prior max(20,60) decision risk.
No provisional marks, OHLC placeholders, account files or network calls.
"""
import hashlib
import json

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from v13 import data as base


END = "2026-12-14"
# Final completed total-return index and split-normalized volume, independently
# checked against the next day's completed cache. The earlier V13 snapshot at
# 14:50 is intentionally excluded. Source SHA-256 for provenance only.
CACHE_SHA256 = "e42802d48658246dd5d01a0ac7a77c8c98f2edda6bb55fc26a053ad218712c85"
LAST_CLOSE = {
    "159915": (2.9360100376411404, 32887245.0),
    "588080": (0.9508336266887846, 45013124.0),
    "510300": (1.9783569064849822, 8773676.0),
    "510500": (2.301811704383122, 4664920.0),
    "563300": (1.2160243407707902, 4817404.0),
    "512400": (1.3659628060808646, 2369166.0),
    "512890": (2.494516450648073, 6608729.0),
    "513100": (10.491474423269834, 864346.0),
    "513120": (1.3032873806998906, 29165566.0),
    "518880": (2.884234577303882, 3936410.0),
    "511880": (1.3887292042850614, 2402911.0),
}
FIELDS = ("ma5", "ma20", "ma500", "pct250", "pct500", "dd5", "dd20", "dd60",
          "bounce20", "bounce60", "rsi14", "volume_pct", "vol5", "er5",
          "slope250", "breadth20")


def _rolling(x, n, op):
    """A full trailing window including x[t]; no padding observations."""
    y = np.full(len(x), np.nan)
    if len(x) >= n:
        y[n-1:] = op(sliding_window_view(x, n), axis=1)
    return y


def _rank(x):
    def midrank(window, axis):
        prior, current = window[:, :-1], window[:, -1:]
        counts = (prior < current).sum(axis=axis) + .5 * (prior == current).sum(axis=axis)
        return np.where(np.isfinite(window).all(axis=axis), counts / 250., np.nan)
    return _rolling(x, 251, midrank)


def _own(prices, volume):
    """Each input row is a real quote; pre-benchmark seed quotes also count."""
    diff = np.diff(prices, prepend=np.nan)
    moving = {n: _rolling(prices, n, np.mean) for n in (5, 20, 250, 500)}
    result = {"ma%d" % n: prices / moving[n] - 1 for n in (5, 20, 500)}
    for n in (250, 500):
        result["pct%d" % n] = _rank(prices / moving[n] - 1)
    for n in (5, 20, 60):
        result["dd%d" % n] = prices / _rolling(prices, n, np.max) - 1
    for n in (20, 60):
        result["bounce%d" % n] = prices / _rolling(prices, n, np.min) - 1

    # Simple 14-change RSI, 50 on a flat path. Signed five-change efficiency
    # uses the same total-return index, 0 on a flat path.
    up = _rolling(np.maximum(diff, 0.), 14, np.sum)
    travel = _rolling(np.abs(diff), 14, np.sum)
    result["rsi14"] = np.divide(up, travel, out=np.full_like(up, .5), where=travel != 0) * 100.
    travel = _rolling(np.abs(diff), 5, np.sum)
    result["er5"] = np.divide(_rolling(diff, 5, np.sum), travel,
                              out=np.zeros_like(travel), where=travel != 0)
    result["vol5"] = _rolling(np.r_[np.nan, diff[1:] / prices[:-1]], 5, np.std)
    result["slope250"] = np.full(len(prices), np.nan)
    result["slope250"][60:] = moving[250][60:] / moving[250][:-60] - 1

    # Normalize by the 20 actual quotes strictly before each observation.
    trailing = _rolling(volume, 20, np.mean)
    ratio = np.full(len(prices), np.nan)
    np.divide(volume[1:], trailing[:-1], out=ratio[1:], where=trailing[:-1] > 0)
    result["volume_pct"] = _rank(ratio)
    return result


def _add_features(arrays, meta, config, seed, bars):
    names = meta["feature_names"]
    reused = set(names).intersection(FIELDS)
    if reused != {"dd20", "dd60"}:
        raise ValueError("Unexpected overlap with frozen feature names")
    new = [f for f in FIELDS if f not in reused]
    original = arrays["features"]
    cube = np.concatenate((original, np.full((*original.shape[:2], len(new)), np.nan)), axis=2)
    names.extend(new)
    positions = {d: i for i, d in enumerate(meta["dates"])}
    for code in base.ASSETS:
        j = meta["assets"].index(code)
        rows = [(r[0], r[2], r[3]) for r in seed["tr"][code]] + bars[code]
        prices = np.array([r[1] for r in rows])
        volume = np.array([r[2] for r in rows])
        own = np.array([k for k, r in enumerate(rows) if r[0] in positions])
        days = np.array([positions[rows[k][0]] for k in own])
        if not np.array_equal(cube[days, j, names.index("close")], prices[own]):
            raise ValueError("Inconsistent close history for " + code)
        for field, values in _own(prices, volume).items():
            col = names.index(field)
            if field in reused:
                frozen = days < meta["frozen_observations"]
                if not np.array_equal(cube[days[frozen], j, col], values[own[frozen]], equal_nan=True):
                    raise ValueError("Frozen drawdown mismatch for " + code)
                cube[days[~frozen], j, col] = values[own[~frozen]]
            else:
                cube[days, j, col] = values[own]
    # Missing quotes and immature funds are absent from today's denominator.
    stocks = [meta["assets"].index(c) for c in config["stock_pool"]]
    ma20 = cube[:, stocks, names.index("ma20")]
    valid = (cube[:, stocks, names.index("valid")] > .5) & np.isfinite(ma20)
    count = valid.sum(axis=1)
    breadth = np.divide(((ma20 > 0) & valid).sum(axis=1), count,
                        out=np.full(len(count), np.nan), where=count > 0)
    cube[:, :, names.index("breadth20")] = breadth[:, None]
    arrays["features"] = cube
    meta.update(shape=list(cube.shape), dynamic_feature_names=list(FIELDS))
    meta["extension_feature_names"].extend(FIELDS)


def load():
    """Return arrays, metadata, and V12-R2 config for DatedValues and V13."""
    arrays, meta, config, sources = base._archive_inputs()
    seed = base._load_seed()
    raw = base.MARKET.read_bytes()
    if hashlib.sha256(raw).hexdigest() != base.MARKET_SHA256:
        raise ValueError("V13 market snapshot checksum mismatch")
    bars = json.loads(raw)["bars"]
    for code in base.ASSETS:
        if bars[code][-1][0] != "2026-12-11":
            raise ValueError("Unexpected V13 market boundary")
        bars[code].append([END, *LAST_CLOSE[code]])
    base._extend(arrays, meta, seed, {"bars": bars}, include_snapshot=False)
    _add_features(arrays, meta, config, seed, bars)
    sources["v10_h_close/corrected_manifest.json"] = seed["manifest_hash"]
    sources["v13/extension.json"] = base.MARKET_SHA256
    meta.update(source_sha256=sources, local=False, completed_cache_sha256=CACHE_SHA256)
    return arrays, meta, config
