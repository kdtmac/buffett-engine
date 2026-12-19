"""Index estimates from public pages, never forward P/E or a country proxy for a named index.

World PE Ratio uses ETF holdings. Use the published monthly series for the
percentile, not one provider's current level against another's history. Historical
months are stamped at month-end, not the chart's first-of-month x coordinate.
This is a research series, not a vintage archive of publication times.
"""
from __future__ import annotations

import calendar
import html
import re
from datetime import date, datetime, timezone
from http.client import HTTPException
from urllib.request import Request, urlopen

# Each explicit mapping is verified again against the ticker shown on the page.
_BENCHMARKS = {"^NDX": "QQQ", "^GSPC": "SPY", "^DJI": "DIA", "^RUT": "IWM"}
_WPE = {
    "QQQ": "index/nasdaq-100", "SPY": "index/sp-500",
    "DIA": "index/dow-jones", "IWM": "index/russell-2000",
    "VTI": "area/united-states", "VT": "area/all-world", "URTH": "area/msci-world",
    "EFA": "area/developed-ex-us", "VGK": "area/europe", "EEM": "area/emerging-markets",
    "EWJ": "area/japan", "INDA": "area/india", "FXI": "area/china", "EWH": "area/hong-kong",
    "EWG": "area/germany", "EWU": "area/united-kingdom", "EWQ": "area/france",
    "EWL": "area/switzerland", "EWA": "area/australia", "EWC": "area/canada",
    "EWT": "area/taiwan", "EWY": "area/south-korea", "EWZ": "area/brazil",
}
_BACKUP = {"QQQ": "nasdaq100", "SPY": "sp500"}
_HK = {"^HSI": "HSI", "^HSCE": "HSCE", "^HSCEI": "HSCE",
       "HSTECH.HK": "HSTECH", "^HSTECH": "HSTECH"}


def _download(url):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ValueWatch/1.0)"})
    with urlopen(req, timeout=13) as page:
        return page.read(2_000_000).decode("utf-8")


def _text(raw):
    visible = re.sub(r"(?is)<(style|script)\b.*?</\1>", " ", raw)
    return " ".join(html.unescape(re.sub("<[^>]+>", " ", visible)).split())


def _checked(asof, pe, rank, today, *, years=10, history=None):
    if not 0 <= (today - asof).days <= 10:
        raise ValueError("日期过期或超前")
    # Index-level ratios far outside the ordinary range need independent review.
    if not 3 <= pe <= 150 or not 0 <= rank <= 100:
        raise ValueError("估值异常")
    return dict(pe_history=history or [], pe_percentile=rank, pe_asof=asof.isoformat(),
                pe=pe, pe_years=years, warnings=[])


def _world(raw, ticker, today):
    visible = _text(raw)
    header = re.search(r"\bis (\d+(?:\.\d+)?)\s*, calculated on (\d{1,2}) ([A-Za-z]+) (\d{4})", visible)
    if not header or f"P/E Ratio is calculated on the {ticker} Etf".lower() not in visible.lower():
        raise ValueError("ETF 或字段不匹配")
    pe, day, month, year = header.groups()
    months = "January February March April May June July August September October November December"
    asof = date(int(year), months.split().index(month) + 1, int(day))
    data = re.search(r"\bdetailPE_data\s*=\s*\[([^;]+)\]\s*;", raw)
    if not data:
        raise ValueError("无历史曲线")
    history = []
    for y, m, value in re.findall(
        r"\[\s*Date\.UTC\((\d{4}),\s*(\d{1,2}),\s*1\),\s*(\d+(?:\.\d+)?)\s*\]",
        data[1],
    ):
        y, m, value = int(y), int(m) + 1, float(value)
        if value <= 0 or m > 12:
            continue
        stamp = asof if (y, m) == (asof.year, asof.month) else date(y, m, calendar.monthrange(y, m)[1])
        if history and history[-1][0][:7] >= stamp.isoformat()[:7]:
            raise ValueError("月份重复或逆序")
        history.append((stamp.isoformat(), value))
    if not history or history[-1][0] != asof.isoformat() or abs(history[-1][1] - float(pe)) > 0.011:
        raise ValueError("最新读数与曲线不一致")
    recent = [p for d, p in history if d[:7] > f"{asof.year - 10:04d}-{asof.month:02d}"]
    if len(recent) < 114:  # 95% of a decade of monthly observations
        raise ValueError("十年样本不足")
    if not 0.6 <= recent[-1] / recent[-2] <= 1.7:
        raise ValueError("相邻月份异常跳变")
    rank = 100 * sum(v <= recent[-1] for v in recent) / len(recent)
    return _checked(asof, recent[-1], rank, today, history=history[-240:])


def _mirror(raw, ticker, today):
    """Backup reads only the explicit trailing ETF row sourced from World PE Ratio."""
    row = re.search(
        rf"滚动市盈率（TTM）\s*按跟踪ETF（{ticker}）.{{0,80}}?World PE Ratio · "
        r"(\d{4}-\d\d-\d\d) ([\d.]+) ([\d.]+)%",
        _text(raw),
    )
    if not row:
        raise ValueError("无滚动市盈率")
    return _checked(date.fromisoformat(row[1]), float(row[2]), float(row[3]), today)


def _stockcheck(raw, code, today):
    # HSTECH launched in 2020. Avoid mixing backfilled and live history.
    text = _text(raw)
    row = re.search(rf"截至 (\d{{4}}-\d\d-\d\d) 交易日，[^。]{{1,64}}（{code}）市盈率 PE 为 ([\d.]+)x", text)
    ranks = re.search(r"3年分位 5年分位 10年分位 20年分位 市盈率 PE "
                      r"([\d.]+) [\d.]+% ([\d.]+)% ([\d.]+)%", text)
    if not row or not ranks or float(row[2]) != float(ranks[1]):
        raise ValueError("指数或分位表不匹配")
    years = 5 if code == "HSTECH" else 10
    pct = float(ranks[2 if years == 5 else 3])
    return _checked(date.fromisoformat(row[1]), float(row[2]), pct, today, years=years)


def fetch(symbol: str) -> dict:
    """An unverified valuation is missing, never substituted with a zero percentile."""
    ticker = _BENCHMARKS.get(symbol, symbol)
    today = datetime.now(timezone.utc).date()
    feeds = []
    if ticker in _WPE:
        feeds.append((_world, ticker, f"World PE Ratio · {ticker} 持仓月度估值",
                      f"https://worldperatio.com/{_WPE[ticker]}/"))
        if ticker in _BACKUP:
            feeds.append((_mirror, ticker, f"World PE Ratio · {ticker} 转载",
                          f"https://www.gjdrb.com/meigu/{_BACKUP[ticker]}"))
    elif symbol in _HK:
        code = _HK[symbol]
        feeds.append((_stockcheck, code, "股查查 · 指数 PE 周度分位",
                      f"https://www.getstockcheck.com/zh/index/{code}.HK/"))
    else:
        return {"pe_history": [], "warnings": ["暂无对应指数估值源"]}
    failures = []
    for parser, code, label, url in feeds:
        try:
            result = parser(_download(url), code, today)
        except (OSError, HTTPException, ValueError, ArithmeticError) as error:
            failures.append(str(error) if type(error) is ValueError else type(error).__name__)
            continue
        result["source"] = f"{label} {url}"
        if failures:
            result["warnings"].append("指数估值改用同源备用快照")
        return result
    return {"pe_history": [], "source": f"{feeds[0][2]} {feeds[0][3]}",
            "warnings": ["指数估值缺失，" + " / ".join(failures)]}
