"""Read-only, chronological drawdown stress test. No trading or parameter updates."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from bisect import bisect_right, insort
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

SYMBOLS = {"^NDX": "纳斯达克 100", "^GSPC": "标普 500", "^HSI": "恒生指数",
           "000300.SS": "沪深 300"}
RULES = ("20%", "30%", "40%")
VALUED = ("20% 且低估", "30% 且低估")


def history(symbol, end):
    """Only use dated multiples. Never substitute the current P/E for historical data."""
    if symbol == "000300.SS":
        from .china import _CSI, _from_rows, _read
        rows = _read(_CSI, dict(indexCode="000300", startDate="20050104",
                                endDate=end.strftime("%Y%m%d")))["data"]
        prices, pe = _from_rows(rows, "000300", "tradeDate", "close", "peg", "indexCode", end)
        return prices, dict(pe)
    stop = int(datetime.combine(end + timedelta(days=1), datetime.min.time(), timezone.utc).timestamp())
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol) +
           f"?period1=0&period2={stop}&interval=1d")
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ValueWatch/1.0)"})
    with urlopen(request, timeout=20) as response:
        result = json.load(response)["chart"]["result"][0]
    meta = result["meta"]
    if meta["dataGranularity"] != "1d" or meta["symbol"] != symbol:
        raise ValueError("unexpected frequency or symbol")
    tz = ZoneInfo(meta["exchangeTimezoneName"])
    closes = result["indicators"]["quote"][0]["close"]
    prices = {}
    for t, close in zip(result["timestamp"], closes, strict=True):
        day = datetime.fromtimestamp(t, tz).date()
        if day <= end and close and close > 0 and math.isfinite(close):
            prices[day.isoformat()] = close
    return sorted(prices.items()), {}


def percentiles(prices, multiples, minimum=720):
    """Positive same-session P/E versus up to 10 calendar years, including that day."""
    queue, window = deque(), []
    for label, _ in prices:
        value = multiples.get(label)
        day = date.fromisoformat(label)
        while queue and (day - queue[0][0]).days > 3652:
            _, expired = queue.popleft()
            window.remove(expired)
        if value is None or not math.isfinite(value) or value <= 0:
            yield None
            continue
        queue.append((day, value))
        insort(window, value)
        yield bisect_right(window, value) / len(window) if len(window) >= minimum else None


def episodes(prices, multiples, split="2020-01-01", start="1997-01-01", *,
             horizon=252, lookback=252, minimum_pe=720):
    """Fire each rule at most once until a new rolling high."""
    closes = [p for _, p in prices]
    out = []
    hit = set()
    for i, rank in enumerate(percentiles(prices, multiples, minimum_pe)):
        when, level = prices[i]
        if i + 1 < lookback:
            continue
        high = max(closes[i+1-lookback:i+1])
        if level >= high:
            hit.clear()
        for threshold, rule in zip((20, 30, 40), RULES):
            if level > high * (100 - threshold) / 100:
                continue
            candidates = [rule]
            if threshold != 40 and rank is not None and rank <= 0.2:
                candidates.append(rule + " 且低估")
            for key in candidates:
                if key in hit:
                    continue
                hit.add(key)
                if when < start:
                    continue
                entry, exit_ = i + 1, i + 1 + horizon
                event = dict(rule=key, signal=when, rank=rank,
                             entry=prices[entry][0] if entry < len(prices) else None,
                             sample="待满期", net=None, worst=None)
                if exit_ < len(prices):
                    sample = "验证" if when >= split else "早期"
                    if when < split <= prices[exit_][0]:
                        sample = "跨区间"
                    paid = closes[entry]
                    event.update(sample=sample, net=closes[exit_] / paid - 1,
                                 worst=min(closes[entry:exit_+1]) / paid - 1)
                out.append(event)
    return out


def summary(events, rule, sample):
    batch = [e for e in events if e["sample"] == sample and e["rule"] == rule]
    if not batch:
        return "0 轮"
    median = statistics.median(e["net"] for e in batch)
    worst = min(e["worst"] for e in batch)
    return f"{len(batch)} 轮 / {median:+.1%} / {worst:.1%}"


def table(symbol, prices, multiples, split, details, end):
    days = [date.fromisoformat(t) for t, _ in prices]
    if (len(days) < 505 or not 0 <= (end - days[-1]).days <= 14 or
            any(not 0 < (b - a).days <= 14 for a, b in zip(days, days[1:]) if b.year >= 1996)):
        raise ValueError("insufficient, stale, incomplete or unordered history")
    results = episodes(prices, multiples, split=split)
    rules = RULES + VALUED if multiples else RULES
    marks = [t for t, p in prices if t >= "1997-01-01"]
    print(f"\n## {SYMBOLS[symbol]}　{marks[0]} 至 {marks[-1]}\n")
    if symbol == "000300.SS":
        first = next((t for (t,_),r in zip(prices, percentiles(prices, multiples))
                      if r is not None), None)
        if first is None:
            raise ValueError("insufficient historical valuation observations")
        print(f"PE 分位自 {first} 起可用。此前样本仅适用于纯回撤规则。\n")
    print("| 回撤门槛 | 早期 | 验证 | 跨区间 | 待满期 |")
    print("|---|---|---|---:|---:|")
    for rule in rules:
        splits = [summary(results, rule, s) for s in ("早期", "验证")]
        omitted = [sum(e["rule"] == rule and e["sample"] == s for e in results)
                   for s in ("跨区间", "待满期")]
        print(f"| {rule} | {splits[0]} | {splits[1]} | {omitted[0]} | {omitted[1]} |")
    if details:
        print("\n| 门槛 | 触发日 | 触发日 PE 分位 | 起算日 | 区间 | 一年涨跌 | 最深损失 |")
        print("|---|---|---:|---|---|---:|---:|")
        for e in results:
            values = ["—" if e[k] is None else f"{e[k]:.1%}" for k in ("rank", "net", "worst")]
            print(f"| {e['rule']} | {e['signal']} | {values[0]} | {e['entry'] or '—'} | "
                  f"{e['sample']} | {values[1]} | {values[2]} |")


def main():
    yesterday = datetime.now(timezone.utc).date() - timedelta(days=1)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=yesterday)
    parser.add_argument("--split", type=date.fromisoformat, default=date(2020, 1, 1))
    parser.add_argument("--events", action="store_true")
    parser.add_argument("--symbols", choices=list(SYMBOLS), nargs="+", default=list(SYMBOLS))
    args = parser.parse_args()
    if not date(1997, 1, 1) < args.split < args.as_of <= yesterday:
        parser.error("请使用 1997 年后且早于截止日的分界日，截止日最晚为 UTC 昨天")
    print("# 回撤信号的历史压力测试\n")
    print(f"以 {args.split} 划分样本，跨界和未满期信号单列。"
          "每格依次为样本轮数、252 个交易日涨跌中位数、最差一轮期间相对入场的最低收益。")
    print("\n每日与近 252 个交易日最高收盘比较，各档每轮只计首次触发。"
          "重回滚动 252 日最高收盘后重新计数。低估要求当日正 PE 在近十年最低 20%，至少 720 条记录。")
    print("\n按触发后的下一交易日收盘起算。价格指数不计分红、交易成本和汇率，也未计持币等待成本。"
          "这是历史事件统计，多个市场及门槛的结果有重叠，无法据此证明策略优于定投。")
    failed = False
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {s: pool.submit(history, s, args.as_of) for s in args.symbols}
        for symbol, task in tasks.items():
            try:
                table(symbol, *task.result(), args.split.isoformat(), args.events, args.as_of)
            except Exception as error:
                print(f"\n{symbol} 数据不可用（{type(error).__name__}）。")
                failed = True
    print("\n来源为 Yahoo Finance 日收盘和中证指数公司历史行情。提供商可能修订历史数据。")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
