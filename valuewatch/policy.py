"""China easing notices, keyed by first public announcement (not effective date).

Live feeds cover monthly LPR cuts and explicit broad RRR cuts or stock facilities on the PBOC
news front page. Historical replay uses only the dated, reviewed audit trail.
Do not infer announced action from news sentiment or an official's forecasts.
"""
from __future__ import annotations

import json
import re
from datetime import date
from html import unescape
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from . import china

EVENTS = Path(__file__).with_name("policy_events.json")
CFETS = "https://www.chinamoney.com.cn/r/cms/chinese/chinamoney/html/currency/lpr-shibor-tendays-en.html"
EASTMONEY = "https://data.eastmoney.com/cjsj/globalRateLPR.html"
PBOC = "https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html"
_ERRORS = (OSError, HTTPException, KeyError, IndexError, ValueError, TypeError, AttributeError, OverflowError)


def history():
    """Offline replay inputs only. Call recent() with the simulated report date."""
    records = json.loads(EVENTS.read_text(encoding="utf-8"))
    previous = ""
    for item in records:
        stamp = item["published"]
        url = urlsplit(item["source"])
        if (date.fromisoformat(stamp).isoformat() != stamp or stamp <= previous
                or not item["title"].strip() or url.scheme != "https"
                or not (url.hostname or "").endswith((".gov.cn", ".chinamoney.com.cn"))):
            raise ValueError("Invalid or duplicate policy announcement")
        previous = stamp
    return records


def recent(events, today: date, days=30):
    """Return only the latest prior notice. An 08:17 alert cannot see today's decision."""
    eligible = (e for e in events if 1 <= (today - date.fromisoformat(e["published"])).days <= days)
    return max(eligible, key=lambda e: e["published"], default=None)


def _cfets():
    raw = china._read(CFETS, html=True)
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw, re.S | re.I):
        cells = [unescape(re.sub(r"<[^>]*>", "", cell)).strip()
                 for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S | re.I)]
        if len(cells) == 3 and re.fullmatch(r"\d{4}-\d\d-\d\d", cells[0]):
            yield cells


def _eastmoney():
    reply = china._read(china._VAL, dict(reportName="RPTA_WEB_RATE", columns="ALL",
                                        sortColumns="TRADE_DATE", sortTypes="-1", pageNumber=1,
                                        pageSize=5, source="WEB", client="WEB"))
    for row in reply["result"]["data"]:
        yield row["TRADE_DATE"].split()[0], row["LPR1Y"], row["LPR5Y"]


def _rrr_cut(today):
    """Only explicit decisions in dated PBOC listings. A URL may predate publication."""
    raw = china._read(PBOC, html=True)
    dates, cuts = [], []
    # Match the displayed date immediately after each link, never the first date
    # in its title (usually the effective date) or another article's dateline.
    rows = re.finditer(
        r"""<a\b[^>]*?\bhref\s*=\s*["']([^"']+)["'][^>]*>((?:(?!</a>).)*)</a>"""
        r"""(?:\s|&nbsp;|<(?!a\b)[^>]+>)*(\d{4}-\d\d-\d\d)""", raw, re.I | re.S)
    for match in rows:
        link, label, stamp = match.groups()
        url = urljoin(PBOC, unescape(link))
        if not re.fullmatch(r"https?://www\.pbc\.gov\.cn/goutongjiaoliu/113456/113469/\d+/index\.html", url):
            continue
        day = date.fromisoformat(stamp)
        if day >= today:
            continue
        dates.append(day)
        title = re.sub(r"\s+", "", unescape(re.sub(r"<[^>]*>", "", label)))
        if re.fullmatch(r"中国人民银行决定(?:于\d{4}年\d{1,2}月\d{1,2}日)?(?:下调|降低)金融机构(?:人民币)?存款准备金率", title):
            category = "rrr"
        elif re.fullmatch(r"中国人民银行(?:决定)?(?:设立|创设|正式启动)(?:证券、基金、保险公司互换便利|股票回购增持再贷款)", title):
            category = "equity"
        else:
            continue
        cuts.append(dict(published=stamp, title=title, source=url.replace("http:", "https:", 1), feed=category))
    if not dates or (today - max(dates)).days > 14:
        raise ValueError("No recent dated PBOC announcements")
    return recent(cuts, today)


def _latest_cut(rows, today, source):
    observed = {}
    for stamp, one, five in rows:
        day = date.fromisoformat(stamp)
        if day >= today:
            continue
        rates = (float(one), float(five))
        if (isinstance(one, bool) or isinstance(five, bool)
                or day.day < 20 or day.day > 28 or not 0 < rates[0] <= rates[1] < 12
                or any(abs(v * 20 - round(v * 20)) > 1e-6 for v in rates)
                or observed.get(day, rates) != rates):
            raise ValueError("Invalid LPR row")
        observed[day] = rates
    if len(observed) < 2:
        raise ValueError("No comparable LPR releases")
    last, prior = sorted(observed, reverse=True)[:2]
    if ((today - last).days > 35 or 12*(last.year-prior.year)+last.month-prior.month != 1
            or (today.day > 20 and last.month != today.month)):
        # If the 20th was not a business day, wait for the delayed observation.
        raise ValueError("Stale LPR series")
    current, before = observed[last], observed[prior]
    if (today - last).days > 30 or current == before or any(v > old for v, old in zip(current, before)):
        return None
    title = "、".join(f"{term} LPR 降至 {v:.2f}%" for term, v, old in
                     zip(("一年期", "五年期以上"), current, before) if v < old)
    return dict(published=last.isoformat(), title=title, source=source, before_close=True,
                feed="lpr" if source == CFETS else "backup")


def carry(previous, today):
    """Retain only a feed enum and date when the notice scrolls off the front page."""
    feed, stamp = previous.get("policy_feed"), previous.get("policy_date")
    labels = {"rrr": ("央行宣布普遍降准", PBOC), "equity": ("央行宣布股票市场支持工具", PBOC),
              "lpr": ("贷款市场报价利率下调", CFETS), "backup": ("贷款市场报价利率下调", EASTMONEY)}
    if feed not in labels or not stamp or not stamp < previous.get("date", "") < today.isoformat():
        return None
    title, source = labels[feed]
    return recent([dict(published=stamp, feed=feed, title=title+"（沿用此前记录）",
                        source=source, before_close=feed in ("lpr", "backup"))], today)


def live(today: date):
    """Return known notices and a human-readable feed warning. No network for backtests."""
    warnings = []
    try:
        events = [e for e in history() if e["published"] < today.isoformat()]
    except _ERRORS:
        events = []
        warnings.append("人工核验的政策记录不可用")
    for fetch, source in ((_cfets, CFETS), (_eastmoney, EASTMONEY)):
        try:
            cut = _latest_cut(fetch(), today, source)
        except _ERRORS:
            continue
        if cut and all(e["published"] != cut["published"] for e in events):
            events.append(cut)
        break
    else:
        warnings.append("最新 LPR 未能核实")
    try:
        cut = _rrr_cut(today)
        if cut and all(e["published"] != cut["published"] for e in events):
            events.append(cut)
    except _ERRORS:
        warnings.append("央行降准及股市支持工具公告未能在线核实")
    return sorted(events, key=lambda e: e["published"]), "。".join(warnings)
