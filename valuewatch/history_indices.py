"""Dated public P/E charts for research. These are not publication-time vintages.

Hong Kong indices use the weekly series on 股查查. World PE Ratio values are
monthly ETF estimates. Do not assign a month-end observation to the beginning
of the month, interpolate gaps, or use the site's current percentile in replay.
"""
from __future__ import annotations

import calendar
import json
import re
from datetime import date, datetime, timezone
from http.client import HTTPException

from . import indices


def _validated(points, asof, latest, today):
    if asof > today or not points or points[-1][0] != asof:
        raise ValueError("unexpected last P/E date")
    if points[-1][1] is None or abs(points[-1][1] - latest) > 0.011:
        raise ValueError("P/E disagrees with headline")
    out = []
    previous = None
    for day, pe in points:
        if previous and day <= previous:
            raise ValueError("duplicate or unordered P/E dates")
        previous = day
        value = float(pe) if type(pe) in (float, int) and 3 <= pe <= 150 else None
        if out or value is not None:  # Skip pre-launch empty weeks.
            out.append((day.isoformat(), value))
    return out


def _weekly(raw, code, today):
    headline = re.search(
        rf"截至 (\d{{4}}-\d\d-\d\d) 交易日，[^。]{{1,64}}（{code}）市盈率 PE 为 ([\d.]+)x",
        indices._text(raw),
    )
    chart = re.search(r"window\.__SSG_CHART__\s*=\s*", raw)
    if not headline or not chart:
        raise ValueError("no matching weekly index P/E")
    payload = json.JSONDecoder().raw_decode(raw, chart.end())[0]
    if not isinstance(payload, dict) or "20Y" not in payload:
        raise ValueError("missing long-term P/E chart")
    data = payload["20Y"]
    points = [(date.fromisoformat(d), pe)
              for d, pe in zip(data["dates"], data["pe"], strict=True)]
    return _validated(points, date.fromisoformat(headline[1]), float(headline[2]), today)


def _monthly(raw, ticker, today):
    # Unlike a live snapshot, retain older data if only the newest value fails.
    text = indices._text(raw)
    headline = re.search(r"\bis (\d+(?:\.\d+)?)\s*, calculated on (\d{1,2} [A-Za-z]+ \d{4})", text)
    curve = re.search(r"\bdetailPE_data\s*=\s*\[([^;]+)\]\s*;", raw)
    if not headline or not curve or f"P/E Ratio is calculated on the {ticker} Etf".lower() not in text.lower():
        raise ValueError("no matching monthly ETF P/E")
    asof = datetime.strptime(headline[2], "%d %B %Y").date()
    rows = re.findall(
        r"\[\s*Date\.UTC\((\d{4}),\s*(\d{1,2}),\s*1\),\s*(null|-?\d+(?:\.\d+)?)\s*\]",
        curve[1],
    )
    points = []
    for year, month, value in rows:
        y, m = int(year), int(month) + 1
        stamp = asof if (y, m) == (asof.year, asof.month) else date(y, m, calendar.monthrange(y, m)[1])
        points.append((stamp, None if value == "null" else float(value)))
    series = _validated(points, asof, float(headline[1]), today)[-240:]
    # Match the live month-to-month sanity check using only preceding data.
    out = []
    previous = None
    for day, value in series:
        valid = value is not None and (not previous or 0.6 <= value / previous <= 1.7)
        out.append((day, value if valid else None))
        previous = value
    return out


def history(symbol: str) -> list[tuple[str, float | None]]:
    """Return ascending dates. None stops carry-forward of an invalid P/E."""
    today = datetime.now(timezone.utc).date()
    try:
        if symbol in indices._HK:
            code = indices._HK[symbol]
            url = f"https://www.getstockcheck.com/zh/index/{code}.HK/"
            return _weekly(indices._download(url), code, today)
        ticker = indices._BENCHMARKS.get(symbol, symbol)
        if ticker in indices._WPE:
            url = f"https://worldperatio.com/{indices._WPE[ticker]}/"
            return _monthly(indices._download(url), ticker, today)
    except (OSError, HTTPException, ValueError, TypeError, KeyError, ArithmeticError):
        return []
    return []
