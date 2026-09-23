"""A 股数据适配器。

基本面主干：akshare 东方财富"按报告期"三表接口。akshare>=1.18 起这三个接口
是**按个股返回全部报告期**（不再是按报告期返回全市场）：
  - ak.stock_balance_sheet_by_report_em(symbol="SH600519")
  - ak.stock_profit_sheet_by_report_em(symbol="SH600519")
  - ak.stock_cash_flow_sheet_by_report_em(symbol="SH600519")
行情：baostock 日 K 最近收盘价（免费无 key）。

只保留年报行（REPORT_DATE 为 12-31）；东财接口偶发限流，每张表至多重试 3 次。
折旧摊销按现金流量表补充资料口径合成：固定资产折旧+无形资产摊销+长期待摊摊销
+使用权资产摊销。长期债务 = 长期借款 + 应付债券 + 长期应付款。
"""

from __future__ import annotations

import time
from datetime import date, timedelta

from .schema import CanonicalFinancials, DataPoint, Price, Provenance

SOURCE_EM = "akshare(东方财富)"
SOURCE_BS = "baostock"

MAX_RETRIES = 3


def _import_akshare():
    try:
        import akshare as ak  # noqa: PLC0415

        return ak
    except ImportError as e:
        raise RuntimeError(
            "未安装 akshare。请先执行: pip install akshare "
            "（或 cd datasource && pip install -e .）"
        ) from e


def _em_symbol(ticker: str) -> str:
    t = ticker.strip().upper().lstrip("SHSZBJ")
    if t.startswith("6"):
        return f"SH{t}"
    if t.startswith(("4", "8")):
        return f"BJ{t}"
    return f"SZ{t}"


def _call_sheet(func, symbol: str, label: str):
    last_err: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            return func(symbol=symbol)
        except Exception as e:  # akshare 内部异常类型不固定
            last_err = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(
        f"东财{label} symbol={symbol} 连续 {MAX_RETRIES} 次失败: {last_err}。"
        "可能原因：网络受限/东财限流/接口改版。请稍后重试。"
    )


def _annual_rows(df):
    """筛出年报行（12-31），按年份升序返回 [(year, row), ...]。"""
    out = []
    for _, row in df.iterrows():
        rd = str(row.get("REPORT_DATE", ""))[:10]
        if len(rd) == 10 and rd[5:] == "12-31":
            out.append((int(rd[:4]), row))
    out.sort(key=lambda x: x[0])
    return out


def _num(row, col: str) -> float | None:
    if col not in row.index:
        return None
    try:
        v = float(row[col])
    except (TypeError, ValueError):
        return None
    if v != v:  # NaN
        return None
    return v


def _sum_cols(row, cols: list[str]) -> tuple[float | None, str]:
    vals, used = [], []
    for c in cols:
        v = _num(row, c)
        if v is not None:
            vals.append(v)
            used.append(c)
    if not vals:
        return None, ""
    return sum(vals), "+".join(used)


def fetch(ticker: str, years: int = 12) -> CanonicalFinancials:
    """拉取 A 股标准化财务序列（最近 years 个年报）。"""
    ak = _import_akshare()
    symbol = _em_symbol(ticker)

    fin = CanonicalFinancials(ticker=ticker, market="CN", currency="CNY")

    bal = _call_sheet(ak.stock_balance_sheet_by_report_em, symbol, "资产负债表")
    pro = _call_sheet(ak.stock_profit_sheet_by_report_em, symbol, "利润表")
    cfs = _call_sheet(ak.stock_cash_flow_sheet_by_report_em, symbol, "现金流量表")

    if not pro.empty and "SECURITY_NAME_ABBR" in pro.columns:
        fin.company_name = str(pro.iloc[0]["SECURITY_NAME_ABBR"])

    min_year = date.today().year - years
    series_acc: dict[str, list[DataPoint]] = {}

    def add(key: str, year: int, value: float | None, sheet: str, tag: str) -> None:
        if value is None or year < min_year:
            return
        series_acc.setdefault(key, []).append(
            DataPoint(
                year=year,
                value=value,
                provenance=Provenance(
                    source=SOURCE_EM, tag=f"em:{sheet}.{tag}", fiscal_period=f"{year}年报"
                ),
            )
        )

    for year, row in _annual_rows(pro):
        add("revenue", year, _num(row, "TOTAL_OPERATE_INCOME") or _num(row, "OPERATE_INCOME"),
            "利润表", "TOTAL_OPERATE_INCOME")
        rev = _num(row, "TOTAL_OPERATE_INCOME") or _num(row, "OPERATE_INCOME")
        cost = _num(row, "OPERATE_COST")
        gp = (rev - cost) if (rev is not None and cost is not None) else None
        add("gross_profit", year, gp, "利润表", "TOTAL_OPERATE_INCOME-OPERATE_COST")
        add("net_income", year, _num(row, "PARENT_NETPROFIT") if _num(row, "PARENT_NETPROFIT") is not None else _num(row, "NETPROFIT"),
            "利润表", "PARENT_NETPROFIT")
        eps = _num(row, "DILUTED_EPS")
        add("eps_diluted", year, eps if eps is not None else _num(row, "BASIC_EPS"),
            "利润表", "DILUTED_EPS|BASIC_EPS")

    for year, row in _annual_rows(bal):
        add("shareholders_equity", year, _num(row, "TOTAL_PARENT_EQUITY"),
            "资产负债表", "TOTAL_PARENT_EQUITY")
        add("cash", year, _num(row, "MONETARYFUNDS"), "资产负债表", "MONETARYFUNDS")
        debt, tag = _sum_cols(row, ["LONG_LOAN", "BOND_PAYABLE", "LONG_PAYABLE"])
        add("long_term_debt", year, debt, "资产负债表", tag)

    da_cols = ["FA_IR_DEPR", "IA_AMORTIZE", "LPE_AMORTIZE", "USERIGHT_ASSET_AMORTIZE"]
    for year, row in _annual_rows(cfs):
        add("operating_cash_flow", year, _num(row, "NETCASH_OPERATE"),
            "现金流量表", "NETCASH_OPERATE")
        capex = _num(row, "CONSTRUCT_LONG_ITEM")
        if capex is None:
            capex = _num(row, "CONSTRUCT_LONG_ASSET")
        add("capex", year, abs(capex) if capex is not None else None,
            "现金流量表", "CONSTRUCT_LONG_ITEM|CONSTRUCT_LONG_ASSET")
        da, tag = _sum_cols(row, da_cols)
        add("depreciation_amortization", year, da, "现金流量表", tag)
        div = _num(row, "ASSIGN_DIVIDEND_PORFIT")
        add("dividends", year, abs(div) if div is not None else None,
            "现金流量表", "ASSIGN_DIVIDEND_PORFIT")

    fin.series = series_acc
    fin.price = _fetch_price_baostock(ticker)
    return fin


def _bs_code(ticker: str) -> str:
    t = ticker.strip()
    if t.startswith("6"):
        return f"sh.{t}"
    if t.startswith(("4", "8")):
        return f"bj.{t}"
    return f"sz.{t}"


def _fetch_price_baostock(ticker: str) -> Price | None:
    try:
        import baostock as bs  # noqa: PLC0415
    except ImportError:
        return None
    code = _bs_code(ticker)
    lg = bs.login()
    try:
        if lg.error_code != "0":
            return None
        end = date.today()
        start = end - timedelta(days=10)
        rs = bs.query_history_k_data_plus(
            code, "date,close", start_date=str(start), end_date=str(end), frequency="d"
        )
        last_date, last_close = None, None
        while rs.error_code == "0" and rs.next():
            row = rs.get_row_data()
            if row[1]:
                last_date, last_close = row[0], float(row[1])
        if last_close is None or last_close <= 0:
            return None
        return Price(
            value=last_close, currency="CNY", source=SOURCE_BS, as_of=last_date or ""
        )
    except Exception:
        return None
    finally:
        try:
            bs.logout()
        except Exception:
            pass
