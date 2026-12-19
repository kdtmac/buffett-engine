"""Offline forward review of the public snapshots/ directory. No network or trades."""

import argparse
import json
import statistics
from collections import defaultdict
from datetime import date
from pathlib import Path

from .history import public
from . import early

HORIZONS = (21, 63, 252)


def snapshots(root):
    # A successful retry supersedes an unconfirmed observation from the same day.
    folders = ([root/"observations", root/"snapshots"]
               if (root/"observations").is_dir() or (root/"snapshots").is_dir() else [root])
    index = {p.relative_to(folder):p for folder in folders for p in folder.glob("????/??/??.json")}
    paths = [index[k] for k in sorted(index)]
    if not paths:
        raise ValueError("未找到 YYYY/MM/DD.json")
    for path in paths:
        try:
            record = public(json.loads(path.read_text(encoding="utf-8")))
            day = date.fromisoformat(record["date"])
            if path != path.parents[2] / day.strftime("%Y/%m/%d.json"):
                raise ValueError
            yield record
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError(f"快照内容或日期异常 {path.name}") from exc


def events(records, bit=0):
    """One latch per symbol, independent of quote gaps and version changes."""
    series = defaultdict(list)
    for record in records:
        end = date.fromisoformat(record["date"])
        for row in record["rows"]:
            series[row["symbol"]].append((end, record["version"], row))
    result = defaultdict(list)
    for symbol, rows in series.items():
        quotes, previous, latest = [], None, None
        signals = []
        armed = True
        for day, version, row in rows:
            when = date.fromisoformat(row["asof"]) if row["asof"] else None
            close = row["close"]
            if (not when or not close or close <= 0 or not 0 <= (day - when).days <= 5
                    or (latest and when < latest)):
                quotes = []  # never splice over invalid data or assume a zero target
                continue
            if when == latest:
                if quotes and close != quotes[-1][1]:
                    quotes = []
                previous = day
                continue
            if quotes:
                gap = (when - latest).days
                weekend = latest.weekday() == 4 and gap == 3
                if abs(close / quotes[-1][1] - 1) > .35:
                    quotes, latest = [], when
                    continue
                if gap > 7 or ((day - previous).days > 1 and gap > 1 and not weekend):
                    quotes = []
            latest, previous = when, day
            quotes.append((when, close))
            if bit and "early" not in row:
                continue
            active = row["early"] & bit if bit else row["target"] > 0 and row["stage"] > 0
            if active:
                if armed:
                    # Retain the price segment by reference. New versions can supply
                    # prices but never get credit for an older version's event.
                    signals.append((version, day, quotes, len(quotes)))
                armed = False
            elif (bit or row["target"] == 0) and row["percentile"] is not None:
                armed = True
        # An interrupted window cannot mature even if more files arrive.
        for version, day, path, start in signals:
            while start < len(path) and path[start][0] < day:
                start += 1  # never enter at a close from before publication
            closes = [p for _, p in path[start:start+max(HORIZONS)+1]]
            result[version, symbol].append((closes, path is quotes and previous == end))
    return result


def stats(group, horizon):
    gains, drawdowns = [], []
    pending = 0
    for path, current in group:
        if len(path) <= horizon:
            pending += int(current)
            continue
        peak, worst = path[0], 0
        for close in path[1:horizon+1]:
            peak = max(peak, close)
            worst = min(worst, close / peak - 1)
        gains.append(path[horizon] / path[0] - 1)
        drawdowns.append(worst)
    return (len(gains), pending, len(group) - len(gains) - pending,
            statistics.median(gains) if gains else None, min(drawdowns, default=None))


def report(groups, label=""):
    if label:
        print(f"\n## 指数观察 · {label}\n")
        print("仅跟踪首次触发，同一段连续提醒只记一次。可能与其他提醒或正式候选重合，不能相加。")
    else:
        print("# 日报信号的跟踪结果\n")
        print("按首个有效正目标归因，换版本不重复计数。有效分位且目标归零后才重启。")
    print("同一行情日只取首次记录，从下一有效收盘起算，最大回撤按期间峰谷计算。")
    print("缺档、异常或过期行情可能中断观察。未复权价格不含分红、汇率和成本。"
          "样本可能稀少或重叠，结果不代表组合收益。\n")
    if not groups:
        print("暂无有效正目标。")
        return
    print("| 版本 | 代码 | 交易日 | 已满期 | 待满期 | 中断 | 涨跌中位数 | 最大回撤 |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    for (version, symbol), group in sorted(groups.items()):
        for n in HORIZONS:
            done, pending, broken, median, worst = stats(group, n)
            values = f"{median:+.1%} | {worst:.1%}" if done else "— | —"
            print(f"| {version} | {symbol} | {n} | {done} | {pending} | {broken} | {values} |")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        records = list(snapshots(args.directory))
        report(events(records))
        for key, bit in early.BITS.items():
            groups = events(records, bit)
            if groups:
                report(groups, early.LABELS[key])
    except (OSError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
