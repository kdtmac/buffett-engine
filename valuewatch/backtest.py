"""Daily, CNY-denominated, buy-only simulation of the optional opportunity sleeve."""
import argparse
import calendar as dates
import csv
import json
import math
import statistics
from bisect import bisect_right
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from . import data, early, history_feeds, policy, strategy

DAY = timedelta(days=1)
FEE = 0.001


def anniversary(end, years):
    return end.replace(year=end.year-years, day=28 if (end.month,end.day)==(2,29) else end.day)


class Series:
    """As-of indexing never obtains an observation later than the query date."""
    def __init__(self, pairs):
        self.values = dict(pairs)
        self.days = sorted(self.values)

    def last(self, day, max_age=None):
        i = bisect_right(self.days, day)
        if not i:
            return None
        stamp = self.days[i-1]
        if max_age is not None and strategy.age(stamp, date.fromisoformat(day)) > max_age:
            return None
        return self.values[stamp]

    def window(self, day, length=None, since=None):
        right = bisect_right(self.days, day)
        left = max(0, right-length) if length else 0
        if since:
            left = max(left, bisect_right(self.days, since))
        return [(d,self.values[d]) for d in self.days[left:right]]


def world_multiple(symbol, levels, prices, day, lag=0):
    """A monthly holding P/E is rolled forward using only the intervening price move."""
    end = date.fromisoformat(day)
    weekly = symbol in history_feeds.HK
    cutoff = (end-timedelta(days=lag)).isoformat()
    sample = levels.window(cutoff, since=anniversary(end, 5 if symbol=="HSTECH.HK" else 10).isoformat())
    if not sample:
        return {}
    stamp, pe = sample[-1]
    if not pe or not 3 <= pe <= 150:
        return {}
    years = (end-date.fromisoformat(sample[0][0])).days/365.25
    valid = [v for _,v in sample if v and 3 <= v <= 150]
    if len(valid) < (150 if weekly else 114) or len(valid)<.9*len(sample):
        return {}
    if not weekly:
        if strategy.age(stamp,end)>40 or len(valid)<2 or not .6 <= pe/valid[-2] <= 1.7:
            return {}
        anchor = prices.last(stamp, 6)
        if not anchor:
            return {}
        pe *= prices.last(day, 3)/anchor
        if not 3 <= pe <= 150:
            return {}
        if day != stamp:
            valid = valid[-119:]+[pe]
        stamp = day
    rank = sum(v<=pe for v in valid)*100/len(valid)
    return dict(pe=pe,pe_asof=stamp,pe_percentile=rank,pe_years=years)


def signals(inputs, start, end, cfg, publication_lag=0, *, warnings=False, observer=None):
    """Run the same price, quality, multiple and yield tests as the daily report."""
    candidates, audit = defaultdict(list), {}
    calendar_events = policy.history() if warnings else []
    for symbol, item in inputs.items():
        asset = item["asset"]
        prices = Series(item["prices"])
        levels = Series(item["pe_history"])
        reports = Series(item["reports"])
        rates = Series(item["rates"])
        counts = Counter()
        for day in prices.days:
            if not start <= day < end:
                continue
            now = date.fromisoformat(day)
            payload = dict(prices=prices.window(day,1260 if warnings and asset["kind"]=="index" else 274))
            if asset["kind"]=="bond":
                payload["rates"] = rates.window(day, since=(now-timedelta(days=1827)).isoformat())
            elif asset["provider"]=="world":
                payload.update(world_multiple(symbol, levels, prices, day, publication_lag))
            elif asset["kind"]!="watch":
                payload["pe_history"] = levels.window(day, since=(now-timedelta(days=3654)).isoformat())
                payload.update(reports.last(day) or {})
            # A signal at the next Beijing morning only sees the prior local close.
            r = strategy.assess(asset, payload, now+DAY, {**cfg, "momentum_guard":False})
            if warnings and asset["kind"] == "index":
                early.measure(r, payload["prices"], policy.recent(calendar_events, now + DAY))
            if observer is not None:
                observer(day, r, payload)
            counts[r["status"]] += 1
            if r["stage"] or r.get("early"):
                candidates[day].append(r)
        audit[symbol] = dict(counts)
    return dict(candidates),audit


def yuan_prices(inputs, fx, start, end):
    exchange = {code:Series(pairs) for code,pairs in fx.items()}
    prices = {}
    for s,item in inputs.items():
        unit = history_feeds.currency(item["ticker"])
        series = {}
        for day, px in item["adjusted"]:
            if not start <= day <= end:
                continue
            rate = 1 if unit=="CNY" else exchange[unit].last(day,10)
            if not rate or not math.isfinite(px) or not px>0:
                raise ValueError(f"{day} missing FX/price for {s}")
            series[day] = px*rate
        if not series or (date.fromisoformat(end)-date.fromisoformat(max(series))).days>7:
            raise ValueError(f"{s} stale or empty trade series")
        prices[s] = series
    return prices


def performance(curve, weights):
    peak, drawdown = 1., 0.
    for nav in curve.values():
        peak = max(nav,peak)
        drawdown = min(drawdown, nav/peak-1)
    return dict(ret=list(curve.values())[-1]-1, drawdown=drawdown, mean_weight=statistics.mean(weights),
                end_weight=weights[-1])


def calendar(prices,start,end):
    return sorted({day for bars in prices.values() for day in bars if start<=day<=end})


def simulate(prices, signals_by_day, cfg, start, end, *, guard=False, cooldown=21, fee=FEE,
             exclude=(), holding=None):
    """Size at signal close. Reserve cash until that asset's next actual trading close."""
    cash = 1.
    units, last, orders, groups = {}, {}, {}, {}
    sessions, fills, levels = Counter(), {}, Counter()
    ledger, weights, curve = [], [], {}
    opened = {}
    for day in calendar(prices,start,end):
        for s, quotes in prices.items():
            if day in quotes:
                sessions[s] += 1
                last[s] = quotes[day]
        closed = set()
        # A fixed-term exit is only a sensitivity test; no sells in the main model.
        if holding:
            for s in list(units):
                if sessions[s]-opened[s] >= holding:
                    proceeds = units.pop(s)*last[s]
                    cash += proceeds*(1-fee)
                    ledger.append(dict(signal="term", execution=day, symbol=s, tier=0,
                                       outlay=-proceeds, fee=proceeds*fee))
                    del fills[s], levels[s], opened[s]
                    closed.add(s)
        for s,(signal, amount, tier, group) in list(orders.items()):
            if strategy.age(signal,date.fromisoformat(day)) > 7:
                del orders[s]
                continue
            if day not in prices[s]:
                continue
            assert day > signal
            cash -= amount*(1+fee)
            units[s] = units.get(s,0)+amount/last[s]
            opened.setdefault(s,sessions[s])
            levels[s] = tier
            fills[s], groups[s] = sessions[s], group
            ledger.append(dict(signal=signal, execution=day, symbol=s, tier=tier, outlay=amount, fee=amount*fee))
            del orders[s]
        values = {s:n*last[s] for s,n in units.items()}
        nav = cash+sum(values.values())
        assert cash>=-1e-10 and nav>0
        curve[day] = nav
        weights.append(sum(values.values())/nav)
        if day == end:
            continue
        today = [strategy.apply_momentum(r.copy(),guard) for r in signals_by_day.get(day,[]) if r["symbol"] not in exclude]
        rows = strategy.allocate(today, cfg, {})
        reserved = sum(o[1] for o in orders.values())
        taken = defaultdict(float)
        for s,v in values.items():
            taken[groups[s]] += v
        for _,v,_,group in orders.values():
            taken[group] += v
        for r in sorted(rows, key=strategy.priority):
            s,g = r["symbol"],r["group"]
            if s in closed or s in orders or r["stage"] <= levels[s] or not r["target"]:
                continue
            if "probe_cap" in r and s in units:
                continue
            if s in fills and sessions[s]-fills[s] < cooldown:
                continue
            if s not in units and len(set(units)|set(orders)) >= cfg["max_names"]:
                continue
            if holding and s in opened and sessions[s]-opened[s] >= holding-cooldown:
                continue
            # A probe occupies a slot, but does not use up the regular first tier.
            tier = 0 if "probe_cap" in r else levels[s]+1
            target = min(r["target"],cfg[r["kind"]][max(0,tier-1)])
            amount = min(nav*target/100-values.get(s,0), nav*cfg["group_cap"]/100-taken[g],
                         nav*cfg["total_cap"]/100-sum(values.values())-reserved,
                         cash/(1+fee)-reserved)
            if amount > 1e-8:
                orders[s] = (day,amount,tier,g)
                reserved += amount
                taken[g] += amount
    stats = performance(curve,weights)
    stats["trades"] = len(ledger)
    names = {x["symbol"] for x in ledger}
    stats["names"] = len(names)
    stats["contributions"] = {s:values.get(s,0) - sum(x["outlay"]+x["fee"] for x in ledger
                               if x["symbol"]==s) for s in sorted(names)}
    assert abs(sum(stats["contributions"].values())-stats["ret"]) < 1e-8
    return stats, curve, ledger


def benchmark(prices, symbol, start, end, fraction=.25, ledger=None):
    """A buy-and-hold sleeve or the same scheduled outlays diverted into one ETF."""
    plan = defaultdict(float)
    if ledger is not None:
        for trade in ledger:
            plan[trade["execution"]] += trade["outlay"]
    cash, units, last, pending = 1., 0., 0., fraction if ledger is None else 0.
    weights, curve = [], {}
    for day in calendar(prices,start,end):
        pending += plan[day]
        if day in prices[symbol]:
            last = prices[symbol][day]
            amount = min(pending,cash/(1+FEE))
            units += amount/last
            cash -= amount*(1+FEE)
            pending = 0.
        curve[day] = cash + units*last
        weights.append(units*last/curve[day])
    return performance(curve,weights),curve


def rolling_years(prices,sig,cfg,end):
    """Monthly shifts of the entry day. These windows overlap and are not independent."""
    results = []
    for offset in range(24,-1,-1):
        year, index = divmod(end.year*12+end.month-1-offset,12)
        month = index+1
        stop = date(year,month,min(end.day,dates.monthrange(year,month)[1]))
        start, finish = anniversary(stop,1).isoformat(),stop.isoformat()
        st,_,log = simulate(prices,sig,cfg,start,finish)
        rec = dict(start=start,end=finish,original=st["ret"],drawdown=st["drawdown"],trades=len(log))
        for name,opts in (("momentum",dict(guard=True)),("half_year_exit",dict(holding=126))):
            rec[name] = simulate(prices,sig,cfg,start,finish,**opts)[0]["ret"]
        for name,ticker in (("QQQ","^NDX"),("VT","VT")):
            rec["matched_"+name] = benchmark(prices,ticker,start,finish,ledger=log)[0]["ret"]
        results.append(rec)
    return results


def replay(inputs,fx,end,cfg):
    first = anniversary(end,3).isoformat()
    finish = end.isoformat()
    prices = yuan_prices(inputs,fx,first,finish)
    sig, audit = signals(inputs,first,finish,cfg)
    delayed,_ = signals({s:r for s,r in inputs.items() if r["asset"]["provider"]=="world"},
                        first, finish, cfg, publication_lag=7)
    lagged = {d: [r for r in sig.get(d,[]) if r["provider"]!="world"] + delayed.get(d,[])
              for d in sorted(set(sig)|set(delayed))}
    stats, paths, trades = {}, {}, []
    for n in (1,2,3):
        start = anniversary(end,n).isoformat()
        stats[n], paths[n] = {}, {}
        for key,opts in (("original",{}),("momentum",dict(guard=True)),
                         ("delay_pe",{}),("slow",dict(cooldown=42)),("fast",dict(cooldown=5)),
                         ("cost",dict(fee=.003)), ("year_exit",dict(holding=252)),
                         ("half_year_exit",dict(holding=126)), ("no_bonds",dict(exclude=("IEF","TLT")))):
            st, curve, log = simulate(prices,lagged if key=="delay_pe" else sig,cfg,start,finish,**opts)
            stats[n][key],paths[n][key] = st,curve
            if key == "original":
                original = log
            if key in ("original","momentum"):
                trades.extend(dict(years=n, method=key, **x) for x in log)
        # Equal nominal cash instalments, first at the opening date, then monthly.
        months = [d for d in calendar(prices,start,finish) if d in prices["^NDX"] and d[:7] < finish[:7]]
        dates = {}
        for d in months:
            dates.setdefault(d[:7], d)
        dca = [dict(execution=d,outlay=.25/len(dates)) for d in dates.values()]
        for key,sym,opts in (("QQQ","^NDX",{}),("VT","VT",{}),("CSI300","000300.SS",{}),
                             ("QQQ_DCA","^NDX",dict(ledger=dca)),
                             ("matched_QQQ","^NDX",dict(ledger=original)),
                             ("matched_VT","VT",dict(ledger=original))):
            st, curve = benchmark(prices, sym, start, finish, **opts)
            stats[n][key],paths[n][key] = st,curve
    return dict(end=finish,stats=stats,coverage=audit,
                rolling=rolling_years(prices,sig,cfg,end)),paths,trades


def save(folder, result, paths, trades):
    folder.mkdir(parents=True,exist_ok=True)
    (folder/"metrics.json").write_text(json.dumps(result,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
    with (folder/"rolling.csv").open("w",newline="") as file:
        out = csv.DictWriter(file,fieldnames=list(result["rolling"][0]),lineterminator="\n")
        out.writeheader()
        out.writerows(result["rolling"])
    with (folder/"orders.csv").open("w",newline="") as file:
        out = csv.DictWriter(file, fieldnames=["years","method","signal","execution","symbol","tier","outlay","fee"],lineterminator="\n")
        out.writeheader()
        out.writerows(trades)
    with (folder/"daily.csv").open("w",newline="") as file:
        out = csv.writer(file,lineterminator="\n")
        keys = list(paths[3])
        out.writerow(["years","day"]+keys)
        for n in (1,2,3):
            for day in paths[n]["original"]:
                out.writerow([n,day]+[f"{paths[n][k][day]:.9f}" for k in keys])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--end",type=date.fromisoformat,default=date(2026,12,18))
    p.add_argument("--cache",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    args = p.parse_args()
    cfg, assets = data.settings()
    inputs, fx = history_feeds.prepare(args.cache,args.end,assets)
    result,paths,trades = replay(inputs,fx,args.end,cfg)
    save(args.out,result,paths,trades)
    for n, methods in result["stats"].items():
        for method,m in methods.items():
            print(n,method,f'{m["ret"]:+.3%}',f'{m["drawdown"]:.3%}',f'{m["mean_weight"]:.2%}')


if __name__ == "__main__":
    main()
