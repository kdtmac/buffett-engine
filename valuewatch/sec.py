"""US 10-K/10-Q fundamentals from SEC companyfacts. Standard library only.

10-year P/E proxy = split-adjusted close * latest reported diluted share
count / trailing net income. Uses the most recent period's weighted share
count, falling back to split-normalized diluted EPS when the consolidated
share count isn't tagged. Apply to ordinary US
common shares with equivalent economic rights, not ADRs, funds or preferreds.

All statements become eligible the day *after* filing. Restated values never
change earlier observations. FCF is trailing operating cash flow less cash
capex (USD), not an issuer's adjusted measure. Growth is TTM vs preceding
TTM. These checks should not be used as an investment thesis on their own.
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections import defaultdict
from datetime import date, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_TAGS = {
    "income": ("NetIncomeLoss",),
    "sales": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
              "SalesRevenueNet", "RevenueFromContractWithCustomerIncludingAssessedTax"),
    "shares": ("WeightedAverageNumberOfDilutedSharesOutstanding",),
    "eps": ("EarningsPerShareDiluted",),
    "cash": ("NetCashProvidedByUsedInOperatingActivities",),
    "capex": ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
}
_FORMS = {"10-Q", "10-K", "10-K/A", "10-Q/A"}
_LOCK = threading.Lock()
_next_call = 0.0


def _download(url, agent):
    """Share a conservative request limit between worker threads."""
    global _next_call
    with _LOCK:
        time.sleep(max(0, _next_call - time.monotonic()))
        _next_call = time.monotonic() + 0.3
    request = Request(url, headers={"User-Agent": agent, "Accept": "application/json"})
    with urlopen(request, timeout=20) as stream:
        return json.load(stream)


def _filings(data, cutoff):
    """Group revisions by disclosure date and fiscal interval."""
    events = defaultdict(dict)
    for key, tags in _TAGS.items():
        unit = {"shares": "shares", "eps": "USD/shares"}.get(key, "USD")
        # The first available tag on a given filing wins. Never add aliases.
        for tag in reversed(tags):
            for row in data.get(tag, {}).get("units", {}).get(unit, []):
                if row.get("form") not in _FORMS:
                    continue
                try:
                    start, end, filed = (date.fromisoformat(row[k]) for k in ("start", "end", "filed"))
                    val = float(row["val"])
                except (KeyError, ValueError, TypeError, OverflowError):
                    continue
                if not (start < end <= filed < cutoff and math.isfinite(val)):
                    continue
                if key == "shares" and val <= 0:
                    continue
                days = (end - start).days + 1
                # Retail 12/24/36-week YTDs. Only week 36 falls outside the
                # regular windows. Keep the exception exact to avoid stubs.
                if days != 36 * 7 and min(abs(days - n) for n in (91, 182, 274, 365)) > 14:
                    continue
                events[filed][key, start, end] = val
    return sorted(events.items())


def _window(income, end):
    """Map one fiscal year OR annual + comparable interim − prior interim."""
    spans = sorted((s, e) for s, e in income if e == end)
    if not spans:
        return None
    start, _ = spans[0]  # prefer YTD to standalone quarter
    if (end - start).days >= 350:
        return [(1, (start, end))], start - timedelta(days=1)

    fy_end = start - timedelta(days=1)
    for fs, fe in income:
        if fe != fy_end or (fe - fs).days < 350:
            continue
        for ps, pe in income:
            if ps == fs and 351 <= (end - pe).days <= 379:
                return [(1, (fs, fe)), (1, (start, end)), (-1, (ps, pe))], pe
    return None


def _total(series, window):
    if not window:
        return None
    terms, _ = window
    if any(interval not in series for _, interval in terms):
        return None
    return sum(sign * series[interval][0] for sign, interval in terms)


def _growth(series, end, prior_end):
    # Some firms directly report twelve-month income in quarterly filings
    # but give sales only on a year-to-date basis. Align end dates, not tags.
    now = _total(series, _window(series, end))
    old = _total(series, _window(series, prior_end))
    return now / old - 1 if now is not None and old is not None and old > 0 else None


def _fcf(book, end):
    cash = _total(book["cash"], _window(book["cash"], end))
    capex = _total(book["capex"], _window(book["capex"], end))
    if cash is not None and capex is not None and capex >= 0:
        return cash - capex
    return None


def _build(data, closes, splits, result):
    cutoff = closes[-1][0]
    changes = iter(_filings(data, cutoff))
    pending = next(changes, None)
    book = {key: {} for key in _TAGS}
    history = []
    current = end = multiplier = prior_shares = None
    for day, close in closes:
        while pending and pending[0] < day:
            filed, updates = pending
            for (key, start, finish), value in updates.items():
                if key in ("shares", "eps"):
                    # SEC share figures include splits as of filing. Bring
                    # those figures onto the same basis as the quote series.
                    factor = math.prod(f for when, f in splits if filed < when <= cutoff)
                    value = value * factor if key == "shares" else value / factor
                book[key][start, finish] = value, filed
                end = max(end or finish, finish)
            current = _window(book["income"], end)
            net = _total(book["income"], current)
            multiplier = None
            shares = book["shares"]
            # The shortest reported period ending on this date is closest
            # to the current share count (10-K may only have an annual mean).
            span = max((s for s in shares if s[1] == end), default=None)
            if span:
                count, _ = shares[span]
                if history and prior_shares and not 0.70 <= count / prior_shares <= 1.40:
                    # Never compare multiples on inconsistent share bases.
                    history.clear()
                    result["warnings"].append("股本出现未核对的跳变，仅保留变动后的市盈率")
                prior_shares = count
                if net is not None and net > 0:
                    multiplier = count / net
            elif net is not None and net > 0:
                eps = _total(book["eps"], _window(book["eps"], end))
                if eps is not None and eps > 0:
                    multiplier = 1 / eps
            pending = next(changes, None)
        if end is not None:
            valid = multiplier and (day - end).days <= 170
            history.append((day.isoformat(), close * multiplier if valid else None))
    result["pe_history"] = history
    if not end:
        result["warnings"].append("未找到收盘日前可用的 SEC 10-K/10-Q")
        return
    result["report_date"] = end.isoformat()
    if (cutoff - end).days > 170:
        result["warnings"].append("SEC 财报已过期")
        return
    prior_end = current[1] if current else None
    result.update(
        revenue_growth=_growth(book["sales"], end, prior_end),
        profit_growth=_growth(book["income"], end, prior_end),
        fcf=_fcf(book, end),
        previous_fcf=_fcf(book, prior_end),
    )
    if not history or history[-1][1] is None:
        result["warnings"].append("TTM 净利润非正或缺少可比稀释股本、利润")
    if any(result[k] is None for k in ("revenue_growth", "profit_growth", "fcf", "previous_fcf")):
        result["warnings"].append("部分可比财务数据缺失或基期利润非正")


def fetch(cik: str, prices: list[tuple[str, float]], user_agent: str = "", *,
          splits: list[tuple[str, float]] | None = None) -> dict:
    """Read SEC filings for one CIK. Splits are (ex-date, new / old shares).

    Pass the complete split list for the price series and the preceding
    reporting period, including an explicit [] for an unsplit security.
    Returns no fabricated multiples or zero-filled financials on failure.
    """
    result = dict(pe_history=[], revenue_growth=None, profit_growth=None, fcf=None,
                  previous_fcf=None, report_date=None, source="SEC EDGAR",
                  warnings=[], currency="USD", period="TTM")
    warnings = result["warnings"]
    digits = str(cik).strip().upper().removeprefix("CIK")
    if not re.fullmatch(r"[0-9]{1,10}", digits) or not int(digits):
        warnings.append("SEC CIK 无效")
        return result
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{digits.zfill(10)}.json"
    result["source"] = "SEC EDGAR " + url
    agent = (user_agent or os.getenv("SEC_USER_AGENT", "")).strip()
    if not (agent.isascii() and agent.isprintable() and
            re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", agent)):
        warnings.append("SEC_USER_AGENT 需包含有效联系邮箱，未请求 SEC")
        return result
    if " " not in agent:
        agent = "ValueWatch " + agent
    try:
        quotes = {date.fromisoformat(d): float(v) for d, v in prices}
        last = max(quotes)
        first = last.replace(year=last.year - 10, day=28 if (last.month, last.day) == (2, 29) else last.day)
        closes = sorted((d, v) for d, v in quotes.items() if d >= first)
        ratios = {(date.fromisoformat(d), float(v)) for d, v in (splits or [])}
        if any(not math.isfinite(v) or v <= 0 for _, v in [*closes, *ratios]):
            raise ValueError
        if len(ratios) != len(dict(ratios)):
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        warnings.append("SEC 估值缺少可用收盘价或拆股记录不一致")
        return result
    if splits is None:
        warnings.append("未提供拆股记录，需人工核对每股口径")
    try:
        raw = _download(url, agent)
        if int(raw["cik"]) != int(digits):
            raise ValueError
        _build(raw["facts"]["us-gaap"], closes, ratios, result)
    except HTTPError as exc:
        warnings.append(f"SEC 请求失败（HTTP {exc.code}）")
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        warnings.append("SEC 数据暂不可用或格式异常")
    return result
