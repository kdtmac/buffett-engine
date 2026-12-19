"""Index-only early warnings. The regular screen and its ceilings always have priority."""
from datetime import date
from math import isfinite

BITS = {"long": 1, "deep": 2, "policy": 4}
LABELS = {"long": "多年低位", "deep": "估值最低5%", "policy": "宽松政策后仍低估"}
CHINA = {"000300.SS", "000510.SS", "^HSI", "HSTECH.HK"}


def drawdowns(prices):
    """Current loss from the closing peak, not peak-to-trough max drawdown."""
    def one(n):
        if len(prices) < n:
            return None
        window = prices[-n:]
        high, previous, stamp = 0, None, None
        for day, price in window:
            if not price or not isfinite(price) or price <= 0:
                return None
            if stamp and (day <= stamp or abs(price/previous - 1) > .35):
                return None
            if stamp and day[:7] != stamp[:7] and (date.fromisoformat(day)-date.fromisoformat(stamp)).days > 31:
                return None
            stamp, previous = day, price
            high = max(high, price)
        if (date.fromisoformat(stamp)-date.fromisoformat(window[0][0])).days > n * 1.7:
            return None
        return 100 * (1 - previous / high)
    return one(756), one(1260)


def flags(dd3, dd5, rank, policy=False):
    cheap = rank is not None and 0 <= rank <= 20
    return {"long": cheap and ((dd3 is not None and dd3 >= 30) or (dd5 is not None and dd5 >= 40)),
            "deep": cheap and rank <= 5,
            "policy": cheap and bool(policy)}


def measure(row, prices, event=None, enabled=7):
    """Overlay only validated index valuations. Input has already been cut off by date."""
    if row["kind"] != "index" or row["status"] not in ("wait", "eligible"):
        return
    if not prices or prices[-1][0] != row["asof"]:
        return
    d3, d5 = drawdowns(prices)
    policy = (event and row["symbol"] in CHINA and row["stamp"] <= row["asof"]
              and (event["published"] < row["stamp"] or
                   (event.get("before_close") and event["published"] == row["stamp"])))
    hits = flags(d3, d5, row["percentile"], policy)
    row["early"] = enabled & sum(BITS[key] for key, hit in hits.items() if hit)
    row["dd3"] = None if d3 is None else round(d3, 3)
    row["dd5"] = None if d5 is None else round(d5, 3)


def explain(row):
    labels = [LABELS[key] for key, bit in BITS.items() if row.get("early", 0) & bit]
    return "、".join(labels)


def distances(row):
    return "，".join(f"距{n}年高点跌 {row['dd'+n]:.1f}%" for n in ("3", "5")
                    if row.get("dd"+n) is not None)


def mask(cfg, mode):
    return sum(bit for key, bit in BITS.items() if cfg.get("early", {}).get(key) in mode)


def trial(row, enabled, cap):
    """Single capped position even if multiple tests fire. Never raise an existing signal."""
    if row["status"] == "wait" and row.get("early", 0) & enabled:
        row.update(probe_cap=cap, stage=1, status="eligible", reason="提前试探 · " + explain(row), next="")
