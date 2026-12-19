"""Index and ETF signal study. Raw local closes, no trading, sizing or currency conversion."""
import argparse
import csv
import json
import math
from datetime import date, timedelta
from pathlib import Path
from statistics import median

from . import backtest, data, early, history_feeds, strategy

RULES = ("base", "long", "deep", "union")
HORIZONS = (126, 252)
DAY = timedelta(days=1)


def observe(item, cfg, start, end, lag=0):
    """Evaluate each prior close for the following Beijing morning. Missing data cannot reset a run."""
    if lag < 0:
        raise ValueError("Negative lags would use future estimates")
    a = item["asset"]
    quotes = backtest.Series(item["prices"])
    levels = backtest.Series(item["pe_history"])
    for d in quotes.days:
        if not start <= d < end:
            continue
        day = date.fromisoformat(d)
        p = quotes.window(d, 1260)
        payload = dict(prices=p)
        if a["provider"] == "world":
            payload.update(backtest.world_multiple(a["symbol"], levels, quotes, d, lag))
        else:
            payload["pe_history"] = levels.window(d, since=(day - timedelta(days=3654)).isoformat())
        r = strategy.assess(a, payload, day + DAY, cfg)
        if r["status"] not in ("wait", "eligible") or r["percentile"] is None:
            continue
        dd3, dd5 = early.drawdowns(p)
        flags = early.flags(dd3, dd5, r["percentile"])
        base = bool(r["stage"])
        yield d, dict(base=base, long=flags["long"], deep=flags["deep"],
                      union=base or flags["long"] or flags["deep"],
                      dd1=r["dd"], dd3=dd3, dd5=dd5, rank=r["percentile"])


def outcomes(prices, i, horizon, split):
    """Record only complete intervals. A return from t+1 to t+1+h uses h+1 closes."""
    if i + 1 + horizon >= len(prices):
        return dict(period="pending", exit=None, ret=None, mdd=None)
    block = prices[i+1:i+2+horizon]
    finish = block[-1][0]
    period = "early" if finish < split else "later" if prices[i][0] >= split else "cross"
    peak, mdd = block[0][1], 0.
    for _, px in block:
        peak = max(peak, px)
        mdd = min(mdd, px/peak - 1)
    return dict(period=period, exit=finish, ret=block[-1][1]/block[0][1] - 1, mdd=mdd)


def events(symbol, prices, observations, split="2023-01-01"):
    """Keep rising edges separated by at least 252 quotes, independently per symbol and rule."""
    index = {d: i for i, (d, _) in enumerate(prices)}
    if (len(index) != len(prices) or list(index) != sorted(index)
            or any(not math.isfinite(x) or x <= 0 for _, x in prices)
            or any(strategy.age(a, date.fromisoformat(b)) > 14 for a, b in zip(index, list(index)[1:]))):
        raise ValueError("Inconsistent price history: " + symbol)
    prev, last = {}, {}
    for day, obs in observations:
        i = index[day]
        for rule in RULES:
            if not obs[rule] or prev.get(rule) or i - last.get(rule, -252) < 252:
                continue
            last[rule] = i
            yield dict(symbol=symbol, rule=rule, close=day,
                       morning=(date.fromisoformat(day) + DAY).isoformat(),
                       entry=prices[i+1][0] if i+1 < len(prices) else None, **obs,
                       **{f"{key}{h}": value for h in HORIZONS
                          for key, value in outcomes(prices, i, h, split).items()})
        prev = obs


def summarize(rows, horizon):
    groups = {}
    for label in ("early", "later", "cross", "pending", "all_complete"):
        batch = [r for r in rows if (r[f"period{horizon}"] != "pending" if label == "all_complete"
                                     else r[f"period{horizon}"] == label)]
        group = groups[label] = dict(count=len(batch))
        if batch and label != "pending":
            returns = [r[f"ret{horizon}"] for r in batch]
            group.update(median=median(returns), positive=sum(r > 0 for r in returns),
                         worst_mdd=min(r[f"mdd{horizon}"] for r in batch))
    return groups


def run(inputs, cfg, start, end, split, lag=0):
    if not start < split < end:
        raise ValueError("Expected start < split < end")
    rows, coverage = [], {}
    for s, item in inputs.items():
        if item["asset"]["kind"] != "index":
            continue
        quotes = [(d, x) for d, x in item["prices"] if d <= end]
        obs = list(observe(item, cfg, start, end, lag))
        coverage[s] = dict(first=obs[0][0] if obs else None, last=obs[-1][0] if obs else None,
                           sessions=len(obs), sessions3=sum(o["dd3"] is not None for _, o in obs),
                           sessions5=sum(o["dd5"] is not None for _, o in obs))
        rows.extend(events(s, quotes, obs, split))
    stats = {rule: {str(h): summarize([r for r in rows if r["rule"] == rule], h)
                    for h in HORIZONS} for rule in RULES}
    return rows, dict(start=start, end=end, split=split, world_lag=lag, coverage=coverage, stats=stats)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--start", type=date.fromisoformat, default=date(2019, 1, 1))
    p.add_argument("--split", type=date.fromisoformat, default=date(2023, 1, 1))
    p.add_argument("--end", type=date.fromisoformat, default=date(2026, 12, 18))
    p.add_argument("--lag", type=int, choices=(0, 7), default=0)
    a = p.parse_args()
    cfg, assets = data.settings()
    inputs, _ = history_feeds.prepare(a.cache, a.end, [x for x in assets if x["kind"] == "index"])
    rows, report = run(inputs, cfg, str(a.start), str(a.end), str(a.split), a.lag)
    if not rows:
        raise ValueError("No qualifying observations")
    a.out.mkdir(parents=True, exist_ok=True)
    with (a.out / "long_cycles.csv").open("w", encoding="utf-8", newline="") as stream:
        out = csv.DictWriter(stream, list(rows[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(rows)
    (a.out / "long_summary.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
