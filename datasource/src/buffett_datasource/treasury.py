"""10 年期国债收益率锚的读取。

规则（与 config/default.yaml 保持一致）：
- 美股用美国 10Y，A 股/港股用中国 10Y；
- 环境变量 BUFFETT_TREASURY_US / BUFFETT_TREASURY_CN / BUFFETT_TREASURY_HK 可覆盖；
- 默认值与引擎 config/default.json 相同，单纯用于数据层在报告/摘要中展示。
"""

from __future__ import annotations

import os

DEFAULTS = {"US": 0.030, "CN": 0.018, "HK": 0.018}


def treasury_yield(market: str) -> float:
    env_key = f"BUFFETT_TREASURY_{market.upper()}"
    if env_key in os.environ:
        return float(os.environ[env_key])
    return DEFAULTS.get(market.upper(), 0.03)
