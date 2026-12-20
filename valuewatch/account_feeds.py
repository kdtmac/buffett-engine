"""Seven years of daily screens, including *non*-orders for the opportunity audit."""

from datetime import date
from pathlib import Path
from . import backtest as bt, data, history_feeds as feeds, history_cn, strategy

START, END = "2019-12-18", "2026-12-18"


def load(folder):
    cfg, assets = data.settings()
    folder = Path(folder)
    end = date.fromisoformat(END)
    inputs, fx = feeds.prepare(folder, end, assets)
    old_rates = {"10": [], "20": []}
    for year in range(2014, 2018):
        batch = feeds.cache(
            folder, "us-treasury-" + str(year), lambda: feeds.treasury(date(year, 12, 31), year)
        )
        for tenor in old_rates:
            old_rates[tenor].extend(batch[tenor])
    for symbol, item in inputs.items():
        a = item["asset"]
        if a["kind"] == "bond":
            item["rates"] = sorted(dict(old_rates[a["param"]] + item["rates"]).items())
        if a["kind"] == "stock" and a["provider"] == "cn":
            reports = feeds.cache(
                folder, "long-cn-" + symbol, lambda: history_cn.history(a, through=end, first_year=2019)
            )
            item["reports"] = {d: r for d, r in reports.items() if r["date_basis"] == "notice"}
    px = bt.yuan_prices(inputs, fx, START, END)
    return cfg, inputs, px


def deterioration(payload, morning):
    """Only verified fundamental breaks. Missing or stale data alone never forces a sale."""
    if not 0 <= strategy.age(payload.get("report_date"), morning) <= 170:
        return False
    if any(
        payload.get(key) is not None and payload[key] <= floor
        for key, floor in (
            ("profit_growth", -0.15),
            ("revenue_growth", -0.05),
            ("operating_cash_growth", -0.30),
        )
    ):
        return True
    cur, old = payload.get("fcf"), payload.get("previous_fcf")
    return cur is not None and (cur <= 0 or (old is not None and old > 0 and cur <= 0.7 * old))


def screens(cfg, inputs, lag=0):
    tape = {}

    def observe(day, r, payload):
        broken = r["kind"] == "stock" and deterioration(payload, date.fromisoformat(day) + bt.DAY)
        tape.setdefault(day, {})[r["symbol"]] = dict(
            stage=r["stage"],
            dd=r["dd"],
            rank=r["percentile"],
            status=r["status"],
            early=r.get("early", 0),
            broken=broken,
            reason=r["reason"],
            stamp=r["stamp"],
            report=payload.get("report_date", ""),
        )

    signals, stats = bt.signals(inputs, START, END, cfg, lag, warnings=True, observer=observe)
    formal = {day: [r for r in rows if r["stage"]] for day, rows in signals.items()}
    return formal, tape, stats
