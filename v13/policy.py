"""Risk targets in [0, 1]. Signals use only information at signal_day."""
from dataclasses import dataclass
import math

from v12.reference import CASH, Policy


@dataclass(frozen=True)
class Settings:
    trigger: str = "floor"
    budget: float = .025
    band: float = .10
    dip: bool = True
    take_profit: bool = True
    fail_exit: bool = True
    finish_window: bool = True
    trail: bool = True
    fallback: bool = True
    fixed: float = 1.
    fixed_dip: float = 1.

    def __post_init__(self):
        if (self.trigger not in ("scaled", "floor", "legacy")
                or not 0 < self.budget <= 1 or not 0 <= self.band < 1
                or not 0 < self.fixed <= 1 or not 0 < self.fixed_dip <= 1):
            raise ValueError("Invalid V13 risk parameters")


def risk(data, day, code):
    sigma = data.value(day, code, "vol20")
    if not math.isfinite(sigma) or sigma < 0:
        raise ValueError("Invalid prior volatility")
    return max(sigma, 1e-6)


def thresholds(sigma, trigger, config):
    # Shrink toward the legacy thresholds at a reference daily sigma of 2%.
    scale = math.sqrt(min(2., max(.5, sigma / .02)))
    if trigger == "legacy":
        scale = 1.
    elif trigger == "floor":
        scale = max(1., scale)
    return -config["deep_mom"] * scale, -config["relaxed_mom"] * scale


def pullback_weight(gain, drawdown, sigma, mom5):
    """Give trends room, reduce on large giveback once a gain has existed."""
    profit = min(1., max(0., gain / sigma))
    weakness = min(1., max(0., -mom5 / sigma))
    excess = max(0., drawdown / sigma - 1.)
    return 1. / (1. + profit * excess * (.5 + .5 * weakness))


class Rotation(Policy):
    """Keep R2 ordinary intent. Replace dip gating and make protection revocable."""

    def __init__(self, data, config, settings):
        super().__init__(data, config)
        self.settings = settings
        self.entry = None
        self.dip_strength = None
        self.failed = None

    def crash_candidate(self, day, execution_day, account, can_sell, ranked):
        p, d = self.config, self.data
        if not p["crash_mask"] or not can_sell:
            return None
        for code in ranked:
            if (code not in self.trade_pool or code == account.holding
                    or self.failed == (code, execution_day)):
                continue
            fall = -d.value(day, code, "mom5")
            gap = -d.value(day, code, "ma250")
            deep, volume = thresholds(risk(d, day, code), self.settings.trigger, p)
            intensity = 0.
            if p["crash_mask"] & 1 and gap > p["deep_below"]:
                intensity = fall / deep
            if (p["crash_mask"] & 4 and gap > p["volume_below"]
                    and d.value(day, code, "volume_ratio") >= p["volume_ratio"]):
                intensity = max(intensity, fall / volume)
            if intensity >= 1.:
                self.new_strength = intensity
                return code
        return None

    def filled(self, account, code, price, details, day):
        """Only a settled change of instrument resets basis, age and protection."""
        crash = details["crash"]
        if details["reason"] == "dip_failure" and self.settings.finish_window:
            # Finish the original window in cash. On expiry the failed name
            # remains excluded from the dip scan, as if it were still held.
            self.failed = (account.holding, account.lock_until)
        else:
            account.lock_until = day + self.config["crash_lock"] if crash else -1
            self.failed = None
        account.holding = code
        account.asset_peak = price
        account.age = 0
        self.rotation.clear()
        self.entry = price
        self.dip_strength = self.new_strength if crash else None

    def decide(self, day, account):
        """Return instrument, weight, explanatory fields. No execution marks."""
        s = day - self.config["lag"]
        held = account.holding
        p, d, spec = self.config, self.data, self.settings
        locked = day < account.lock_until
        if s < 0:
            return held, None, dict(reason="missing_signal", crash=False, panic=False)
        code, panic, crash = self.intent(day, account, True)
        details = dict(crash=crash, panic=panic, bull=self.regime.current, protected=locked,
                       reason="cash" if code == CASH else "trend")
        if code == CASH:
            if locked:
                details["reason"] = "locked_panic" if self.locked_exit_requested else "dip_wait"
            return CASH, 0., details
        if not d.informed(s, code):
            details["reason"] = "missing_signal"
            return held, None, details
        sigma = risk(d, s, code)
        price = d.price(s, code)
        mom5 = self.momentum(s, code, 5)
        mom20 = self.momentum(s, code, 20)
        basis = self.entry if code == held else price
        peak = account.asset_peak if code == held else price
        profit = peak / basis - 1.
        drawdown = 1. - price / peak
        move = price / basis - 1.
        weight = spec.fixed
        details.update(sigma=sigma, mom5=mom5, mom20=mom20, move=move, peak_gain=profit,
                       drawdown=drawdown, score=d.score(s, code))
        if crash or locked:
            strength = self.new_strength if crash else self.dip_strength
            details.update(reason="dip_entry" if crash else "dip_hold", strength=strength)
            if crash:
                deep, volume = thresholds(sigma, spec.trigger, p)
                details.update(deep_threshold=deep, volume_threshold=volume)
            weight = min(weight, spec.fixed_dip)
            if spec.dip:
                # Unlike a one-day shock, persistent weakness invalidates a rebound.
                if (spec.fail_exit and locked and account.age - p["lag"] >= 3 and move < -sigma
                        and all(d.value(s-j, code, "ret1") < 0 for j in range(3))):
                    details.update(reason="dip_failure")
                    return CASH, 0., details
                weight *= min(1., strength / math.sqrt(2.), math.sqrt(spec.budget / sigma))
                if spec.take_profit and profit > math.sqrt(5.) * sigma:
                    weight *= math.sqrt(5.) * sigma / profit
                    details["reason"] = "dip_profit"
        else:
            score = d.score(s, code)
            if spec.fallback and (mom20 <= 0 or score <= 0):
                # A falling medium-term trend matters more when WLS also turns down.
                details["reason"] = "weak_fallback"
                deficit = max(0., -mom20) / (sigma * math.sqrt(20.))
                weight = min(weight, spec.budget / sigma)
                if score <= 0:
                    weight /= 1. + deficit
            if spec.trail and code == held and mom5 <= 0 and (score <= 0 or profit > math.sqrt(20.) * sigma):
                trail = pullback_weight(profit, drawdown, sigma, mom5)
                details["trail"] = trail
                weight *= trail
        return code, weight, details
