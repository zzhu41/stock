"""Check published evidence against stored daily paths and module contracts."""
import csv
import json
import math
import unittest

import numpy as np

from research.dynamic_20261216 import analysis as an
from research.dynamic_20261216.evaluate import selected, verify_prefix


def read(name):
    with (an.OUT / name).open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


class EvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pick = selected()
        with np.load(an.OUT/"paths.npz", allow_pickle=False) as data:
            cls.arrays = {k:data[k] for k in data.files}
        cls.summary = {(r["model"],r["period"],r["clock"],int(r["bp"])):r
                       for r in read("summary.csv")}

    def test_all_net_returns_and_drawdowns(self):
        self.assertEqual(tuple(self.arrays["names"]), an.NAMES)
        for period in ("full","release"):
            for clock in an.CLOCKS:
                for bp in an.FEES:
                    daily = self.arrays[f"{period}_{clock}_{bp}"]
                    self.assertEqual(daily.shape, (72,3148 if period=="full" else 50))
                    log_nav = np.log1p(daily).cumsum(axis=1)
                    dd = -np.expm1(np.min(log_nav - np.maximum(0,np.maximum.accumulate(log_nav,axis=1)),axis=1))
                    for row, name in enumerate(an.NAMES):
                        obs = self.summary[name,period,clock,bp]
                        self.assertAlmostEqual(float(obs["total"]), np.expm1(log_nav[row,-1]),places=9)
                        self.assertAlmostEqual(float(obs["mdd"]), dd[row],places=12)
                        if period=="release":
                            self.assertEqual(obs["cagr"],"")
                            if clock!="close":
                                self.assertEqual(daily[row,0],0.)

    def test_folds_and_time_prefix(self):
        returns = {(n,c,b):self.arrays[f"full_{c}_{b}"][j] for j,n in enumerate(an.NAMES)
                   for c in an.CLOCKS for b in an.FEES}
        verify_prefix(self.pick,returns)
        v=json.loads((an.OUT/"verdict.json").read_text())
        self.assertEqual(v["validation_failures"],an.veto(list(self.arrays["dates"]),returns,v["chosen"]))
        for y in (2018,2020,2022,2024):
            fold = self.pick["folds"][str(y-1)]
            self.assertTrue(fold["end"] < str(y))
            self.assertEqual(v["walk_force"][str(y)],fold["chosen"])
            self.assertEqual(v["walk_gate"][str(y)],fold["chosen"] if fold["development_pass"] else "B0T0")

    def test_additive_effect_of_sizing(self):
        effects = read("sizing_events.csv")
        for clock in an.CLOCKS:
            for period in ("full","release"):
                subset = [r for r in effects if r["period"]==period and r["clock"]==clock]
                self.assertEqual(len(subset),32 if period=="full" else 5)
                for bp in an.FEES:
                    actual = sum(float(r[f"chronological_log_{bp}"]) for r in subset)
                    base, sized = [self.summary[n,period,clock,bp] for n in ("B2T0","B4T0")]
                    self.assertAlmostEqual(actual, math.log1p(float(sized["total"]))-
                                           math.log1p(float(base["total"])),places=11)

    def test_timing_perturbation_center(self):
        center = {(r["period"],r["clock"],r["bp"]):r for r in read("horizons.csv")
                  if r["mode"]=="shock_clock" and r["base"]=="0"}
        stress = {(r["period"],r["clock"],r["bp"]):r for r in read("timing_stress.csv")
                  if r["fraction"]=="0.5"}
        self.assertEqual(len(center),18)
        for k, row in center.items():
            for stat in ("total","mdd","worst"):
                self.assertEqual(row[stat],stress[k][stat])

    def test_trade_ledger_includes_risk_leg_and_costs(self):
        for r in read("daily.csv"):
            self.assertTrue(0. <= float(r["risk_weight"]) <= 1.)
            if r["signal_date"] and r["clock"] != "close":
                self.assertLess(r["signal_date"],r["date"])
            if r["blocked"] == "True":
                self.assertEqual(r["filled"],"False")
                self.assertEqual(float(r["turnover"]),0.)
            self.assertLessEqual(float(r["turnover"]),2.+1e-12)


if __name__ == "__main__":
    unittest.main()
