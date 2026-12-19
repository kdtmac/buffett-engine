"""Public, unauthenticated valuation snapshots for mainland indices and CN/HK stocks.

Index P/E uses CSI's published rolling multiple ("peg" in its perf API).
A-share historical TTM P/E comes from Eastmoney. HK uses Baidu's sampled TTM
series. Dates for historical multiples are provider observations, not a
reconstruction from today's earnings. Never use the current financial
snapshot as a historical backtest. Growth and cash flow are fiscal YTD,
compared to the same fiscal period last year. Prices are raw closes.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

_CSI = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
_VAL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_FIN = "https://datacenter.eastmoney.com/securities/api/data/"
_KLINE = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
_CHINA = timezone(timedelta(hours=8))
_LOCK = threading.Lock()
_TIMES = {}
_ERRORS = (OSError, HTTPException, ValueError, TypeError, KeyError, IndexError,
           AttributeError, OverflowError)


def _read(url, params=None, *, html=False):
    # Space calls to each service across all scanner workers. No retry storm.
    host = urlsplit(url).hostname
    with _LOCK:
        now = time.monotonic()
        scheduled = max(_TIMES.get(host, now), now)
        _TIMES[host] = scheduled + 0.4
    time.sleep(scheduled - now)
    if params:
        url += "?" + urlencode(params, safe=",")
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ValueWatch/1.0)",
                                "Accept": "text/html" if html else "application/json"})
    with urlopen(req, timeout=18) as res:
        raw = res.read(12_000_001)
    if len(raw) > 12_000_000:
        raise ValueError("response too large")
    return raw.decode("utf-8") if html else json.loads(raw)


def _num(value):
    try:
        v = float(value)
        if not isinstance(value, bool) and math.isfinite(v):
            return v
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _date(value):
    s = str(value).split(" ")[0]
    if re.fullmatch(r"[0-9]{8}", s):
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return date.fromisoformat(s)


def _series(rows, today, *, positive=False):
    vals = {}
    for d, v in rows:
        day = _date(d)
        if day > today:
            continue
        n = _num(v)
        if not positive or (n is not None and n > 0):
            vals[day.isoformat()] = n
    return sorted(vals.items())


def _quotes(code, today):
    num, exchange = code.split(".")
    key = exchange.lower() + num
    data = _read(_KLINE, {"param": f"{key},day,,,320,"})["data"][key]["day"]
    return _series(((r[0], r[2]) for r in data), today, positive=True)


def _from_rows(data, code, date_key, price_key, pe_key, code_key, today):
    if not data or any(str(r[code_key]) != code for r in data):
        raise ValueError("missing or mismatched security")
    prices = _series(((r[date_key], r[price_key]) for r in data), today, positive=True)
    pe = _series(((r[date_key], r.get(pe_key)) for r in data), today)
    return prices, pe


def _index(code, today):
    start = today - timedelta(days=3653)
    data = _read(_CSI, dict(indexCode=code, startDate=start.strftime("%Y%m%d"),
                           endDate=today.strftime("%Y%m%d")))["data"]
    return _from_rows(data, code, "tradeDate", "close", "peg", "indexCode", today)


def _mainland(code, today):
    data = _read(_VAL, dict(sortColumns="TRADE_DATE", sortTypes=-1, pageSize=5000,
                            pageNumber=1, reportName="RPT_VALUEANALYSIS_DET", columns="ALL",
                            quoteColumns="", source="WEB", client="WEB",
                            filter=f'(SECURITY_CODE="{code.split(".")[0]}")'))
    return _from_rows(data["result"]["data"], code, "TRADE_DATE", "CLOSE_PRICE",
                      "PE_TTM", "SECUCODE", today)


def _baidu(code, hk, today):
    name = "市盈率(TTM)"
    raw = _read("https://finance.baidu.com/opendata", dict(
        openapi=1, dspName="iphone", tn="tangram", client="app", query=name, code=code,
        word="", resource_id=51171, market="hk" if hk else "ab", tag=name,
        chart_select="全部", industry_select="", skip_industry=1, finClientType="pc"))
    info = raw["Result"][0]["DisplayData"]["resultData"]["tplData"]["result"]
    chart = info["chartInfo"][0]
    if str(info["code"]) != code or name not in chart["header"]:
        raise ValueError("unexpected chart")
    return _series(chart["body"], today)


def _fallback(code, today, index):
    """A separately labelled snapshot only, never splice different P/E series."""
    ticker = code.lower().replace(".", "-")
    if index:
        url = f"https://www.xushilu.com/valuation/{code}"
        page = _read(url, html=True)
        if f"（{code}）" not in page:
            raise ValueError("unexpected index")
        m = re.search(r'近\s*(\d+)\s*年历史分位。PE ([\d.]+)，PE 分位 ([\d.]+)%。数据截至 ([\d-]+)', page)
        if not m:
            raise ValueError("no index summary")
        years, pe, pct, day = m.groups()
        years, pe, pct, day = int(years), float(pe), float(pct), _date(day)
        source = "序时录（第三方分位窗口，实际历史可能较短） " + url
    else:
        url = f"https://www.chaguzhi.com/stocks/{ticker}"
        page = _read(url, html=True)
        obj = json.loads(page.split('id="initial-detail">', 1)[1].split("</script>", 1)[0])
        if obj["symbol"] != code:
            raise ValueError("unexpected security")
        item = obj["valuationSummary"]["pe"]
        day, pe = _date(item["date"]), float(item["multiple"])
        years = round((day - _date(item["start"])).days / 365.25, 1)
        pct = 100 * float(item["percentile"])
        if int(item["count"]) < 200:
            raise ValueError("short fallback history")
        source = "查估值 " + url
    if not (today - timedelta(days=7) <= day <= today and years >= 1 and
            0 < pe < 100000 and 0 <= pct <= 100):
        raise ValueError("stale or invalid P/E summary")
    return dict(pe=pe, pe_asof=day.isoformat(), pe_years=years, pe_percentile=pct,
                source=source, pe_history=[])


def _statements(code, hk, cash):
    if hk:
        params = dict(reportName="RPT_HKF10_FN_MAININDICATOR", columns="HKF10_FN_MAININDICATOR",
                      quoteColumns="", pageNumber=1, pageSize=9, sortTypes=-1,
                      sortColumns="STD_REPORT_DATE", source="F10", client="PC",
                      v="01975982096513973", filter=f'(SECUCODE="{code}")')
        if cash:
            params.update(reportName="RPT_HKF10_FN_CASHFLOW_PC",
                          columns="SECUCODE,SECURITY_CODE,SECURITY_NAME_ABBR,ORG_CODE,"
                                  "REPORT_DATE,DATE_TYPE_CODE,FISCAL_YEAR,START_DATE,"
                                  "STD_ITEM_CODE,STD_ITEM_NAME,AMOUNT", pageSize=450,
                          sortTypes="-1,1", sortColumns="REPORT_DATE,STD_ITEM_CODE")
            del params["v"]
        data = _read(_FIN + "v1/get", params)
    else:
        name = "GCASHFLOW" if cash else "MAINFINADATA"
        params = dict(type="RPT_F10_FINANCE_" + name, sty="APP_F10_" + name,
                      filter=f'(SECUCODE="{code}")', p=1, ps=10 if cash else 200,
                      sr=-1, st="REPORT_DATE", source="HSF10", client="PC")
        if not cash:
            params["quoteColumns"] = ""
        data = _read(_FIN + "get", params)
    rows = data["result"]["data"]
    if not rows or any(r["SECUCODE"] != code for r in rows):
        raise ValueError("missing or mismatched reports")
    return rows


def _growth(rows, hk, today):
    eligible = {_date(r["REPORT_DATE"]): r for r in rows if _date(r["REPORT_DATE"]) <= today
                and (not r.get("NOTICE_DATE") or _date(r["NOTICE_DATE"]) <= today)}
    last = max(eligible)
    if (today - last).days > (270 if hk else 185):
        raise ValueError("stale report")
    row = eligible[last]
    rev, profit = (("OPERATE_INCOME_YOY", "HOLDER_PROFIT_YOY") if hk
                   else ("TOTALOPERATEREVETZ", "PARENTNETPROFITTZ"))
    a, b = _num(row.get(rev)), _num(row.get(profit))
    # A loss or turnaround can produce a misleading positive vendor growth rate.
    profit_key = "HOLDER_PROFIT" if hk else "PARENTNETPROFIT"
    if (_num(row.get(profit_key)) or 0) <= 0:
        b = None
    for day, prev in eligible.items():
        if day.year == last.year - 1 and day.month == last.month:
            if (_num(prev.get(profit_key)) or 0) <= 0:
                b = None
    return dict(revenue_growth=a / 100 if a is not None else None,
                profit_growth=b / 100 if b is not None else None, report_date=last.isoformat())


def _cashflows(rows, hk, end):
    """YTD OCF less fixed and intangible asset purchases. Never zero-fill capex."""
    by_period = defaultdict(dict)
    for row in rows:
        key = _date(row["REPORT_DATE"])
        if hk:
            by_period[key][row["STD_ITEM_CODE"]] = _num(row.get("AMOUNT"))
        else:
            by_period[key] = {k: _num(row.get(k)) for k in ("NETCASH_OPERATE", "CONSTRUCT_LONG_ASSET")}
    def pair(d):
        r = by_period.get(d, {})
        if hk:
            ocf, a, b = r.get("003999"), r.get("005005"), r.get("005007")
            capex = abs(a) + abs(b) if a is not None and b is not None else None
        else:
            ocf, capex = r.get("NETCASH_OPERATE"), r.get("CONSTRUCT_LONG_ASSET")
        return ocf, ocf - abs(capex) if ocf is not None and capex is not None else None

    current, fcf = pair(end)
    prior = next((d for d in by_period if d.year == end.year-1 and d.month == end.month
                  and abs(d.day-end.day) <= 1), None)
    old, prev_fcf = pair(prior)
    growth = current / old - 1 if current is not None and old and old > 0 else None
    warning = None
    if current is None:
        warning = "当期经营现金流缺失"
    elif current <= 0:
        warning = "累计经营现金流非正"
    elif growth is not None and growth <= -.30:
        warning = f"累计经营现金流同比{growth:.1%}"
    return dict(fcf=fcf, previous_fcf=prev_fcf, operating_cash_growth=growth,
                cashflow_warning=warning)


def fetch(symbol: str, kind: str) -> dict:
    """Return independent series, snapshot fields and warnings; see module notes."""
    out = dict(prices=[], pe_history=[], pe=None, pe_asof=None, pe_years=None,
               pe_percentile=None, revenue_growth=None, profit_growth=None, fcf=None,
               previous_fcf=None, operating_cash_growth=None, cashflow_warning=None,
               report_date=None, period="YTD", source="", warnings=[])
    notes = out["warnings"]
    symbol = str(symbol).strip().upper()
    hk, index = symbol.endswith(".HK"), kind == "index"
    if (not re.fullmatch(r"(?:[0-9]{4,5}\.HK|[0-9]{6}\.(?:SS|SH|SZ))", symbol)
            or kind not in ("index", "stock") or (index and hk)):
        notes.append("国内行情接口不支持该标的")
        return out
    part, exchange = symbol.replace(".SS", ".SH").split(".")
    if hk:
        part = part.zfill(5)
    code = part + "." + exchange
    today = datetime.now(_CHINA).date()

    def attempt(label, func, *args):
        try:
            return func(*args)
        except _ERRORS as exc:
            reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__
            notes.append(f"{label}暂缺（{reason}）")
            return None

    def recent(series):
        return series and (today - _date(series[-1][0])).days <= 7

    if index:
        out["source"] = "中证指数 https://www.csindex.com.cn/#/indices/family/detail?indexCode=" + part
        pair = attempt("中证行情与估值", _index, part, today)
    elif not hk:
        out["source"] = f"东方财富 https://data.eastmoney.com/gzfx/detail/{part}.html"
        pair = attempt("东方财富行情与估值", _mainland, code, today)
    else:
        pair = None
    if pair:
        out["prices"], out["pe_history"] = pair
    if not recent(out["prices"]):
        quotes = attempt("腾讯行情", _quotes, code, today)
        if quotes and (not out["prices"] or quotes[-1][0] > out["prices"][-1][0]):
            out["prices"] = quotes
    history = out["pe_history"]
    if not index and (not recent(history) or not any(p is not None for _, p in history)):
        series = attempt("百度估值", _baidu, part, hk, today)
        if recent(series):
            out["pe_history"] = history = series
            out["source"] = f"百度股市通 https://gushitong.baidu.com/stock/{'hk' if hk else 'ab'}-{part}"
    if not recent(history) or not any(p is not None for _, p in history):
        snapshot = attempt("备选估值分位", _fallback, part if index else code, today, index)
        if snapshot:
            out.update(snapshot)
        else:
            out["pe_history"] = []
            notes.append("缺少近期估值")
    if not recent(out["prices"]):
        notes.append("缺少近期收盘价")
        out["prices"] = []
    if index:
        return out

    extra = ("https://emweb.securities.eastmoney.com/PC_HKF10/NewFinancialAnalysis/index?type=web&code=" + part
             if hk else "https://emweb.securities.eastmoney.com/pc_hsf10/pages/index.html?type=web&code="
             + exchange + part + "#/cwfx")
    out["source"] += "  东方财富财报 " + extra
    rows = attempt("财报", _statements, code, hk, False)
    growth = rows and attempt("近期财报", _growth, rows, hk, today)
    if not growth:
        return out
    out.update(growth)
    if out["profit_growth"] is None or out["revenue_growth"] is None:
        notes.append("缺少可比增长率或当期、基期利润非正")
    cash = attempt("现金流量表", _statements, code, hk, True)
    flow = cash and attempt("现金流明细", _cashflows, cash, hk, _date(out["report_date"]))
    if flow:
        out.update(flow)
    else:
        out["cashflow_warning"] = "经营现金流未核验"
    if out["fcf"] is None or out["previous_fcf"] is None:
        notes.append("累计自由现金流缺少可比明细")
    return out


def _listed_symbol(market, ticker):
    if market in ("0", "1") and re.fullmatch("[0-9]{6}", ticker):
        return ticker + (".SS" if market == "1" else ".SZ")
    if market == "116" and re.fullmatch("[0-9]{4,5}", ticker):
        return f"{int(ticker):04d}.HK"
    if market in ("105", "106", "107") and re.fullmatch("[A-Z][A-Z.-]{0,12}", ticker):
        return ticker.replace(".", "-")
    raise ValueError("无法核对市场代码")


def _holdings(page, code, today):
    """Read only the equity table, checking the fund id, date and disclosed total."""
    heading = page.index("股票名称")
    footer = page.index("持仓截止日期", heading)
    chunk = page[heading:footer]
    date_match = re.search(r"持仓截止日期\s*[:：]\s*([0-9-]{10})", page[footer:footer + 100])
    total = re.search(r"""class=["']sum-num["']>\s*([0-9.]+)%""", chunk)
    if not date_match or not total or f"ccmx_{code}.html" not in chunk:
        raise ValueError("基金代码、披露日期或合计权重缺失")
    day = _date(date_match.group(1))
    if not today - timedelta(days=150) <= day <= today:
        raise ValueError("基金持仓数据过期或日期异常")
    weights = {}
    for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", chunk, re.S | re.I):
        fields = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S | re.I)
        if not fields:
            continue
        ticker = re.search(r"""quote\.eastmoney\.com/unify/r/(\d+)\.([A-Z0-9.-]+)["']""", fields[0])
        pct = re.fullmatch(r"\s*([0-9.]+)%\s*", fields[1]) if len(fields) > 1 else None
        if not ticker or not pct:
            raise ValueError("持仓代码或权重格式异常")
        symbol = _listed_symbol(*ticker.groups())
        weight = float(pct.group(1))
        if symbol in weights or not 0 < weight <= 100:
            raise ValueError("持仓代码重复或权重异常")
        weights[symbol] = weight
    # Each name and the displayed total are rounded to two decimal places.
    actual = sum(weights.values())
    if not 0 < len(weights) <= 10 or actual > 100.06 or abs(actual - float(total.group(1))) > .06:
        raise ValueError("无法核对披露的前十持仓合计")
    return day.isoformat(), weights


def etf_holdings(code: str) -> tuple[str, dict[str, float]]:
    """Latest disclosed top positions as (ISO period end, {Yahoo ticker: percent}).

    Only call for explicitly configured funds. Symbols not in this report may
    still be held. A failed, stale or incomplete report raises ValueError.
    """
    code = str(code)
    if not re.fullmatch("[0-9]{6}", code):
        raise ValueError("需要六位基金代码")
    try:
        page = _read(f"https://fund.eastmoney.com/{code}.html", html=True)
        return _holdings(page, code, datetime.now(_CHINA).date())
    except _ERRORS as exc:
        raise ValueError(f"天天基金 {code} 持仓未核实") from exc
