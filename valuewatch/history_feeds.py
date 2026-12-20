"""Historical inputs for research only. Never read personal account data or today's ratios."""
import json
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

from . import china, data, indices

HK = {"^HSI", "HSTECH.HK"}
FX = {"USD": "CNY=X", "HKD": "HKD=X"}


def tradable(a):
    symbol = a["trade"]
    if symbol.isdigit():
        return symbol + (".SS" if symbol.startswith("5") else ".SZ")
    return symbol.replace(".SH", ".SS")


def currency(symbol):
    return "CNY" if symbol.endswith((".SS",".SZ")) else "HKD" if symbol.endswith(".HK") else "USD"


def treasury(end, first_year=None):
    rates = {"10": {}, "20": {}}
    for year in range(first_year or end.year-8, end.year+1):
        root = ET.fromstring(data.read(data.TREASURY + str(year)))
        for row in root.findall(".//{*}properties"):
            day = row.findtext("{*}NEW_DATE")[:10]
            if day > end.isoformat():
                continue
            for key in rates:
                value = row.findtext("{*}BC_" + key + "YEAR")
                if value and 0 < float(value) < 30:
                    rates[key][day] = float(value)
    return {k: sorted(v.items()) for k,v in rates.items()}


def cache(folder, key, loader):
    path = folder / (key + ".json")
    if path.is_file():
        return json.loads(path.read_text())
    value = loader()
    if not value:
        raise ValueError(f"No historical data for {key}")
    path.write_text(json.dumps(value, allow_nan=False), encoding="utf-8")
    return value


def prepare(folder, end, assets):
    """Make the daily input tapes once. Use a fresh cache for a new data vintage."""
    from . import history_quotes, history_us, history_cn, history_indices
    folder = Path(folder)
    folder.mkdir(exist_ok=True, parents=True)
    tickers = {tradable(a) for a in assets} | {"^NDX","^GSPC","^RUT","^HSI"} | set(FX.values())
    quotes = {s:cache(folder, "quotes-"+s, lambda: history_quotes.fetch(s)) for s in sorted(tickers)}
    inputs = {}
    rates = cache(folder, "rates-"+str(end), lambda: treasury(end))
    for a in assets:
        s, provider, ticker = a["symbol"], a["provider"], tradable(a)
        bars = quotes[ticker]
        signal = quotes.get(s,bars)["close"]
        reports, pe = {}, []
        if provider == "cn":
            series = cache(folder, "cnval-"+s, lambda: cn_prices(a, end))
            signal, pe = series[0] or signal, series[1]
            if a["kind"] == "stock":
                reports = cache(folder, "cn-"+s, lambda: history_cn.history(a))
        if provider == "sec":
            pe, reports = cache(folder, "us-"+s, lambda: history_us.history(
                a, bars["close"], bars["splits"], data.contact()))
        if provider == "world":
            if s in HK or s=="EWZ":
                pe = cache(folder, "idx-"+s, lambda: history_indices.history(s))
            else:
                pe = cache(folder, "index-"+s, lambda: indices.fetch(s)["pe_history"])
        inputs[s] = dict(asset=a, ticker=ticker, prices=signal, adjusted=bars["adjusted"], reports=reports,
                         pe_history=pe, rates=rates.get(a["param"], []))
    usd = quotes[FX["USD"]]["close"]
    hkd = dict(quotes[FX["HKD"]]["close"])
    cross = [(d, v/hkd[d]) for d,v in usd if d in hkd and 7.5 < hkd[d] < 8.1]
    return inputs, {"USD": usd, "HKD": cross}


def cn_prices(a, end):
    symbol = a["symbol"]
    if a["kind"] == "index":
        return china._index(symbol.split(".")[0],end)
    if symbol.endswith(".HK"):
        stock = symbol.split(".")[0].zfill(5)
        # The full split-adjusted quote series drives drawdowns for HK, not 320 recent bars.
        return [], china._baidu(stock, True, end)
    return china._mainland(symbol.replace(".SS",".SH"),end)
