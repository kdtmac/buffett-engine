"""Compare early warning rules using the original budget, trade timing and costs."""
import argparse
import csv
from datetime import date
from pathlib import Path
from . import backtest as bt, data, early, history_feeds, policy

MODES = {"base": 0, "long": 1, "deep": 2, "policy": 4, "price_value": 3, "all": 7}


def variant(signals, bits, cap):
    result = {}
    for day, entries in signals.items():
        rows = []
        for original in entries:
            r = original.copy()
            early.trial(r, bits, cap)
            if r["stage"]:
                rows.append(r)
        if rows:
            result[day] = rows
    return result


def compare(prices, signals, cfg, end, lag, domestic=False):
    from .domestic import route
    if domestic:
        signals = {k:[r for r in v if route(r).usable] for k,v in signals.items()}
    paths, trades, rolling = [], [], []
    for key, flags in MODES.items():
        plan = variant(signals, flags, cfg["early"]["cap"])
        info = dict(pool="mapped" if domestic else "global", lag=lag, mode=key)
        for n in (1,2,3):
            start = bt.anniversary(end,n).isoformat()
            stats,_,log = bt.simulate(prices,plan,cfg,start,end.isoformat())
            stats.pop("contributions")
            paths.append(dict(**info, years=n, **stats, probes=sum(r["tier"]==0 for r in log)))
            trades.extend(dict(**info, years=n, **r) for r in log if r["tier"] == 0)
        for off in range(24,-1,-1):
            yr,mo = divmod(end.year*12+end.month-1-off,12)
            stop = date(yr,mo+1,min(end.day,bt.dates.monthrange(yr,mo+1)[1]))
            start = bt.anniversary(stop,1).isoformat()
            stats,_,log = bt.simulate(prices,plan,cfg,start,stop.isoformat())
            rolling.append(dict(**info, start=start, end=stop.isoformat(), ret=stats["ret"],
                                drawdown=stats["drawdown"], probes=sum(r["tier"]==0 for r in log)))
    return paths, trades, rolling


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--end", type=date.fromisoformat, required=True)
    args = p.parse_args()
    cfg, assets = data.settings()
    inputs, fx = history_feeds.prepare(args.cache, args.end, assets)
    start, stop = bt.anniversary(args.end,3).isoformat(), args.end.isoformat()
    prices = bt.yuan_prices(inputs,fx,start,stop)
    results = ([],[],[])
    sig, _ = bt.signals(inputs,start,stop,cfg,warnings=True)
    args.out.mkdir(exist_ok=True, parents=True)
    with (args.out/"observations.csv").open("w",encoding="utf-8",newline="") as f:
        out = csv.writer(f, lineterminator="\n")
        out.writerow("morning symbol quote valuation dd1 dd3 dd5 percentile long deep policy notice formal_stage".split())
        events = policy.history()
        for day in sorted(sig):
            morning = date.fromisoformat(day) + bt.DAY
            notice = policy.recent(events,morning)
            for row in sig[day]:
                if not row.get("early") or row["symbol"] not in early.CHINA:
                    continue
                out.writerow([morning,row["symbol"],day,row["stamp"],row["dd"],row["dd3"],row["dd5"],
                              row["percentile"],*(int(bool(row["early"] & bit)) for bit in (1,2,4)),
                              notice["published"] if row["early"] & 4 else "",row["stage"]])
    for lag in (0,7):
        if lag:
            delayed, _ = bt.signals({k:v for k,v in inputs.items() if v["asset"]["provider"]=="world"},
                                      start,stop,cfg,lag,warnings=True)
            sig = {d:[r for r in sig.get(d,[]) if r["provider"]!="world"]+delayed.get(d,[])
                   for d in sorted(set(sig)|set(delayed))}
        for domestic in (False,True):
            for previous, batch in zip(results,compare(prices,sig,cfg,args.end,lag,domestic)):
                previous.extend(batch)
    for key, batch in zip(("comparison", "probes", "windows"),results):
        if not batch:
            (args.out/f"{key}.csv").write_text("")
            continue
        with (args.out/f"{key}.csv").open("w",encoding="utf-8",newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(batch[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(batch)
    print("Scenarios:",len(results[0]), "Probe orders:",len(results[1]), "Rolling windows:",len(results[2]))


if __name__ == "__main__":
    main()
