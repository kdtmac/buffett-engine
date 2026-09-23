"""港股数据适配器（akshare 东方财富）。

- 财报：ak.stock_financial_hk_report_em(stock="00700", symbol="资产负债表", indicator="年度")
  注意：港股有不少公司只披露半年报，年度序列可能稀疏，引擎侧按"可容忍下限"处理。
- 行情：ak.stock_hk_hist(symbol="00700", period="daily", adjust="") 最近收盘价。
"""

from __future__ import annotations

from .china import _import_akshare
from .schema import CanonicalFinancials, DataPoint, Price, Provenance

SOURCE_HK = "akshare(东方财富-港股)"

REPORT_MAP = {
    ("利润表", "股东应占溢利"): "net_income",
    ("利润表", "营业额"): "revenue",
    ("资产负债表", "股东权益"): "shareholders_equity",
    ("资产负债表", "非流动负债"): "long_term_debt",
    ("资产负债表", "现金及现金等价物"): "cash",
    ("现金流量表", "经营业务产生之现金流入净额"): "operating_cash_flow",
    ("现金流量表", "购买固定资产"): "capex",
}


def fetch(ticker: str) -> CanonicalFinancials:
    ak = _import_akshare()
    fin = CanonicalFinancials(ticker=ticker, market="HK", currency="HKD")

    for (sheet, item), key in REPORT_MAP.items():
        try:
            df = ak.stock_financial_hk_report_em(
                stock=ticker, symbol=sheet, indicator="年度"
            )
        except Exception as e:
            raise RuntimeError(
                f"东财港股财报接口失败 sheet={sheet}: {e}。请稍后重试。"
            ) from e
        if df is None or df.empty or "STD_ITEM_NAME" not in df.columns:
            continue
        rows = df[df["STD_ITEM_NAME"] == item]
        if rows.empty:
            continue
        row = rows.iloc[0]
        points: dict[int, DataPoint] = {}
        for col in df.columns:
            if len(col) == 8 and col.isdigit():  # 如 20241231
                try:
                    value = float(row[col])
                except (TypeError, ValueError):
                    continue
                year = int(col[:4])
                if key == "capex":
                    value = abs(value)
                points[year] = DataPoint(
                    year=year,
                    value=value,
                    provenance=Provenance(
                        source=SOURCE_HK,
                        tag=f"emhk:{sheet}.{item}",
                        fiscal_period=f"{year}年报",
                    ),
                )
        if points:
            fin.series[key] = [points[y] for y in sorted(points)]

    fin.price = _fetch_price_hk(ak, ticker)
    return fin


def _fetch_price_hk(ak, ticker: str) -> Price | None:
    try:
        df = ak.stock_hk_hist(symbol=ticker, period="daily", adjust="")
        if df is None or df.empty:
            return None
        last = df.iloc[-1]
        close = float(last["收盘"])
        if close <= 0:
            return None
        return Price(
            value=close, currency="HKD", source=SOURCE_HK, as_of=str(last["日期"])
        )
    except Exception:
        return None
