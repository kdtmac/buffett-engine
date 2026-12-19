"""Replay reported US fundamentals on the first trading day after each filing."""
import math
import re
from datetime import date

from . import sec


def history(asset: dict, prices: list[tuple[str, float]], splits: list[tuple[str, float]],
            user_agent: str) -> tuple[list[tuple[str, float | None]], dict]:
    """Yahoo split-adjusted closes. TTM growth in decimals and FCF in USD."""
    cik = str(asset["param"]).strip().upper().removeprefix("CIK")
    agent = (user_agent or "").strip()
    if not (prices and re.fullmatch(r"[0-9]{1,10}", cik) and int(cik)
            and agent.isascii() and agent.isprintable()
            and re.search(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b", agent)):
        return [], {}
    closes = sorted((date.fromisoformat(d), float(p)) for d, p in prices)
    ratios = {(date.fromisoformat(d), float(v)) for d, v in splits}
    cutoff = closes[-1][0]
    if (len(ratios) != len(dict(ratios)) or any(d > cutoff for d, _ in ratios)
            or any(v <= 0 or not math.isfinite(v) for _, v in [*closes, *ratios])):
        return [], {}
    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"
    raw = sec._download(url, agent if " " in agent else "ValueWatch " + agent)
    if int(raw["cik"]) != int(cik):
        return [], {}
    changes = iter(sec._filings(raw["facts"]["us-gaap"], cutoff))
    pending = next(changes, None)
    book = {key: {} for key in sec._TAGS}
    pe, reports = [], {}
    end = multiple = prior_shares = None
    for day, close in closes:
        if pending and pending[0] < day:
            while pending and pending[0] < day:
                filed, updates = pending
                factor = math.prod(v for d, v in ratios if filed < d)
                for (key, start, finish), val in updates.items():
                    # Future splits only convert units to match the price series.
                    if key == "shares":
                        val *= factor
                    elif key == "eps":
                        val /= factor
                    book[key][start, finish] = val, filed
                    end = max(end or finish, finish)
                pending = next(changes, None)
            window = sec._window(book["income"], end)
            prior = window[1] if window else None
            reports[day.isoformat()] = dict(
                report_date=end.isoformat(), period="TTM",
                revenue_growth=sec._growth(book["sales"], end, prior),
                profit_growth=sec._growth(book["income"], end, prior),
                fcf=sec._fcf(book, end), previous_fcf=sec._fcf(book, prior),
            )
            net = sec._total(book["income"], window)
            span = max((s for s in book["shares"] if s[1] == end), default=None)
            multiple = None
            if span:
                shares = book["shares"][span][0]
                # Quarantine a discontinuity without erasing past observations.
                if not prior_shares or 0.70 <= shares / prior_shares <= 1.40:
                    prior_shares = shares
                    if net and net > 0:
                        multiple = shares / net
            elif net and net > 0:
                eps = sec._total(book["eps"], sec._window(book["eps"], end))
                if eps and eps > 0:
                    multiple = 1 / eps
        valid = multiple and (day - end).days <= 170
        pe.append((day.isoformat(), close * multiple if valid else None))
    return pe, reports
