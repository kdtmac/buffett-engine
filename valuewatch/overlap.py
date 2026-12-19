"""Concentration checks for 513050 and the onshore Hang Seng TECH proxy 513180."""
from datetime import date
from math import isfinite

GROUP = "中国互联网"
TECH = "HSTECH.HK"
TENCENT = "0700.HK"
NAMES = {TENCENT: "腾讯", "9988.HK": "阿里", "1810.HK": "小米", "3690.HK": "美团",
         "9999.HK": "网易", "9618.HK": "京东", "9888.HK": "百度"}


def valid(report, today):
    try:
        stamp, holdings = report
        return (0 <= (today - date.fromisoformat(stamp)).days <= 150
                and 0 < len(holdings) <= 10
                and all(isfinite(x) and x > 0 for x in holdings.values())
                and sum(holdings.values()) <= 100.06)
    except (ValueError, AttributeError, TypeError):
        return False


def shared(fund, tech, today):
    """Return shared securities and their share of 513180, never an assumed correlation."""
    if not (valid(fund, today) and valid(tech, today) and fund[0] == tech[0]
            and len(fund[1]) == len(tech[1]) == 10):
        return None
    common = sorted(fund[1].keys() & tech[1].keys(), key=fund[1].get, reverse=True)
    return common, sum(tech[1][s] for s in common)


def explain(fund, tech, today):
    result = shared(fund, tech, today)
    if result is None:
        return "两只基金缺少同一期的完整前十大持仓，不能假定它们没有重叠。"
    common, pct = result
    if not common:
        return f"{fund[0]} 两只基金前十名没有同一证券，其他持仓仍可能重复。"
    names = "、".join(NAMES.get(s, s) for s in common)
    return (f"{fund[0]} 季报 · 中概互联 513050 和恒生科技 513180 的前十大重仓中，"
            f"有 {len(common)} 只相同（{names}）。它们占 513180 的 {pct:.2f}%。"
            "这个比例只统计已披露的共同重仓。")


def stock_weight(symbol, weights, fund, tech, today):
    """Direct stock plus the portion held through each fund. Never add this to group totals."""
    w = weights.get(symbol, 0)
    if weights.get("513050") and weights.get(TECH) and shared(fund, tech, today) is None:
        return None
    for key, report in (("513050", fund), (TECH, tech)):
        if weights.get(key):
            if not valid(report, today) or symbol not in report[1]:
                return None
            w += weights[key] * report[1][symbol] / 100
    return w
