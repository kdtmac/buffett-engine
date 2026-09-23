"""SEC EDGAR 数据适配器（美股基本面主干）。

- ticker→CIK: https://www.sec.gov/files/company_tickers.json
- 公司财务事实: https://data.sec.gov/api/xbrl/companyfacts/CIK##########.json
- 限速: SEC 要求 ≤10 req/s，且必须带声明身份的 User-Agent。
- 同一概念常有新旧多个 us-gaap 标签并存（如 Revenues 与
  RevenueFromContractWithCustomerExcludingAssessedTax），本模块对每个概念
  维护候选标签列表，并选取"最长连续年度序列"的标签。

年度点筛选规则：form=10-K 且 fp=FY，且报告区间长度 ≥300 天（排除季度/半年）。
同一财年多次披露时取 filing 日期最新的一次。
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import requests

from . import store
from .schema import CanonicalFinancials, DataPoint, Price, Provenance

# SEC 要求自动化工具在 UA 中声明身份与联系方式。
# 注意：实测含 "github.com" 的 UA 会被 SEC 边缘网络以 "Undeclared Automated Tool" 拒绝(403)，
# 因此采用不含 URL 的声明式 UA。
USER_AGENT = "kdtmac buffett-engine/0.1 (contact: chenyf@inesa.com)"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
MIN_REQUEST_INTERVAL = 0.12  # 秒，保守低于 10 req/s 上限

SOURCE = "SEC EDGAR"

# 概念 → us-gaap 候选标签（按偏好排序，再按序列长度择优）
TAG_CANDIDATES: dict[str, list[str]] = {
    "revenue": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "RevenueFromContractWithCustomerIncludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ],
    "gross_profit": ["GrossProfit"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "shareholders_equity": [
        "StockholdersEquity",
        "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    ],
    "operating_cash_flow": ["NetCashProvidedByUsedInOperatingActivities"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment"],
    "depreciation_amortization": [
        "DepreciationDepletionAndAmortization",
        "DepreciationAmortizationAndAccretionNet",
        "Depreciation",
    ],
    "long_term_debt": ["LongTermDebt", "LongTermDebtNoncurrent"],
    "cash": ["CashAndCashEquivalentsAtCarryingValue"],
    "eps_diluted": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "dividends": [
        "PaymentsOfDividends",
        "PaymentsOfDividendsCommonStock",
        "PaymentsOfDividendsAndDividendEquivalentsOnCommonStockAndRestrictedStockUnits",
    ],
    "working_capital": ["WorkingCapital"],
}

# 存量（instant）概念：余额类，期末值；流量概念需要过滤区间长度
INSTANT_KEYS = {"shareholders_equity", "long_term_debt", "cash", "working_capital"}

# 股息在现金流量表中为支付额（负值），披露口径统一取绝对值
ABS_KEYS = {"capex", "dividends"}


@dataclass
class _Session:
    session: requests.Session
    last_request_at: float = 0.0

    def get_json(self, url: str) -> dict | list:
        wait = MIN_REQUEST_INTERVAL - (time.monotonic() - self.last_request_at)
        if wait > 0:
            time.sleep(wait)
        resp = self.session.get(url, timeout=30)
        self.last_request_at = time.monotonic()
        resp.raise_for_status()
        return resp.json()


def _new_session() -> _Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    })
    return _Session(session=s)


def _tickers_cache_path() -> Path:
    return store.cache_root() / "us" / "_company_tickers.json"


def resolve_cik(client: _Session, ticker: str) -> tuple[str, str, str]:
    """ticker → (cik10, company_name, title)。映射表本地缓存 24h。"""
    cache = _tickers_cache_path()
    data = None
    if cache.exists() and (time.time() - cache.stat().st_mtime) < 86400:
        data = json.loads(cache.read_text(encoding="utf-8"))
    if data is None:
        data = client.get_json(TICKERS_URL)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(data), encoding="utf-8")
    target = ticker.upper()
    for row in data.values():
        if str(row.get("ticker", "")).upper() == target:
            return f"{int(row['cik_str']):010d}", row.get("title", ""), target
    raise LookupError(f"EDGAR 中找不到 ticker={target} 的 CIK 映射")


def _is_annual_duration(point: dict) -> bool:
    start, end = point.get("start"), point.get("end")
    if not start or not end:
        return True
    try:
        d0 = date.fromisoformat(start)
        d1 = date.fromisoformat(end)
    except ValueError:
        return True
    return (d1 - d0).days >= 300


def _extract_tag_series(facts: dict, tag: str, key: str) -> dict[int, DataPoint]:
    """从 companyfacts 的某个 us-gaap 标签中抽取年度序列。

    返回 {财年结束年份: DataPoint}。flow 概念只保留 form=10-K、fp=FY、区间≥300天
    的点；instant 概念保留 10-K/10-K-A 的期末值。同一财年取 filed 最新。
    """
    concept = facts.get("facts", {}).get("us-gaap", {}).get(tag)
    if not concept:
        return {}
    points: dict[int, tuple[str, DataPoint]] = {}  # year -> (filed, point)
    for unit_points in concept.get("units", {}).values():
        for p in unit_points:
            form = p.get("form", "")
            if form not in ("10-K", "10-K-A"):
                continue
            if key not in INSTANT_KEYS:
                if p.get("fp") != "FY" or not _is_annual_duration(p):
                    continue
            end = p.get("end") or ""
            try:
                year = date.fromisoformat(end).year
            except ValueError:
                continue
            value = p.get("val")
            if value is None:
                continue
            if key in ABS_KEYS:
                value = abs(value)
            filed = p.get("filed", "")
            fy = p.get("fy", year)
            dp = DataPoint(
                year=year,
                value=float(value),
                provenance=Provenance(
                    source=SOURCE,
                    tag=f"us-gaap:{tag}",
                    fiscal_period=f"FY{fy} {form}",
                ),
            )
            if year not in points or filed > points[year][0]:
                points[year] = (filed, dp)
    return {y: dp for y, (_, dp) in points.items()}


def _consecutive_ending_at(series: dict[int, DataPoint], end_year: int) -> int:
    n = 0
    while end_year - n in series:
        n += 1
    return n


def _pick_series(facts: dict, key: str) -> list[DataPoint]:
    """在所有候选标签中选取年度序列。

    同一概念常有新旧标签并存（旧标签覆盖早年、新标签覆盖近年）。
    第一优先：序列必须尽可能覆盖全局最新财年；第二优先：以最新财年为终点
    向前的连续年数最多；第三优先：总年数最多。
    """
    candidates: list[dict[int, DataPoint]] = []
    for tag in TAG_CANDIDATES.get(key, []):
        series = _extract_tag_series(facts, tag, key)
        if series:
            candidates.append(series)
    if not candidates:
        return []
    global_max = max(max(s) for s in candidates)

    def score(series: dict[int, DataPoint]) -> tuple[int, int, int]:
        latest = max(series)
        return (
            1 if latest == global_max else 0,
            _consecutive_ending_at(series, latest),
            len(series),
        )

    best = max(candidates, key=score)
    return [best[y] for y in sorted(best)]


def _fetch_price(ticker: str) -> Price | None:
    """行情：优先 Alpha Vantage（配置了 ALPHA_VANTAGE_KEY 时），
    否则用 akshare 新浪美股日线（大陆网络可用，免费无 key）。
    注：stooq 已返回 PoW 反爬挑战页，弃用。失败返回 None。"""
    key = os.environ.get("ALPHA_VANTAGE_KEY")
    if key:
        try:
            resp = requests.get(
                "https://www.alphavantage.co/query",
                params={
                    "function": "GLOBAL_QUOTE",
                    "symbol": ticker,
                    "apikey": key,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=20,
            )
            resp.raise_for_status()
            quote = resp.json().get("Global Quote", {})
            close = float(quote.get("05. price", 0) or 0)
            if close > 0:
                return Price(
                    value=close,
                    currency="USD",
                    source="Alpha Vantage",
                    as_of=quote.get("07. latest trading day", ""),
                )
        except Exception:
            pass
    try:
        import akshare as ak  # noqa: PLC0415

        df = ak.stock_us_daily(symbol=ticker.upper(), adjust="")
        if df is None or df.empty:
            return None
        last = df.iloc[-1]
        close = float(last["close"])
        if close <= 0:
            return None
        d = last["date"]
        return Price(
            value=close,
            currency="USD",
            source="akshare(新浪美股日线)",
            as_of=d.strftime("%Y-%m-%d") if hasattr(d, "strftime") else str(d),
        )
    except Exception:
        return None


def fetch(ticker: str) -> CanonicalFinancials:
    """拉取指定美股的标准化财务序列。"""
    client = _new_session()
    cik, name, sym = resolve_cik(client, ticker)
    facts = client.get_json(COMPANYFACTS_URL.format(cik=cik))

    currency = "USD"
    ni = facts.get("facts", {}).get("us-gaap", {}).get("NetIncomeLoss", {})
    units = list(ni.get("units", {}).keys())
    if units:
        currency = units[0]

    fin = CanonicalFinancials(
        ticker=sym,
        market="US",
        company_name=facts.get("entityName") or name,
        currency=currency,
    )

    for key in TAG_CANDIDATES:
        series = _pick_series(facts, key)
        if series:
            fin.series[key] = series

    fin.price = _fetch_price(sym)
    return fin
