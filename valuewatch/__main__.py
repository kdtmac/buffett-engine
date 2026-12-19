"""python -m valuewatch previews the report. Sending always requires --deliver."""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from . import china, data, early, mail, overlap, policy, strategy


def build(previous):
    now = datetime.now(data.SH)
    today = now.date()
    cfg, assets = data.settings()
    inputs = data.collect(assets, today)
    event, warning = None, ""
    if (early.mask(cfg, ("watch", "pilot")) & early.BITS["policy"]
            and any(a["symbol"] in early.CHINA for a, _ in inputs)):
        try:
            notices, warning = policy.live(today)
            cached = policy.carry(previous, today)
            if cached:
                notices.append(cached)
            event = policy.recent(notices, today)
        except Exception:
            warning = "政策来源暂不可用，暂停政策判断"
    rows, snapshot = strategy.scan(inputs, today, cfg, previous, event=event)
    if event and event.get("feed"):
        snapshot.update(policy_feed=event["feed"], policy_date=event["published"])
    bundle = dict(rows=rows, cfg=cfg, date=today.isoformat(), time=now.strftime("%Y-%m-%d %H:%M"),
                  policy=event, policy_warning=warning)
    for key, code in (("fund", "513050"), ("tech", "513180")):
        try:
            bundle[key] = china.etf_holdings(code)
        except ValueError:
            bundle[key] = ("", {})
    return bundle, snapshot


def write_json(file, obj):
    file.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare", type=Path, help="Write public market data, no portfolio or recipient")
    action.add_argument("--deliver", type=Path, help="Deliver one prepared report to the configured QQ address")
    parser.add_argument("--html", type=Path, help="Save local preview without private weights")
    args = parser.parse_args()
    if args.deliver:
        try:
            path = args.deliver
            if (path/"skip").exists() or (path/"sent").exists():
                print("今日已处理，跳过重复邮件")
                return 0
            file = path/"report.json"
            if not file.exists():
                mail.send(("全球低估日报 | 数据采集失败", "今日未生成完整报告，请查看 GitHub Actions，暂停新增。",
                           "<p>今日未生成完整报告，请查看 GitHub Actions，暂停新增。</p>"))
                return 1
            bundle = json.loads(file.read_text())
            if bundle["date"] != datetime.now(data.SH).date().isoformat():
                raise ValueError("stale report")
            mail.send(mail.render(bundle, os.environ.get("VALUEWATCH_PORTFOLIO","")))
            (path/"sent").touch()
            print("QQ 邮件已获 SMTP 服务器接收")
            return 0
        except mail.MissingMailSettings:
            print("::error::缺少发信配置。在本仓库添加 QQ_MAIL Secret，分两行填 QQ 邮箱和 SMTP 授权码。")
            return 1
        except Exception as exc:
            print(f"::error::QQ 邮件未确认发送，请核对 SMTP 配置及单个 QQ 收件人（{type(exc).__name__}）")
            return 1
    previous = {}
    if args.prepare:
        path = args.prepare
        path.mkdir(parents=True, exist_ok=True)
        file = path/"previous.json"
        if file.exists():
            previous = json.loads(file.read_text())
            if previous.get("date") == datetime.now(data.SH).date().isoformat():
                (path/"skip").touch()
                print("今日已有对应记录，跳过重复计算")
                return 0
    bundle, snapshot = build(previous)
    if args.prepare:
        write_json(path/"public.json", snapshot)
        write_json(path/"report.json", bundle)
        rows = bundle["rows"]
        unavailable = [r["symbol"] for r in rows if r["status"]=="missing"]
        print(f'覆盖 {len(rows)} 项，候选 {sum(r["target"]>0 for r in rows)} 项')
        print("指数观察", ", ".join(r["symbol"] for r in rows if r.get("early")) or "无",
              "三年/五年窗口", *(sum(r.get(k) is not None for r in rows) for k in ("dd3", "dd5")))
        print("近期政策", (bundle.get("policy") or {}).get("published", "未匹配"))
        if bundle.get("policy_warning"):
            print("::warning::" + bundle["policy_warning"])
        print(overlap.explain(bundle["fund"], bundle["tech"], datetime.now(data.SH).date()))
        if os.getenv("GITHUB_STEP_SUMMARY"):
            with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as out:
                print("## 全球低估日报 ·", bundle["time"], "北京时间", file=out)
                intro = mail.render(bundle)[1].splitlines()[:3]
                print("\n\n".join(intro), "\n", file=out)
                if bundle.get("policy_warning"):
                    print(bundle["policy_warning"], "\n", file=out)
                for row in rows:
                    if row.get("early"):
                        print(f'- {row["name"]} · {early.explain(row)} {early.distances(row)}', file=out)
                print("以下为公开模型的累计上限，未扣除实际持仓。没有信号时暂停新增。", file=out)
                print("\n|工具|收盘日期|回撤|模型上限|原因|\n|---|---|---:|---:|---|", file=out)
                for row in sorted(rows, key=lambda r: -r["target"]):
                    dd = "—" if row["dd"] is None else f"{row['dd']:.1f}%"
                    print(f"|{row['name']} {row['trade']}|{row['asof'] or '—'}|{dd}|"
                          f"{row['target']:g}%|{row['reason']}|", file=out)
        if unavailable:
            print("::warning::数据不足 " + ", ".join(unavailable))
        if len(unavailable) >= len(rows)/2:
            print("::warning::多数数据源不可用，请核查行情和估值接口")
        return 0
    _, plain, html = mail.render(bundle)
    if args.html:
        args.html.write_text(html, encoding="utf-8")
    print(plain)
    return 0


if __name__ == "__main__":
    sys.exit(main())
