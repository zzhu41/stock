"""Paired circular block bootstrap for an already computed strategy family.

All simple daily returns must refer to the same ordered dates and scenario.
Positive CAGR difference and MDD improvement favour the chosen strategy.
The joint test covers this family only. The percentile intervals condition
on the chosen name, with no model refitting or correction for selection.
"""

import numpy as np


BASELINE = "B0T0"
SEED = 20261216
REPEATS = 2000
YEAR = 244


def _metrics(pair):
    """Log returns of baseline and chosen, optionally with a batch axis."""
    path = np.cumsum(pair, axis=-1)
    peak = np.maximum.accumulate(path, axis=-1)
    np.maximum(peak, 0., out=peak)  # Include the starting wealth of one.
    drawdown = -np.expm1((path - peak).min(axis=-1))
    cagr = np.expm1(path[..., -1] * (YEAR / pair.shape[-1]))
    return cagr, drawdown


def _observed(pair):
    cagr, dd = _metrics(pair)
    return dict(cagr_diff=float(cagr[1] - cagr[0]),
                mdd_improvement=float(dd[0] - dd[1]),
                relative_return=float(np.expm1((pair[1] - pair[0]).sum())))


def _concentration(pair, dates):
    # Neutralise relative performance on up to two positive days without
    # removing dates, altering the denominator or replaying trades.
    delta = pair[1] - pair[0]
    best = np.argsort(-delta, kind="stable")[:2]
    best = best[delta[best] > 0]
    days = [dict(date=dates[i], log_excess=float(delta[i]),
                 relative_return=float(np.expm1(delta[i]))) for i in best]
    gain = delta[best].sum()
    positive, net = delta[delta > 0].sum(), delta.sum()
    trimmed = pair.copy()
    trimmed[1, best] = trimmed[0, best]
    return dict(best_days=days,
                share_positive_log_excess=float(gain / positive) if positive > 0 else None,
                share_net_log_excess=float(gain / net) if net > 0 else None,
                without_best_two=_observed(trimmed))


def _bootstrap(centered, pair, observed_max, length):
    """Synchronise block starts across the family and both paired statistics."""
    n = pair.shape[-1]
    if n <= length:
        # One rotation of a full path cannot estimate mean uncertainty.
        return dict(repeats=0, white_p=None, cagr_diff_ci95=None,
                    mdd_improvement_ci95=None, reason="sample_not_longer_than_block")
    rng = np.random.default_rng(SEED + length)
    blocks = (n + length - 1) // length
    last = n - (blocks - 1) * length
    # The family test only needs sums. Pooling full family paths for each
    # replicate would materialise 72 x 2000 x n daily observations.
    wrapped = np.concatenate((centered, centered[:, :length-1]), axis=1)
    prefix = np.pad(wrapped.cumsum(axis=1), ((0, 0), (1, 0)))
    full = prefix[:, length:length+n] - prefix[:, :n]
    tail = prefix[:, last:last+n] - prefix[:, :n]

    exceedances = 0
    estimates = np.empty((2, REPEATS))
    for lo in range(0, REPEATS, 32):
        hi = min(REPEATS, lo + 32)
        starts = rng.integers(n, size=(hi-lo, blocks))
        totals = full[:, starts[:, :-1]].sum(axis=-1) + tail[:, starts[:, -1]]
        exceedances += int((totals.max(axis=0) / n >= observed_max).sum())
        # Preserve each concatenated path's order for peak-to-trough loss.
        idx = (starts[:, :, None] + np.arange(length)).reshape(hi-lo, -1)[:, :n] % n
        cagr, dd = _metrics(pair[:, idx])
        estimates[0, lo:hi] = cagr[1] - cagr[0]
        estimates[1, lo:hi] = dd[0] - dd[1]

    bounds = np.quantile(estimates, [.025, .975], axis=1)
    return dict(repeats=REPEATS, seed=SEED + length, blocks_per_path=blocks,
                white_p=(1 + exceedances) / (REPEATS + 1),
                cagr_diff_ci95=bounds[:, 0].tolist(),
                mdd_improvement_ci95=bounds[:, 1].tolist())


def assess(returns, names, dates, chosen):
    """Return JSON-ready diagnostics for a strategy x day array of simple returns.

    White-style one-sided maximum over daily mean log returns relative to
    B0T0, including its zero row. Each bootstrap comparison is centred at
    zero under the joint null of no outperformance. The paired intervals
    instead use uncentred log returns. All outputs are fractions.
    """
    names = list(names)
    dates = list(map(str, dates))
    r = np.asarray(returns, dtype=float)
    if (not dates or r.shape != (len(names), len(dates))
            or len(set(names)) != len(names) or BASELINE not in names or chosen not in names
            or any(a >= b for a, b in zip(dates, dates[1:]))):
        raise ValueError("Expected distinct strategy names, B0T0, chosen and aligned increasing dates")
    if not np.isfinite(r).all() or (r <= -1).any():
        raise ValueError("Daily simple returns must be finite and greater than -1")
    logs = np.log1p(r)
    pair = logs[[names.index(BASELINE), names.index(chosen)]]
    delta = logs - pair[0]
    means = delta.mean(axis=1)
    observed_max = float(means.max())
    centered = delta - means[:, None]
    return dict(baseline=BASELINE, chosen=str(chosen), start=dates[0], end=dates[-1],
                sessions=len(dates), days_per_year=YEAR, family_size=len(names),
                max_mean_log_excess=observed_max, max_name=str(names[means.argmax()]),
                observed=_observed(pair), concentration=_concentration(pair, dates),
                blocks={str(b): _bootstrap(centered, pair, observed_max, b) for b in (20, 60)})
