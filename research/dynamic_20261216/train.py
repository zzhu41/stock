"""Freeze the development-only and expanding window choices before reporting."""
import hashlib
from pathlib import Path
import numpy as np
from .analysis import save, selection, sample, CLOCKS, FEES, NAMES
from .engine import Market
from .data import load


def hashes():
    return {f:hashlib.sha256(Path(__file__).with_name(f).read_bytes()).hexdigest()
            for f in ("PROTOCOL.md","policy.py","analysis.py","engine.py","data.py",
                      "open_prices.py","raw_extension.json","train.py")}


def train():
    market = Market(load())
    by_year = {}
    for year in (2017, 2019, 2021, 2023):
        dates, returns, records = sample(market,str(year)+"-12-31",kinds=range(9))
        choice = selection(dates, returns, records)
        by_year[str(year)] = {k:v for k,v in choice.items() if k != "ranking"}
        print(year,choice["chosen"],choice["development_pass"],flush=True)
        save(f"fold_{year}.json", choice)
        # The reports check earlier decisions against the full simulation.
        digest = {f"{clock}_{bp}":hashlib.sha256(np.stack(
            [returns[name,clock,bp] for name in NAMES]).tobytes()).hexdigest()
            for clock in CLOCKS for bp in FEES}
        by_year[str(year)].update(n=len(dates), sha256=digest)
    save("selection.json", dict(choice, folds=by_year, hashes=hashes(), clean_oos=False))
    return choice


if __name__ == "__main__":
    train()
