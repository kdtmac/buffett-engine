"""Deterministic rules. Numbers in snapshots and budgets are percentage points."""
import math
from collections import defaultdict
from datetime import date
from . import early, policy
from .history import public


def age(day, today):
    return (today - date.fromisoformat(day)).days if day else 10000


def valuation(d, today):
    if d.get("pe_percentile") is not None:
        return d["pe"], d["pe_percentile"], d["pe_asof"], d["pe_years"]
    data = sorted(dict(d.get("pe_history", [])).items())
    if not data:
        return None, None, None, 0
    when, pe = data[-1]
    if not pe or not 0 < pe < 10000:
        return None, None, when, 0
    valid = [(day, p) for day, p in data if p and 0 < p < 10000 and 0 <= age(day, today) <= 3653]
    if not valid:
        return pe, None, when, 0
    years = (age(valid[0][0], today) - age(when, today))/365.25
    if len(valid) < 100 or years < 2.95 or len(valid) < 0.7*sum(day >= valid[0][0] for day, _ in data):
        return pe, None, when, years
    return pe, sum(p <= pe for _, p in valid)*100/len(valid), when, years


def quality(d, today):
    problems = []
    date_ok = 0 <= age(d.get("report_date"), today) <= 170
    if not date_ok:
        problems.append("财报不全或超过170天")
    if d.get("cashflow_warning"):
        problems.append(d["cashflow_warning"])
    for key, label, floor in (("profit_growth", "净利润", -.15), ("revenue_growth", "收入", -.05)):
        val = d.get(key)
        if val is None or not math.isfinite(val):
            problems.append(label+"同比未核实")
        elif val <= floor:
            problems.append(label+f"同比{val:+.1%}")
    cur, prev = d.get("fcf"), d.get("previous_fcf")
    if cur is None or prev is None:
        problems.append("自由现金流未核实")
    elif not (cur > 0 and prev > 0):
        problems.append("本期或同期自由现金流非正")
    elif cur <= .7*prev:
        problems.append(f"自由现金流同比{cur/prev-1:+.1%}")
    return problems


def momentum(prices):
    """Simple 6- and 12-month price moves to one month ago, in local currency."""
    if len(prices) < 274:
        return None
    recent = prices[-22][1]
    starts = (prices[-148][1], prices[-274][1])
    if not all(v and math.isfinite(v) and v > 0 for v in (recent, *starts)):
        return None
    return tuple(100*(recent/v - 1) for v in starts)


def apply_momentum(row, guarded):
    """A comparison rule. Never promote a falling asset or gate bond yields."""
    m = row.get("momentum")
    if guarded and row["kind"] in ("stock","index") and (not m or max(m)<0) and row["stage"] > 1:
        row["stage"] = 1
        row["reason"] += "，中长期走势均弱或数据不足，只开放首档"
        row["next"] = "至少一个动量窗口回到非负后再复核升档"
    return row


def assess(asset, d, today, cfg):
    kind = asset["kind"]
    r = dict(asset, asof=None, close=None, peak=None, dd=None, pe=None, percentile=None, yield_pct=None,
             stage=0, target=0, reason="", status="wait", detail="", next="", stamp="", years=0,
             source=d.get("source", ""), warnings=d.get("warnings", []))
    def stop(reason, status="missing"):
        r.update(reason=reason, status=status)
        return r

    history = sorted(dict(d.get("prices", [])).items())
    prices = history[-252:]
    if not prices:
        return stop("缺少收盘价")
    when, close = prices[-1]
    if not 0 <= age(when, today) <= 5:
        return stop("行情过期或日期异常")
    if (len(prices) < 252 or age(prices[0][0], today) > 430 or
            any(not math.isfinite(p) or p <= 0 for _, p in prices)):
        return stop("有效日线不足或中断")
    peak = max(p for _, p in prices)
    dd = 100*(1-close/peak)
    r.update(asof=when, close=round(close, 4), peak=round(peak, 4), dd=round(dd, 3))
    if any(abs(y[1]/x[1]-1) > .35 for x, y in zip(prices, prices[1:])):
        return stop("单日变动超35%，待复核除权或异常价格")
    if kind in ("stock", "index"):
        r["momentum"] = momentum(history)
    if kind == "watch":
        return stop("只观察分散风险作用，无估值买入信号", "watch")
    if kind == "bond":
        series = d.get("rates", [])
        if (len(series) < 1100 or not 0 <= age(series[-1][0], today) <= 5
                or abs(age(series[-1][0], today) - age(when, today)) > 2):
            return stop("美债收益率过期或近5年样本不足")
        stamp, y = series[-1]
        pct = sum(v <= y for _, v in series)*100/len(series)
        level = sum(pct >= p for p in cfg["yield_ranks"]) if y >= 3 else 0
        r.update(yield_pct=y, percentile=round(pct, 3), stamp=stamp, years=5,
                 detail=f"{asset['param']}年期美债收益率代理，留意利率上行和美元汇率风险")
        if not level:
            return stop(f"等待收益率≥3%且达到近5年第{cfg['yield_ranks'][0]}分位", "wait")
        r["reason"] = "利率处于高分位，分批评估久期风险"
    else:
        pe, pct, stamp, years = valuation(d, today)
        if kind == "stock":
            notes = []
            for k, title in (("revenue_growth","收入"), ("profit_growth","净利"), ("operating_cash_growth","经营现金流")):
                if d.get(k) is not None:
                    notes.append(f"{title}{d[k]:+.1%}")
            if d.get("fcf") is not None and (d.get("previous_fcf") or 0)>0:
                notes.append(f"自由现金流{d['fcf']/d['previous_fcf']-1:+.1%}")
            if notes:
                r["detail"] = f"{d.get('report_date')} {d.get('period','')} 同比 " + "、".join(notes)
        if not pe or not 0 < pe < 10000 or not 0 <= age(stamp, today) <= 10:
            return stop("市盈率无法核实、非正或过期")
        r.update(pe=round(pe, 3), stamp=stamp, years=round(years,1))
        if pct is None or not 0 <= pct <= 100 or years < 2.95 or (r["symbol"] == "000510.SS" and today < date(2027,9,23)):
            return stop("估值历史不足3年或样本稀疏")
        r["percentile"] = round(pct, 3)
        drops, ranks = cfg["drawdowns"], cfg["pe_ranks"]
        draw = sum(close <= peak*(100-x)/100 for x in drops)
        cheap = sum(pct <= rank for rank in ranks)
        level = min(draw, cheap)
        if level < 3:
            r["next"] = (f"第{level+1}档需收盘≤{peak*(100-drops[level])/100:,.2f} {asset['currency']}"
                         f" 且PE分位≤{ranks[level]}%")
        if stamp and abs(age(stamp, today) - age(when, today)) > 3 and level > 1:
            level = 1
            r["next"] = "估值与价格相差超过3天，先等两项数据对齐"
        if kind == "stock":
            bad = quality(d, today)
            if bad:
                return stop("、".join(bad), "blocked")
            if d["profit_growth"] < 0 or d["revenue_growth"] < 0 or d["fcf"] < d["previous_fcf"]:
                if level > 1:
                    r["next"] = "收入、净利和自由现金流同比均不下降后再评估升档"
                level = min(1, level)
        if years < 4.95 and level > 1:
            level = 1
            r["next"] = "历史短于5年，只开放首档"
        if not level:
            return stop("低估值，等待回撤" if cheap else ("回撤较深，估值未达标" if draw else "等待回撤和低估值"), "wait")
        r["reason"] = "回撤和估值达标" + ("，财报通过" if kind=="stock" else "")
    r.update(stage=level, status="eligible")
    return apply_momentum(r, cfg.get("momentum_guard", False))


def priority(r):
    return ("probe_cap" in r, -r["stage"], r["kind"]=="stock", -float(r["dd"] or 0), r["symbol"])


def allocate(rows, cfg, previous):
    """Allocate cumulative ceilings. Unused budget always stays unallocated."""
    candidates = sorted((r for r in rows if r["stage"]), key=priority)
    used, groups, count = 0, defaultdict(float), 0
    prior = {r["symbol"]: r for r in previous.get("rows", [])} if previous.get("version")==cfg["version"] else {}
    for r in candidates:
        group = r["group"]
        desired = min(cfg[r["kind"]][r["stage"]-1], r.get("probe_cap", 100))
        remaining = min(cfg["total_cap"]-used, cfg["group_cap"]-groups[group])
        weight = min(desired, remaining) if count < cfg["max_names"] else 0
        if weight <= 0:
            r.update(reason="同组、总预算或名额已满", status="budget")
            continue
        r.update(target=round(weight, 3), status="candidate")
        groups[group] += weight
        used += weight
        count += 1
    for r in rows:
        old = prior.get(r["symbol"])
        if r.get("early") and old and "early" in old:
            r["fresh"] = r["early"] & ~old["early"]
        if old and old["target"] > 0 and not r["target"]:
            r["change"] = "暂停新增"
        elif not old or not r["target"]:
            r["change"] = ""
        elif old["target"] == r["target"]:
            r["change"] = "延续"
        else:
            r["change"] = "上调" if old["target"] < r["target"] else "下调"
    return rows


def scan(inputs, today, cfg, previous, event=None):
    rows = []
    event = policy.recent([event], today) if event else None
    for asset, d in inputs:
        try:
            result = assess(asset, d, today, cfg)
        except Exception as exc:
            result = assess(asset, {"warnings":["数据格式异常 " + type(exc).__name__]}, today, cfg)
        if asset["kind"] == "index" and cfg.get("early"):
            try:
                early.measure(result, d.get("prices", []), event,
                              early.mask(cfg, ("watch", "pilot")))
                early.trial(result, early.mask(cfg, ("pilot",)), cfg["early"]["cap"])
            except (ArithmeticError, KeyError, TypeError, ValueError, IndexError):
                result["warnings"].append("长期窗口不可用，保留原筛选")
        rows.append(result)
    allocate(rows, cfg, previous)
    snapshot = public(dict(rows=rows, version=cfg["version"], date=today.isoformat()))
    return rows, snapshot
