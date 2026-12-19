"""Ten years of daily Yahoo closes, adjusted closes and split metadata.

Close already accounts for splits. Adjusted close is the provider's proxy for
reinvested distributions, never apply splits twice. Gaps are not interpolated.
"""
from __future__ import annotations

import json
import math
import time
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.parse import quote
from zoneinfo import ZoneInfo

from .data import read

# Yahoo reports pre-listing NAVs. SZSE listing notice:
# https://www.szse.cn/disclosure/notice/t20241010_609897.html
_LISTED = {"159338.SZ": "2024-10-15"}
_ETF_CLOSE = {"510300.SS": 15, "159338.SZ": 15, "2800.HK": 16, "3033.HK": 16}

# 9988.HK adjclose used USD numbers against HKD prices for these four events.
# Ordinary-share USD cash incl. special dividends, times the prior session's
# Yahoo HKD=X close (HKD per USD), a proxy for conversion before ex-date.
# https://data.alibabagroup.com/ir_filings/SEC/BABA/000119312526231755/baba-20260331.htm
# https://content.etnet.com.hk/content/iq/compinfo/tc/quote_dividend.php?code=9988
_ALIBABA_HKD = {
    "2023-12-20": .125 * 7.79510,
    "2024-06-12": .2075 * 7.81190,
    "2025-06-11": .25 * 7.84752,
    "2026-06-10": .13125 * 7.83612,
}


def _alibaba(days, observations, splits):
    """Reinvest gross cash at ex-day close. Preserve subsequent provider returns."""
    if not days or days[0] >= max(_ALIBABA_HKD):
        return
    if splits:
        raise ValueError("Recheck Alibaba dividends after a split")
    for day in _ALIBABA_HKD:
        if days[0] < day <= days[-1] and day not in observations:
            raise ValueError("Missing Alibaba ex-date")
    for i in range(len(days) - 1, 0, -1):
        day, prev = days[i], days[i-1]
        if day > max(_ALIBABA_HKD):
            continue
        price, adj = observations[day]
        before = observations[prev][0]
        observations[prev] = before, before * adj / (price + _ALIBABA_HKD.get(day, 0))


def _positive(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def _parse(symbol, entry, end):
    meta = entry["meta"]
    if meta["symbol"].upper() != symbol or meta["dataGranularity"] != "1d":
        raise ValueError("Unexpected security or interval")
    currency = ("CNY" if symbol.endswith((".SZ", ".SS", "CNY=X")) else
                "HKD" if symbol.endswith(".HK") or symbol in ("^HSI", "HKD=X") else "USD")
    if meta["currency"] != currency:
        raise ValueError("Unexpected quote currency")
    tz = ZoneInfo(meta["exchangeTimezoneName"])

    def local(ts):
        return datetime.fromtimestamp(ts, tz)

    times = entry["timestamp"]
    closes = entry["indicators"]["quote"][0]["close"]
    adjusted = entry["indicators"]["adjclose"][0]["adjclose"]
    observations = {}
    for t, price, adj in zip(times, closes, adjusted, strict=True):
        day = local(t).date()
        stamp = day.isoformat()
        if day > end or day.weekday() > 4 or stamp < _LISTED.get(symbol, ""):
            continue
        # These ETFs sometimes leave only the last row blank. Require the same
        # session's post-close timestamp and an actual final regular-market quote.
        if symbol in _ETF_CLOSE and t == times[-1] and price is None and adj is None:
            last = local(meta.get("regularMarketTime", 0))
            if last.date() == day and last.hour >= _ETF_CLOSE[symbol]:
                price = adj = meta.get("regularMarketPrice")
        if price is None or adj is None:
            continue
        if not (_positive(price) and _positive(adj)):
            raise ValueError("Invalid daily price")
        if stamp in observations and observations[stamp] != (price, adj):
            raise ValueError("Inconsistent daily quotes")
        observations[stamp] = (float(price), float(adj))
    days = sorted(observations)
    for a, b in zip(days, days[1:]):
        if any(abs(y / x - 1) > .35 for x, y in zip(observations[a], observations[b])):
            raise ValueError(f"Unexpected price discontinuity {b}")
    splits = {}
    for event in entry.get("events", {}).get("splits", {}).values():
        stamp = local(event["date"]).date().isoformat()
        n, d = event["numerator"], event["denominator"]
        if (not _positive(n) or not _positive(d) or stamp not in observations or stamp in splits
                or n == d or symbol in ("2800.HK", "3033.HK")):
            raise ValueError(f"Unverified split {stamp}")
        splits[stamp] = n / d
    if symbol == "9988.HK":
        _alibaba(days, observations, splits)
    return dict(close=[(d, observations[d][0]) for d in days],
                adjusted=[(d, observations[d][1]) for d in days], splits=sorted(splits.items()))


def fetch(symbol: str) -> dict:
    """Return only finished UTC dates. Raise on stale or inconsistent feeds."""
    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    tail = quote(symbol, safe="^.") + "?range=10y&interval=1d&events=splits"
    for host in ("query1", "query2"):
        try:
            raw = read(f"https://{host}.finance.yahoo.com/v8/finance/chart/" + tail)
            out = _parse(symbol, json.loads(raw)["chart"]["result"][0], end)
            prices = out["close"]
            if len(prices) < 252 or (end - date.fromisoformat(prices[-1][0])).days > 14:
                raise ValueError("Short or stale history")
            return out
        except (OSError, HTTPException, LookupError, ValueError, TypeError, ArithmeticError) as exc:
            if host == "query2":
                raise ValueError(f"{symbol} daily prices unavailable") from exc
            time.sleep(.4)
