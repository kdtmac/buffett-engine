"""Approximate historical YTD financials for the stock quality filter.

The index is the first usable calendar day, never the fiscal period end.
Eastmoney supplies historical line items as currently recorded, not archived
filing vintages. Restatements and the timing of individual cash-flow details
can therefore still bias results. This module does not read live snapshots.
"""
from __future__ import annotations

import re
from calendar import monthrange
from datetime import date, datetime, timedelta

from . import china

_ANN = "https://np-anotice-stock.eastmoney.com/api/security/ann"
_RESULTS = {"011001003005", "011001003007", "011001003011"}  # final, interim, quarterly
_DIGITS = str.maketrans("零〇一二三四五六七八九", "00123456789")


def _hk_notices(ticker):
    """Look up the actual calendar period end, including non-December issuers."""
    data = china._read(_ANN, dict(stock_list=ticker, ann_type="H", page_size=100,
                                  page_index=1, title="业绩"))
    dates = {}
    for item in data["data"]["list"]:
        if not any(c.get("stock_code") == ticker and c.get("ann_type") == "H"
                   for c in item["codes"]):
            continue
        if not _RESULTS.intersection(c["column_code"] for c in item["columns"]):
            continue
        title = re.sub(r"<[^>]*>|\s", "", item["title"])
        title = title.replace("十二月", "12月").replace("十一月", "11月").replace("十月", "10月")
        m = re.search(r"(20[0-9]{2})年([0-9]{1,2})月", title.translate(_DIGITS))
        if not m:
            continue
        year, month = map(int, m.groups())
        end = date(year, month, monthrange(year, month)[1])
        notice = china._date(item["notice_date"])
        if end < notice and (notice - end).days <= 185:
            dates[end] = max(notice, dates.get(end, notice))
    return dates


def _rows(code, hk, cash):
    """Wider windows than the live scanner, including prior-year comparisons."""
    if hk:
        params = dict(reportName="RPT_HKF10_FN_MAININDICATOR", columns="ALL",
                      quoteColumns="", pageNumber=1, pageSize=32, sortTypes=-1,
                      sortColumns="STD_REPORT_DATE", source="F10", client="PC",
                      filter=f'(SECUCODE="{code}")')
        if cash:  # Each HK row represents one line item.
            params.update(reportName="RPT_HKF10_FN_CASHFLOW_PC", pageSize=1200,
                          sortTypes="-1,1", sortColumns="REPORT_DATE,STD_ITEM_CODE")
        data = china._read(china._FIN + "v1/get", params)
    elif cash:
        data = china._read(china._FIN + "get", dict(
            type="RPT_F10_FINANCE_GCASHFLOW", sty="APP_F10_GCASHFLOW",
            filter=f'(SECUCODE="{code}")', p=1, ps=32, sr=-1, st="REPORT_DATE",
            source="HSF10", client="PC"))
    else:
        return china._statements(code, False, False)
    rows = data["result"]["data"]
    if not rows or any(row["SECUCODE"] != code for row in rows):
        raise ValueError("missing or mismatched historical reports")
    return rows


def _available(row, hk, notices):
    end = china._date(row["REPORT_DATE"])
    notice = notices.get(end) if hk else None
    if row.get("NOTICE_DATE"):
        notice = max(notice or end, china._date(row["NOTICE_DATE"]))
    if notice and notice > end:
        return notice + timedelta(days=1), "notice"
    annual = row.get("DATE_TYPE_CODE") == "001" if hk else end.month == 12
    # Research-only proxy when a publication date cannot be verified.
    return end + timedelta(days=125 if annual else 95), "lag"


def _replay(income, cash, hk, notices, through, first_year=2023):
    events = {}
    for is_cash, rows in ((False, income), (True, cash)):
        for row in rows:
            day, basis = _available(row, hk, notices)
            if day <= through:
                events.setdefault(day, []).append((is_cash, row, basis))
    reports, financials, flows, bases = {}, {}, [], {}
    previous = None
    for day in sorted(events):
        for is_cash, row, basis in events[day]:
            end = china._date(row["REPORT_DATE"])
            if is_cash:
                flows.append(row)
            else:
                financials[end] = row
                bases[end] = basis
        if day.year < first_year or not financials:
            continue
        end = max(financials)
        if (day - end).days > 170:  # strategy.quality rejects older periods
            continue
        quality = china._growth(financials.values(), hk, day)
        quality.update(china._cashflows(flows, hk, end), period="YTD", date_basis=bases[end])
        if quality != previous:
            reports[day.isoformat()] = quality
            previous = quality
    return reports


def history(asset: dict, *, through: date | None = None, first_year: int = 2023) -> dict:
    """Map availability ISO date to the most recent observable report."""
    symbol = asset["symbol"].upper()
    if (asset.get("kind", "stock") != "stock" or
            not re.fullmatch(r"(?:[0-9]{4,5}\.HK|[0-9]{6}\.(?:SS|SH|SZ))", symbol)):
        raise ValueError("expected a mainland or HK stock")
    ticker, exchange = symbol.replace(".SS", ".SH").split(".")
    hk = exchange == "HK"
    notices = {}
    if hk:
        ticker = ticker.zfill(5)
        try:
            notices = _hk_notices(ticker)
        except china._ERRORS:
            pass  # Each affected report is explicitly marked as lagged.
    code = ticker + "." + exchange
    today = datetime.now(china._CHINA).date()
    return _replay(_rows(code, hk, False), _rows(code, hk, True), hk, notices,
                   min(through or today, today), first_year)
