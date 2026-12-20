"""Full-account research with frozen baseline, managed variants and dated benchmarks."""

import argparse
import csv
from collections import Counter
from datetime import date
from pathlib import Path

from . import account_feeds as feeds, backtest as bt
from .account import account, fund, CORE_NAMES, QQQ
from .account_feeds import START, END

# The core is excluded from position-count and sector limits on the active sleeve.
MODES = {
    "original": {},
    "active_only": dict(exit_after=252),
    "qqq75": dict(core=0.75, active=False),
    "qqq85": dict(core=0.85, active=False),
    "hold": dict(core=0.75, exclude=CORE_NAMES),
    "managed": dict(core=0.75, exclude=CORE_NAMES, exit_after=252),
    "stack_us": dict(core=0.75, exclude={QQQ}, exit_after=252),
}
FUNDS = {
    "qqq": (QQQ, 1),
    "spread12": (QQQ, 12),
    "spread_all": (QQQ, "all"),
    "voo": ("^GSPC", 1),
    "vt": ("VT", 1),
    "balanced": ("VT", 1),
    "csi": ("000300.SS", 1),
}


def write(folder, name, rows):
    rows = list(rows)
    fields = list(dict.fromkeys(k for r in rows for k in r))
    with (folder / (name + ".csv")).open("w", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        out.writeheader()
        for r in rows:
            out.writerow({k: round(v, 8) if isinstance(v, float) else v for k, v in r.items()})


def models(px, sig, tape, cfg, start, end, payroll=False, subset=None, detail=True):
    results = {}
    for key, kw in MODES.items():
        if not subset or key in subset:
            results[key] = account(px, sig, tape, cfg, start, end, **kw, detail=detail, payroll=payroll)
    for key, (s, n) in FUNDS.items():
        if (payroll and (n != 1 or key == "balanced")) or (subset and key not in subset):
            continue
        results[key] = fund(px, start, end, s, n, payroll=payroll, balanced=key == "balanced")
    return results


def windows(px, sig, tape, cfg):
    """Overlapping windows with $1 at inception, no remaining positions carried in."""
    for years in (3, 5):
        for offset in range(0, 85 - years * 12):
            y, m = divmod(2019 * 12 + 11 + offset, 12)
            start, end = str(date(y, m + 1, 18)), str(date(y + years, m + 1, 18))
            results = models(
                px,
                sig,
                tape,
                cfg,
                start,
                end,
                subset=("managed", "original", "hold", "qqq", "qqq75", "qqq85", "voo", "spread_all"),
                detail=False,
            )
            yield dict(
                years=years,
                start=start,
                end=end,
                **{k: r["stats"]["ret"] for k, r in results.items()},
                managed_mdd=results["managed"]["stats"]["mdd"],
                qqq_mdd=results["qqq"]["stats"]["mdd"]
            )


def shocks(px, sig, tape, cfg, late):
    checks = {
        "baseline": {},
        "fee_30bp": {"fee": 0.003},
        "exit_126": {"exit_after": 126},
        "exit_504": {"exit_after": 504},
        "one_more_close": {"delay": 2},
        "cash_2pct": {"carry": 0.02},
        "world_pe_lag7": {},
    }
    for key, args in checks.items():
        rows, observations = (sig, tape) if key != "world_pe_lag7" else late
        test = {**MODES["managed"], **args}
        result = account(px, rows, observations, cfg, START, END, **test)
        st = result["stats"]
        costs = {k: v for k, v in args.items() if k in ("fee", "carry")}
        controls = [
            account(px, rows, observations, cfg, START, END, **MODES[mode], **costs)["stats"]["ret"]
            for mode in ("qqq75", "qqq85")
        ]
        yield dict(
            scenario=key,
            ret=st["ret"],
            annual=st["annual"],
            mdd=st["mdd"],
            qqq75=controls[0],
            qqq85=controls[1],
            closed=st["closed"],
            csi_2024=next(
                (
                    e["ret"]
                    for e in result["episodes"]
                    if e["symbol"] == "000300.SS" and e["entry"].startswith("2024")
                ),
                None,
            ),
        )


def lagged(inputs, cfg, sig, tape, delayed=None):
    world = {s: i for s, i in inputs.items() if i["asset"]["provider"] == "world"}
    lag, time, _ = delayed or feeds.screens(cfg, world, lag=7)
    return (
        {day: [r for r in rows if r["symbol"] not in world] + lag.get(day, []) for day, rows in sig.items()},
        {
            day: {**{s: r for s, r in row.items() if s not in world}, **time.get(day, {})}
            for day, row in tape.items()
        },
    )


def lots(result, px, fee=0.001):
    """Isolated trade comparison. Each tranche instead buys QQQ at or after the actual fill."""
    q = bt.Series(px[QQQ].items())

    def mark(day):
        return next(q.values[d] for d in q.days if d >= day)

    for e in result["episodes"]:
        s, a, b = e["symbol"], e["entry"], e["exit"] or END
        buys = [t for t in result["ledger"] if t["symbol"] == s and a <= t["day"] <= b and t["value"] > 0]
        alt = sum(t["value"] / mark(t["day"]) for t in buys) * mark(b) * (1 - fee if e["exit"] else 1.0)
        assert abs(e["total"] - sum(t["value"] + t["cost"] for t in buys)) < 1e-8
        yield dict(
            symbol=s,
            entry=a,
            exit=e["exit"],
            reason=e["reason"],
            buys=e["adds"],
            capital=e["total"],
            peak_weight=e["weight_max"],
            ret=e["ret"],
            pnl=e["pnl"],
            worst_from_first=e["low"],
            qqq_same_dates=alt / e["total"] - 1,
            excess_pnl=e["value"] - alt,
        )


def score(s, day, result, days, i):
    near = set(days[i - 21 : i + 22])
    hits = [t["day"] for t in result["ledger"] if t["symbol"] == s and t["value"] > 0 and t["day"] in near]
    hold = result["positions"].get(day, {}).get(s, 0.0)
    return ("buy" if hits else "held" if hold else "miss", hold, " ".join(hits))


def rebounds(inputs, px, tape, models):
    """Ex-post diagnostic. Never called by a screen. Eligible in the audit even if data were missing."""
    for s, item in inputs.items():
        if item["asset"]["kind"] not in ("index", "stock"):
            continue
        # The annual low uses the tradeable instrument, adjusted for distributions.
        # Earlier years' holiday and issuer calendars must not become signals.
        quotes = sorted((d, x) for d, x in item["adjusted"] if d <= END)
        days = [d for d, x in quotes]
        for year in range(2020, 2026):
            year_ids = [n for n, d in enumerate(days) if d[:4] == str(year)]
            if len(year_ids) < 220:
                continue
            i = min(year_ids, key=lambda n: quotes[n][1])
            day, value = quotes[i]
            if i < 251 or i + 252 >= len(days) or day not in px[s]:
                continue
            dd = 1 - value / max(x for d, x in quotes[i - 251 : i + 1])
            move = px[s][days[i + 252]] / px[s][day] - 1
            if dd < 0.25 or move < 0.30:
                continue
            obs = tape.get(day, {}).get(s, {})
            fields = {}
            for key in ("original", "active_only", "managed"):
                label, w, hits = score(s, day, models[key], days, i)
                fields[key] = label
                if key == "managed":
                    fields.update(weight=w, near_buys=hits)
            flags = sum(bool(tape.get(d, {}).get(s, {}).get("stage")) for d in days[i - 21 : i + 22])
            yield dict(
                symbol=s,
                low=day,
                dd_pct=100 * dd,
                pe_rank_pct=obs.get("rank"),
                fwd_252=move,
                core_excluded=int(s in CORE_NAMES),
                eligible_sessions=flags,
                low_status=obs.get("status", "missing"),
                low_reason=obs.get("reason", "缺少当日评估"),
                **fields
            )


def run(out, cfg, inputs, px, sig, tape, coverage, delayed=None):
    out.mkdir(exist_ok=True, parents=True)
    results = models(px, sig, tape, cfg, START, END)
    strict = bt.simulate(px, sig, cfg, START, END)
    check = results["original"]
    assert max(abs(v - check["curve"][d]) for d, v in strict[1].items()) < 1e-9
    assert [(t["day"], t["symbol"], t["tier"]) for t in check["ledger"]] == [
        (t["execution"], t["symbol"], t["tier"]) for t in strict[2]
    ]
    rows = []
    for years in (1, 2, 3, 5, 7):
        start = str(date(2026 - years, 12, 18))
        for payroll in (False, True):
            batch = (
                results
                if years == 7 and not payroll
                else models(px, sig, tape, cfg, start, END, payroll, detail=False)
            )
            for key, r in batch.items():
                rows.append(
                    dict(years=years, capital="monthly" if payroll else "upfront", model=key, **r["stats"])
                )
    write(out, "summary", rows)
    write(
        out,
        "coverage",
        (
            dict(
                symbol=s,
                **dict(Counter(coverage[s])),
                first_report=min(item["reports"], default=""),
                last_report=max(item["reports"], default=""),
                direct_buys=sum(t["symbol"] == s and t["value"] > 0 for t in results["managed"]["ledger"])
            )
            for s, item in inputs.items()
        ),
    )
    write(
        out,
        "daily",
        (
            dict(
                day=day,
                **{
                    k: round(r["curve"][day], 6)
                    for k, r in results.items()
                    if k
                    in (
                        "qqq",
                        "original",
                        "managed",
                        "qqq75",
                        "qqq85",
                        "hold",
                        "spread_all",
                        "voo",
                        "balanced",
                    )
                }
            )
            for day in check["curve"]
        ),
    )
    selected = ("original", "active_only", "managed", "hold", "stack_us")
    write(
        out,
        "trades",
        (
            dict(
                model=key,
                signal=t["signal"],
                day=t["day"],
                symbol=t["symbol"],
                tier=t["tier"],
                action=t["reason"],
                value=t["value"],
                cost=t["cost"],
                signed_weight=t["value"] / t["reference"],
                after=results[key]["positions"][t["day"]].get(
                    "core" if t["symbol"] == "QQQ" else t["symbol"], 0.0
                ),
            )
            for key in selected
            for t in results[key]["ledger"]
        ),
    )
    write(out, "lots", (dict(model=k, **e) for k in selected for e in lots(results[k], px)))
    write(out, "weights", (dict(day=d, **w) for d, w in results["managed"]["positions"].items()))
    write(out, "rebounds", rebounds(inputs, px, tape, results))
    focus = (
        "000300.SS",
        "^HSI",
        "HSTECH.HK",
        "0700.HK",
        "300750.SZ",
        "600519.SS",
        "META",
        "NVDA",
        "^NDX",
        "TLT",
        "9992.HK",
    )
    checkpoints = (
        "2020-03-23",
        "2022-10-14",
        "2022-10-28",
        "2022-10-31",
        "2022-11-03",
        "2023-10-19",
        "2024-01-22",
        "2024-09-13",
        "2024-09-23",
        "2024-09-30",
        "2025-04-08",
        "2025-04-16",
        "2026-10-22",
    )
    write(
        out,
        "checkpoints",
        (
            dict(
                day=d,
                symbol=s,
                **tape[d][s],
                core_excluded=int(s in CORE_NAMES),
                original=check["positions"][d].get(s, 0.0),
                managed=results["managed"]["positions"][d].get(s, 0.0),
                stack_us=results["stack_us"]["positions"][d].get(s, 0.0),
                original_limit=check["blocks"].get((d, s), ""),
                managed_limit=results["managed"]["blocks"].get((d, s), "")
            )
            for d in checkpoints
            for s in focus
            if s in tape[d]
        ),
    )
    write(
        out,
        "yearly",
        (
            dict(
                year=y,
                **{
                    k: r["curve"][max(d for d in r["curve"] if d[:4] == str(y))]
                    / r["curve"][max(d for d in r["curve"] if d[:4] == str(y - 1))]
                    - 1
                    for k, r in results.items()
                }
            )
            for y in range(2020, 2027)
        ),
    )
    write(out, "shocks", shocks(px, sig, tape, cfg, lagged(inputs, cfg, sig, tape, delayed)))
    write(out, "rolling", windows(px, sig, tape, cfg))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    cfg, inputs, px = feeds.load(args.cache)
    run(args.out, cfg, inputs, px, *feeds.screens(cfg, inputs))


if __name__ == "__main__":
    main()
