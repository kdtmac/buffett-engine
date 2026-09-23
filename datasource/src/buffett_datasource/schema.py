"""标准化财务数据模型（CanonicalFinancials）。

Python 数据层产出的 JSON 是 Go 估值引擎的唯一输入，两边的字段名必须保持一致。
所有年度序列的每个数据点都带 provenance（数据源 / 字段标签 / 报表期）。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel, Field

# 年度序列的标准 key（Go 侧 model.SeriesKey 与此一一对应）
SERIES_KEYS = [
    "revenue",                  # 营业收入
    "gross_profit",             # 毛利
    "net_income",               # 归母净利润
    "shareholders_equity",      # 股东权益
    "operating_cash_flow",      # 经营活动现金流净额
    "capex",                    # 资本开支（购建固定资产等支付，正数）
    "depreciation_amortization",  # 折旧摊销
    "long_term_debt",           # 长期债务
    "cash",                     # 现金及等价物
    "eps_diluted",              # 摊薄 EPS
    "dividends",                # 分红总额（正数）
    "working_capital",          # 营运资本（可选，用于 ΔWC）
]


class Provenance(BaseModel):
    """单个数字的出处。"""

    source: str = Field(description="数据源，如 SEC EDGAR / akshare(东财) / baostock")
    tag: str = Field(description="原始字段标签，如 us-gaap:NetIncomeLoss")
    fiscal_period: str = Field(description="报表期，如 'FY2024 10-K' 或 '2024年报'")


class DataPoint(BaseModel):
    """一个年度数据点（金额单位为公司报表币种元，EPS 为元/股）。"""

    year: int = Field(description="财年结束年份")
    value: float
    provenance: Provenance


class Price(BaseModel):
    value: float
    currency: str
    source: str
    as_of: str = Field(description="行情日期 YYYY-MM-DD")


class CanonicalFinancials(BaseModel):
    """跨市场统一的公司财务快照。"""

    schema_version: str = "1.0"
    ticker: str
    market: str = Field(description="US / CN / HK")
    company_name: str = ""
    currency: str = ""
    fetched_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")
    )
    price: Optional[Price] = None
    series: dict[str, list[DataPoint]] = Field(default_factory=dict)

    def sorted_series(self, key: str) -> list[DataPoint]:
        return sorted(self.series.get(key, []), key=lambda p: p.year)
