"""Daily CNY model portfolios. Offline research only, no mail or brokerage operations."""

from collections import Counter, defaultdict
from datetime import date
from statistics import mean

from . import backtest as bt, strategy

QQQ = "^NDX"
# Conservative direct-duplication screen for this particular fixed universe.
CORE_NAMES = {QQQ, "AAPL", "MSFT", "META", "COST", "GOOGL", "AMZN", "NVDA"}


def dates(start, end, prices):
    """Pre-scheduled monthly investments, first local trading close on/after the 18th."""
    if start[8:] != "18" or end[8:] != "18":
        raise ValueError("Use the same monthly anchor as the study")
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    count = (last.year - first.year) * 12 + last.month - first.month
    if count <= 0:
        raise ValueError("Invalid time horizon")
    dates = []
    bars = sorted(k for k in prices if start <= k <= end)
    for off in range(count):
        y, m = divmod(first.year * 12 + first.month - 1 + off, 12)
        stamp = date(y, m + 1, 18).isoformat()
        day = next(d for d in bars if d >= stamp)
        if strategy.age(stamp, date.fromisoformat(day)) > 7:
            raise ValueError("Missing scheduled close")
        dates.append(day)
    return dates


def xirr(flows, end, value):
    # All contributions have the same sign. The terminal withdrawal is positive.
    years = [(strategy.age(k, date.fromisoformat(end)) / 365.25, v) for k, v in flows.items()]
    lo, hi = -0.99999, 10.0
    for _ in range(72):
        r = (lo + hi) / 2
        if sum(v * (1 + r) ** y for y, v in years) < value:
            lo = r
        else:
            hi = r
    return (lo + hi) / 2


def worst(curve):
    peak = 1.0
    peak_day = next(iter(curve))
    dd, top, bottom = 0.0, peak_day, peak_day
    for day, nav in curve.items():
        if nav > peak:
            peak, peak_day = nav, day
        if nav / peak - 1 < dd:
            dd, top, bottom = nav / peak - 1, peak_day, day
    recovery = next((d for d, v in curve.items() if d > bottom and v >= max(1.0, curve[top])), "")
    return dd, top, bottom, recovery


def summary(curve, weights, flows, end, ledger, unit_curve=None):
    nav = list(curve.values())[-1]
    dd, top, bottom, recovery = worst(unit_curve or curve)
    return dict(
        ret=nav / sum(flows.values()) - 1,
        annual=xirr(flows, end, nav),
        mdd=dd,
        peak=top,
        trough=bottom,
        recovered=recovery,
        mean_invested=mean(weights),
        orders=len(ledger),
        cost_sum=sum(t["cost"] for t in ledger),
    )


def fund(prices, start, end, symbol=QQQ, parts=1, *, payroll=False, fee=0.001, carry=0.0, balanced=False):
    """Same initial CNY or salary schedule. Shares include distributions via adjusted closes."""
    if balanced and (payroll or parts != 1 or symbol != "VT"):
        raise ValueError("Balanced benchmark uses one opening deposit")
    days = sorted(set(bt.calendar(prices, start, end)) | {start, end})
    schedule = dates(start, end, prices[symbol])
    n = len(schedule) if payroll or parts == "all" else parts
    if not 1 <= n <= len(schedule):
        raise ValueError("Wrong number of instalments")
    plan = {d: 1 / n for d in schedule[:n]}
    flows = plan if payroll else {start: 1.0}
    cash = shares = bonds = last = debt = nav = 0.0
    units = 1.0
    curve, unit_curve, ledger, weights = {}, {}, [], []
    previous = date.fromisoformat(start)
    allocation = set(schedule[::12])
    for day in days:
        now = date.fromisoformat(day)
        deposit = flows.get(day, 0.0)
        cash = cash * (1 + carry) ** ((now - previous).days / 365.25) + deposit
        previous = now
        if balanced and day in allocation:
            # Scheduled rebalance: size sales from yesterday's marks. No same-day forecasts.
            if day not in prices["IEF"]:
                raise ValueError("Benchmark market calendar mismatch")
            a, b = prices[symbol][day], prices["IEF"][day]
            if not shares:
                shares, bonds = 0.6 / (1 + fee) / a, 0.4 / (1 + fee) / b
                ledger.extend([dict(cost=0.6 * fee / (1 + fee)), dict(cost=0.4 * fee / (1 + fee))])
                cash = 0.0
            else:
                shift = shares * last - 0.6 * nav
                if shift > 0:
                    sell = min(shares, shift / last)
                    shares -= sell
                    proceeds = sell * a
                    bonds += proceeds * (1 - fee) / (1 + fee) / b
                else:
                    sell = min(bonds, -shift / debt)
                    bonds -= sell
                    proceeds = sell * b
                    shares += proceeds * (1 - fee) / (1 + fee) / a
                ledger.extend([dict(cost=fee * proceeds), dict(cost=fee * proceeds * (1 - fee) / (1 + fee))])
        elif not balanced and day in plan:
            amount = plan[day] / (1 + fee)
            shares += amount / prices[symbol][day]
            cash -= plan[day]
            ledger.append(dict(cost=amount * fee))
        last = prices[symbol].get(day, last)
        debt = prices["IEF"].get(day, debt) if balanced else 0
        value = cash + shares * last + bonds * debt
        if nav + deposit:
            units *= value / (nav + deposit)
        nav = value
        assert cash >= -1e-9
        curve[day], unit_curve[day] = nav, units
        if nav > 0:
            weights.append(1 - cash / nav)
    return dict(stats=summary(curve, weights, flows, end, ledger, unit_curve), curve=curve, unit=unit_curve)


def sell_reason(obs, age, kind, limit):
    """Alternative exit discipline, never inferred from a forgotten/missing buy signal."""
    if kind == "stock" and obs.get("broken"):
        return "fundamental"
    if age >= limit - 1:
        return "time"
    rank = obs.get("rank")
    if age >= 20 and rank is not None and (rank <= 50 if kind == "bond" else rank >= 50):
        return "normal"
    return ""


def account(
    prices,
    signals,
    tape,
    cfg,
    start,
    end,
    *,
    core=0.0,
    active=True,
    exit_after=0,
    exclude=(),
    fee=0.001,
    payroll=False,
    carry=0.0,
    detail=True,
    delay=1
):
    """Reserve orders after the screen, fill at a later local close, then mark the account."""
    if not 0 <= core <= 1 or delay < 1:
        raise ValueError("Invalid exposure or lag")
    if core and active and QQQ not in exclude:
        raise ValueError("Count QQQ only once")
    names = set(exclude)
    calendar = sorted(set(bt.calendar(prices, start, end)) | {start, end})
    schedule = dates(start, end, prices[QQQ])
    annual = set(schedule[::12])
    flows = {d: 1 / len(schedule) for d in schedule} if payroll else {start: 1.0}
    shares, marks, orders, groups, kind = {}, {}, {}, {}, {}
    filled, levels, opened, closed = {}, {}, {}, {}
    sessions = Counter()
    ledger, weights, episodes = [], [], []
    curve, unit_curve, positions, blocks = {}, {}, {}, {}
    cash = nav = core_units = 0.0
    units = 1.0
    previous = date.fromisoformat(start)
    core_net = interest = 0.0
    active_position = {}
    for day in calendar:
        now = date.fromisoformat(day)
        deposit = flows.get(day, 0.0)
        earned = cash * ((1 + carry) ** ((now - previous).days / 365.25) - 1)
        cash += earned + deposit
        interest += earned
        previous = now
        # Investment dates are fixed before the simulation. Size using prior NAV only.
        if core and (day in annual or (deposit and payroll)):
            prior = marks.get(QQQ, 0.0)
            price = prices[QQQ][day]
            diff = core * ((nav + deposit) if payroll or day != schedule[0] else 1.0) - core_units * prior
            if payroll and day not in annual:
                diff = core * deposit
            reserve = sum(v["budget"] for v in orders.values()) * (1 + fee)
            if diff > 0:
                size = max(0, min(diff, (cash - reserve) / (1 + fee)))
            else:
                size = -min(core_units, -diff / prior) * price if prior else 0.0
            core_units += size / price
            cash -= size + abs(size) * fee
            core_net += size + abs(size) * fee
            if abs(size) > 1e-10:
                ledger.append(
                    dict(
                        signal="calendar",
                        day=day,
                        symbol="QQQ",
                        tier="",
                        value=size,
                        cost=abs(size) * fee,
                        reason="core",
                        reference=nav + deposit or 1.0,
                    )
                )
        for s, bars in prices.items():
            if day in bars:
                sessions[s] += 1
                marks[s] = bars[day]
        for s, o in list(orders.items()):
            if (now - date.fromisoformat(o["signal"])).days > 7 and o["budget"] > 0:
                del orders[s]
                continue
            if day not in prices[s] or sessions[s] - o["session"] < delay:
                continue
            assert o["signal"] < day
            if o["budget"] > 0:
                amount = o["budget"]
                shares[s] = shares.get(s, 0.0) + amount / marks[s]
                opened.setdefault(s, sessions[s])
                filled[s], levels[s] = sessions[s], o["tier"]
                groups[s], kind[s] = o["group"], o["kind"]
                if s not in active_position:
                    active_position[s] = dict(
                        symbol=s,
                        entry=day,
                        entry_mark=marks[s],
                        low_mark=marks[s],
                        total=0.0,
                        adds=0,
                        weight_max=0.0,
                    )
                lot = active_position[s]
                lot["total"] += amount * (1 + fee)
                lot["adds"] += 1
            else:
                amount = -shares.pop(s) * marks[s]
                lot = active_position.pop(s)
                lot["low_mark"] = min(lot["low_mark"], marks[s])
                lot.update(exit=day, reason=o["reason"], value=-amount * (1 - fee))
                episodes.append(lot)
                closed[s] = sessions[s]
                del filled[s], levels[s], opened[s]
            cash -= amount + abs(amount) * fee
            ledger.append(
                dict(
                    signal=o["signal"],
                    day=day,
                    symbol=s,
                    tier=o["tier"],
                    value=amount,
                    cost=abs(amount) * fee,
                    reason=o["reason"],
                    reference=o["reference"],
                )
            )
            del orders[s]
        values = {s: n * marks[s] for s, n in shares.items()}
        base = core_units * marks.get(QQQ, 0.0)
        value = cash + base + sum(values.values())
        assert cash >= -1e-9 and value >= -1e-9
        if nav + deposit:
            units *= value / (nav + deposit)
        nav = value
        curve[day], unit_curve[day] = nav, units
        if nav > 0:
            weights.append(1 - cash / nav)
        for s, lot in active_position.items():
            lot["low_mark"] = min(lot["low_mark"], marks[s])
            lot["weight_max"] = max(lot["weight_max"], values[s] / nav)
        if detail and nav > 0:
            positions[day] = dict(cash=cash / nav, core=base / nav, **{s: v / nav for s, v in values.items()})
        if day == end or not active or not nav:
            continue
        if exit_after:
            for s in shares:
                if s in orders or day not in prices[s]:
                    continue
                reason = sell_reason(
                    tape.get(day, {}).get(s, {}), sessions[s] - opened[s], kind[s], exit_after
                )
                if reason:
                    orders[s] = dict(
                        signal=day,
                        session=sessions[s],
                        budget=0.0,
                        tier=0,
                        reason=reason,
                        reference=nav,
                        group=groups[s],
                        kind=kind[s],
                    )
        today = [r.copy() for r in signals.get(day, []) if r["symbol"] not in names]
        if not today:
            continue
        rows = strategy.allocate(today, cfg, {})
        reserved = sum(o["budget"] for o in orders.values())
        used = defaultdict(float)
        for s, v in values.items():
            used[groups[s]] += v
        for o in orders.values():
            used[o["group"]] += o["budget"]
        for r in sorted(rows, key=strategy.priority):
            s, g = r["symbol"], r["group"]
            why = ""
            if s in orders:
                why = "pending"
            elif r["stage"] <= levels.get(s, 0):
                why = "already"
            elif not r["target"]:
                why = "daily_cap"
            elif s in filled and sessions[s] - filled[s] < 21 or s in closed and sessions[s] - closed[s] < 21:
                why = "cooldown"
            elif s not in shares and len(set(shares) | set(orders)) >= cfg["max_names"]:
                why = "slots"
            elif exit_after and s in opened and sessions[s] - opened[s] >= exit_after - 21:
                why = "near_expiry"
            if why:
                if detail:
                    blocks[day, s] = why
                continue
            tier = levels.get(s, 0) + 1
            target = min(r["target"], cfg[r["kind"]][tier - 1])
            amount = min(
                nav * target / 100 - values.get(s, 0.0),
                nav * cfg["group_cap"] / 100 - used[g],
                nav * cfg["total_cap"] / 100 - sum(values.values()) - reserved,
                cash / (1 + fee) - reserved,
            )
            if amount <= 1e-8:
                if detail:
                    blocks[day, s] = "budget"
                continue
            orders[s] = dict(
                signal=day,
                session=sessions[s],
                budget=amount,
                tier=tier,
                reason="entry" if tier == 1 else "add",
                reference=nav,
                group=g,
                kind=r["kind"],
            )
            reserved += amount
            used[g] += amount
    for s, lot in active_position.items():
        lot.update(exit="", reason="open", value=shares[s] * marks[s])
        episodes.append(lot)
    for lot in episodes:
        lot.update(
            pnl=lot["value"] - lot["total"],
            ret=lot["value"] / lot["total"] - 1,
            low=lot["low_mark"] / lot["entry_mark"] - 1,
        )
    core_pnl = base - core_net
    assert abs(core_pnl + sum(e["pnl"] for e in episodes) + interest + sum(flows.values()) - nav) < 1e-7
    stats = summary(curve, weights, flows, end, ledger, unit_curve)
    stats.update(
        core_pnl=core_pnl,
        tactical_pnl=sum(e["pnl"] for e in episodes),
        interest=interest,
        closed=sum(bool(e["exit"]) for e in episodes),
        open=len(shares),
    )
    return dict(
        stats=stats,
        curve=curve,
        unit=unit_curve,
        ledger=ledger,
        positions=positions,
        blocks=blocks,
        episodes=episodes,
    )
