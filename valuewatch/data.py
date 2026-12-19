"""Public, credential-free market feeds. No SMTP or portfolio inputs."""
import ast
import json
import math
import os
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo

from . import china, indices, sec

BASE = Path(__file__).parent
SH = ZoneInfo("Asia/Shanghai")
TREASURY = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
            "pages/xml?data=daily_treasury_yield_curve&field_tdr_date_value=")


def settings():
    cfg = tomllib.loads((BASE / "universe.toml").read_text())
    fields = "symbol name trade kind provider group currency param".split()
    assets = [dict(zip(fields, row, strict=True)) for row in cfg.pop("universe")]
    if len(set(a["symbol"] for a in assets)) != len(assets):
        raise ValueError("重复代码")
    for k in ("stock", "bond", "index", "drawdowns", "pe_ranks", "yield_ranks"):
        v = cfg[k]
        if len(v) != 3 or not 0 < min(v) <= max(v) <= 100 or sorted(set(v), reverse=k=="pe_ranks") != v:
            raise ValueError(k)
    if not 0 < cfg["group_cap"] <= cfg["total_cap"] <= 100 or cfg["max_names"] < 1:
        raise ValueError("风险预算")
    e = cfg.get("early")
    if e is not None and (set(e) != {"long","deep","policy","cap"}
            or any(e[k] not in ("off","watch","pilot") for k in ("long","deep","policy"))
            or type(e["cap"]) not in (int,float) or not 0 < e["cap"] <= min(.5,cfg["index"][0])):
        raise ValueError("指数预警设置有误")
    return cfg, assets


@lru_cache
def contact():
    if os.getenv("SEC_USER_AGENT"):
        return os.environ["SEC_USER_AGENT"]
    # Reuse the repository's existing EDGAR identification without importing its dependencies.
    file = BASE.parent / "datasource/src/buffett_datasource/edgar.py"
    if file.is_file():
        for stmt in ast.parse(file.read_text()).body:
            if isinstance(stmt, ast.Assign) and any(getattr(t, "id", "") == "USER_AGENT" for t in stmt.targets):
                if isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
                    return stmt.value.value
    return ""


def read(url):
    request = Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; ValueWatch/1.0)"})
    with urlopen(request, timeout=12) as r:
        return r.read(4_000_000)


def yahoo(symbol, splits=False):
    tail = quote(symbol, safe="^.") + "?range=10y&interval=1d" + ("&events=splits" if splits else "")
    for host in ("query1", "query2"):
        try:
            url = f"https://{host}.finance.yahoo.com/v8/finance/chart/" + tail
            entry = json.loads(read(url))["chart"]["result"][0]
            meta = entry["meta"]
            if meta["symbol"].upper() != symbol or meta["dataGranularity"] != "1d":
                raise ValueError
            tz = ZoneInfo(meta["exchangeTimezoneName"])
            now = datetime.now(tz)
            def iso(ts):
                return datetime.fromtimestamp(int(ts), tz).date().isoformat()
            last = (now.date() - timedelta(days=now.hour < 17)).isoformat()
            close = entry["indicators"]["quote"][0]["close"]
            prices = {iso(t): p for t, p in zip(entry["timestamp"], close, strict=True)
                      if p and math.isfinite(p) and p > 0 and iso(t) <= last}
            events = [(iso(r["date"]), r["numerator"]/r["denominator"])
                      for r in entry.get("events", {}).get("splits", {}).values()]
            if len(prices) >= 252 and not any(day > last for day, _ in events):
                return sorted(prices.items()), events
        except (OSError, LookupError, ValueError, TypeError, ArithmeticError):
            pass
        time.sleep(0.4)
    return [], []


def yield_curves(today):
    curves = {"10": {}, "20": {}}
    for year in range(today.year, today.year-6, -1):
        try:
            root = ET.fromstring(read(TREASURY + str(year)))
            for row in root.findall(".//{*}properties"):
                day = row.findtext("{*}NEW_DATE")[:10]
                if not (today - timedelta(days=1826)).isoformat() <= day <= today.isoformat():
                    continue
                for tenor in curves:
                    val = row.findtext("{*}BC_" + tenor + "YEAR")
                    if val and 0 < float(val) < 30:
                        curves[tenor][day] = float(val)
        except (OSError, ET.ParseError, ValueError, TypeError):
            continue
    return {k: sorted(v.items()) for k, v in curves.items()}


def load_asset(a, rates):
    s, provider = a["symbol"], a["provider"]
    out = {"prices": [], "warnings": []}
    try:
        if provider == "cn":
            out.update(china.fetch(s, a["kind"]))
            if len(out["prices"]) < 252:
                alt, _ = yahoo(s)
                if alt:
                    out["prices"] = alt
                    out["warnings"].append("行情改用 Yahoo")
        else:
            symbol = a["trade"] if s == "HSTECH.HK" else s
            prices, splits = yahoo(symbol, provider == "sec")
            out["prices"] = prices
            if provider == "sec" and prices:
                out.update(sec.fetch(a["param"], prices, contact(), splits=splits))
            elif provider == "world":
                out.update(indices.fetch(s))
            elif provider == "rates":
                out["rates"] = rates.result()[a["param"]]
                out["source"] = "美国财政部 " + TREASURY.split("/pages")[0]
            out["source"] = (out.get("source", "") + " Yahoo https://finance.yahoo.com/quote/" +
                             quote(symbol, safe=".")).strip()
    except Exception as exc:
        out["warnings"].append("接口异常 " + type(exc).__name__)
    return a, out


def collect(assets, today):
    with ThreadPoolExecutor(4) as pool, ThreadPoolExecutor(1) as us:
        rates = pool.submit(yield_curves, today) if any(a["provider"]=="rates" for a in assets) else None
        tasks = [(us if a["provider"]=="sec" else pool).submit(load_asset, a, rates) for a in assets]
        return [f.result() for f in tasks]
