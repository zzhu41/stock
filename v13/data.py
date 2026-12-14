"""V12-R2 market inputs, extended offline on the same total-return basis.

The original 24-asset axis preserves archived holding IDs. Only ASSETS (11)
are in scope. The vol20 decision field is *already* prior max(VOL20,VOL60).
All other extension fields outside EXTENSION_FIELDS are unavailable (NaN).
The final intraday snapshot is opt-in, never labelled a completed close.
"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from research.v12_iteration_20261117.data_bundle import (
    EXTENSION_FIELDS, FROZEN_END, INVALID_SCORE, _archive_inputs, _check_archived_paths,
)
from v10_live.data import CACHE_DIR, _load_seed, _read_state
from v12_live.constants import ASSETS, BENCHMARK, CANDIDATE_ID
from v12_live.policy import latest_features

MARKET = Path(__file__).with_name("extension.json")
MARKET_SHA256 = "5504fd38fc56addc59596d8765f73eb3930290d46afa36de7d67fcb3c9fe989f"


def _local_market(seed, include_snapshot):
    """Only market data leave this function. Never read an account for closes."""
    completed = _read_state(CACHE_DIR / "completed.json", seed)
    if not completed["calendar"]:
        raise ValueError("No completed local extension")
    # Each bar stores date, total-return index and split-normalized volume.
    bars = {c: [[r[0], r[2], r[3]] for r in completed["assets"][c]["tr"]] for c in ASSETS}
    market = dict(bars=bars)
    if include_snapshot:
        from signal_store import PRIMARY_ACCOUNT, load_journal, primary_target
        journal = load_journal()
        if not journal or not primary_target(journal):
            raise ValueError("No committed V12-R2 observation")
        record = journal["account_states"][PRIMARY_ACCOUNT]
        day = journal["date"]
        decision, info = record["last_decision"], record["data_metadata"]
        if (decision["candidate_id"] != CANDIDATE_ID or decision["signal_date"] != day
                or info["provisional_date"] != day or info["completed_through"] != completed["last_completed"]
                or day <= completed["last_completed"]):
            raise ValueError("Snapshot does not follow the completed series")
        values = decision["diagnostics"]["indicators"]
        # Keep the cumulative intraday ratio, never estimate full-day volume.
        market["snapshot"] = dict(date=day, times={c: info["quote_timestamps"][c] for c in ASSETS},
                                  quotes={c: [values[c]["close"], values[c]["volume_ratio"]] for c in ASSETS})
    return market


def _extend(arrays, meta, seed, market, include_snapshot):
    bars = market["bars"]
    dates = [r[0] for r in bars[BENCHMARK]]
    if (seed["end"] != FROZEN_END or meta["dates"][-1] != FROZEN_END or not dates
            or dates != sorted(set(dates)) or dates[0] <= FROZEN_END or set(bars) != set(ASSETS)):
        raise ValueError("Invalid extension boundary, calendar or universe")
    completed = dates[-1]
    snapshot = market["snapshot"] if include_snapshot else None
    if snapshot:
        if snapshot["date"] <= completed or set(snapshot["quotes"]) != set(ASSETS):
            raise ValueError("Invalid intraday date or universe")
        dates.append(snapshot["date"])

    positions = {date: i for i, date in enumerate(dates)}
    columns = [meta["feature_names"].index(name) for name in EXTENSION_FIELDS]
    extra = np.full((len(dates), len(meta["assets"]), len(meta["feature_names"])), np.nan)
    extra[:, :, meta["feature_names"].index("valid")] = 0.
    scores = np.full((1, len(dates), len(meta["assets"])), INVALID_SCORE)
    missing = []
    for code in ASSETS:
        ai = meta["assets"].index(code)
        rows = [(r[0], r[2], r[3]) for r in seed["tr"][code]]
        if snapshot:
            if not snapshot["times"][code].startswith(snapshot["date"] + " "):
                raise ValueError("Snapshot timestamp mismatch for " + code)
            price, ratio = snapshot["quotes"][code]
            # latest_features uses today's volume only in volume_ratio,
            # which is taken directly from the committed observation below.
            tail = bars[code] + [[snapshot["date"], price, 0.]]
        else:
            tail = bars[code]
        for day, close, volume in tail:
            if (day not in positions or day <= rows[-1][0] or not math.isfinite(close)
                    or close <= 0 or not math.isfinite(volume) or volume < 0):
                raise ValueError("Invalid extension row for " + code)
            rows.append((day, close, volume))
            values = latest_features(rows, day, code)
            if snapshot and day == snapshot["date"]:
                if not math.isfinite(ratio) or ratio < 0:
                    raise ValueError("Invalid intraday volume ratio for " + code)
                values["volume_ratio"] = ratio
            i = positions[day]
            extra[i, ai, columns] = [values[name] for name in EXTENSION_FIELDS]
            if values["valid"] > .5:
                scores[0, i, ai] = values["score"]
        observed = {r[0] for r in tail}
        missing.extend(dict(date=d, asset=code) for d in dates if d not in observed)

    arrays["features"] = np.concatenate((arrays["features"], extra))
    arrays["scores"] = np.concatenate((arrays["scores"], scores), axis=1)
    orders = np.argsort(-scores, axis=2, kind="stable").astype(np.int32)
    arrays["orders"] = np.concatenate((arrays["orders"], orders), axis=1)
    # Both models disable QVIX. No synthetic live fear observations are used.
    arrays["fear"] = np.concatenate((arrays["fear"], np.zeros(len(dates), dtype=np.int32)))
    arrays["years"] = np.concatenate((arrays["years"], np.array([int(d[:4]) for d in dates], dtype=np.int32)))
    meta.update(dates=meta["dates"] + dates, shape=list(arrays["features"].shape),
                frozen_end=FROZEN_END, frozen_observations=len(meta["dates"]),
                extension_start=dates[0], extension_observations=len(dates),
                completed_through=completed,
                provisional_date=snapshot["date"] if snapshot else None,
                quote_timestamps=snapshot["times"] if snapshot else {},
                extension_assets=list(ASSETS), extension_feature_names=list(EXTENSION_FIELDS),
                r2_score_specs=[spec for spec in meta["r2_score_specs"] if spec["name"] in meta["score_names"]],
                missing_extension_quotes=missing, risk_view_applied=True,
                risk_context_applied="prior_max20_60", candidate_id=CANDIDATE_ID)


def load_dataset(include_snapshot=False, local=False):
    """Return arrays, metadata and baseline config compatible with run_reference.

    Default to the pinned market-only input. local=True uses a read-only
    snapshot of the local completed cache. Both modes exclude intraday marks
    unless include_snapshot=True. No network or account writes.
    """
    arrays, meta, config, sources = _archive_inputs()
    seed = _load_seed()
    sources["v10_h_close/corrected_manifest.json"] = seed["manifest_hash"]
    if local:
        market = _local_market(seed, include_snapshot)
    else:
        raw = MARKET.read_bytes()
        if hashlib.sha256(raw).hexdigest() != MARKET_SHA256:
            raise ValueError("V13 market snapshot checksum mismatch")
        market = json.loads(raw)
        sources["v13/extension.json"] = MARKET_SHA256
    _extend(arrays, meta, seed, market, include_snapshot)
    meta.update(source_sha256=sources, local=local)
    return arrays, meta, config


if __name__ == "__main__":
    data, metadata, baseline = load_dataset(include_snapshot=True)
    report = {key: metadata[key] for key in ("frozen_end", "completed_through", "provisional_date",
                                            "quote_timestamps", "missing_extension_quotes")}
    report["frozen_reproduction"] = _check_archived_paths(data, metadata, baseline)
    print(json.dumps(report, indent=2))
