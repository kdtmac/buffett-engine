"""Render locally, with optional private holdings visible only in the message."""
import json
import math
import os
import re
import smtplib
import ssl
from datetime import date
from email.message import EmailMessage
from html import escape

from . import domestic, early, overlap, strategy


def exposure(raw, fund, rows, today, cfg, room=None, tech=None):
    if room is None:
        room = {}
    if not raw:
        # Never infer an empty internet position just because the private input is absent.
        room.update((r["symbol"], 0) for r in rows if r["group"] == overlap.GROUP)
        return {}, ("没有可用的个人仓位比例。中国互联网这组可能重复持有同一批公司，"
                    "本次新增 0%。其他标的只列空仓时的参考上限。")
    try:
        room.update((r["symbol"],0) for r in rows)
        p = json.loads(raw)
        if not 0 <= (today-date.fromisoformat(p["asof"])).days <= 31:
            raise ValueError
        if not isinstance(p["weights"], dict):
            raise ValueError
        weights = dict(p["weights"])
        if any(type(v) not in (float, int) or not 0 <= v <= 100 for v in weights.values()) or sum(weights.values())>100:
            raise ValueError
        for code in ("513180", "013402", "3033.HK"):
            if code in weights:
                weights[overlap.TECH] = weights.get(overlap.TECH, 0) + weights.pop(code)
        ids = {r["symbol"] for r in rows}
        if set(weights)-ids-{"513050"} or not isinstance(p.get("hold", []), list) or set(p.get("hold", []))-ids:
            raise ValueError
        groups = {}
        for r in rows:
            group = r["group"]
            groups[group] = groups.get(group, 0) + weights.get(r["symbol"], 0)
        groups[overlap.GROUP] = groups.get(overlap.GROUP, 0) + weights.get("513050",0)
        group_weight = groups[overlap.GROUP]
        budget = max(0, cfg["total_cap"] - sum(weights.values()))
        targets = {}
        for r in rows:
            s, group = r["symbol"], r["group"]
            w = weights.get(s, 0)
            if s in p.get("hold", []):
                targets[s] = "已设暂停新增"
                continue
            if group == overlap.GROUP:
                if group_weight >= cfg["group_cap"]:
                    targets[s] = f'这组已占 {group_weight:.2f}%，达到或超过模型的 {cfg["group_cap"]}% 上限，新增 0%。'
                    continue
                if s == overlap.TECH:
                    if weights.get("513050") and overlap.shared(fund, tech, today) is None:
                        targets[s] = "基金重叠不明，暂停新增"
                        continue
                    if "513050" not in weights or overlap.TENCENT not in weights:
                        targets[s] = "缺少中概互联或腾讯的持仓比例，恒生科技新增 0%。"
                        continue
                    if weights.get(overlap.TENCENT) and (not overlap.valid(tech, today) or overlap.TENCENT not in tech[1]):
                        targets[s] = "缺少恒生科技重仓资料，暂停新增"
                        continue
                else:
                    w = overlap.stock_weight(s, weights, fund, tech, today)
                if w is None:
                    targets[s] = "基金重叠不明，暂停新增"
                    continue
            gap = max(0, min(r["target"] - w, budget, cfg["group_cap"]-groups[group]))
            groups[group] += gap
            budget -= gap
            room[s] = math.floor(gap*100)/100
            targets[s] = f"已持有约{w:.2f}% · 累计最多补{room[s]:.2f}个百分点"
        note = f"已按 {p['asof']} 提供的比例计算，未列出的其他持仓未计入。"
        if group_weight:
            note += f" 中国互联网合计 {group_weight:.2f}%，股票与基金各算一次。"
            tencent = overlap.stock_weight(overlap.TENCENT, weights, fund, tech, today)
            if tencent is not None:
                direct = weights.get(overlap.TENCENT, 0)
                note += (f" 其中腾讯约 {tencent:.2f}%（直接持股 {direct:.2f}% 加上通过基金持有的"
                         f" {tencent-direct:.2f}%），已包含在上面的合计中。")
        return targets, note
    except Exception:
        room.update((r["symbol"],0) for r in rows)
        return {r["symbol"]: "持仓待核，暂停新增" for r in rows}, "持仓配置有误或超过31天，请更新后再评估。"


def describe(r):
    parts = []
    if r["asof"]:
        parts.append(f'{r["asof"]} 收 {r["close"]:,.2f} {r["currency"]}，年高 {r["peak"]:,.2f}，回撤 {r["dd"]:.1f}%')
    if "early" in r:
        parts.append(early.distances(r) or "3 年、5 年行情不足")
        if r.get("dd3") is not None and r.get("dd5") is None:
            parts.append("5 年行情不足")
    if r["pe"] is not None:
        parts.append(f'PE {r["pe"]:.2f} 倍')
    if r["yield_pct"] is not None:
        parts.append(f'国债收益率 {r["yield_pct"]:.2f}%')
    if r["percentile"] is not None:
        parts.append(f'{r["stamp"]} · 近{r["years"]:g}年分位 {r["percentile"]:.1f}%')
    return " · ".join(parts)


def trend(row):
    moves = row.get("momentum")
    if not moves:
        return ""
    state = "两个周期均弱" if max(moves)<0 else "两个周期均强" if min(moves)>0 else "方向分化"
    return f'跳过最近1个月，前6个月 {moves[0]:+.1f}%、前12个月 {moves[1]:+.1f}% · {state}'


def brief(rows, room, day, cfg, reasons=None):
    """Pick one action and one risk for the phone preview, respecting private holds."""
    candidates = [r for r in rows if r["target"] and room.get(r["symbol"], r["target"])>0]
    held = [r for r in rows if r["target"] and r["group"] == overlap.GROUP and room.get(r["symbol"]) == 0]
    if held and not any(domestic.size(r, room, cfg) for r in candidates):
        focus = next((r for r in held if r["symbol"] == overlap.TECH), held[0])
        name = "恒生科技" if focus["symbol"] == overlap.TECH else focus["name"]
        why = (reasons or {}).get(focus["symbol"], "缺少最新持仓比例，先避免买到更多相同公司的股票")
        signal = "触发试探条件" if "probe_cap" in focus else "跌幅和估值达标"
        return (f"境内暂不新增 · {name}新增 0%",
                f"{name}{signal}。{why.rstrip('。')}。",
                "中概互联、恒生科技和直接持有的股票共用额度。已有持仓无需因此卖出。")
    unavailable = sum(r["status"]=="missing" for r in rows)
    if not candidates:
        if any(r["target"] for r in rows):
            return "暂不新增", "持仓、同类上限或资料核对限制了新增仓位。", "下方模型上限只供对照。"
        if unavailable == len(rows):
            return "行情不全，暂停判断", "暂无可核实的信号。", "等数据恢复后复核。"
        stopped = next((r for r in rows if r["change"]=="暂停新增"), None)
        reason = (f'{stopped["trade"]} 暂停新增，{stopped["reason"]}。' if stopped else
                  "没有通过全部条件的新增机会，保留机动资金。")
        return "今天不加仓", reason, "原有定投单独判断，信号消失不自动卖出。"
    local = [r for r in candidates if domestic.size(r, room, cfg)]
    pool = local or candidates
    changes = [r for r in pool if r["change"]=="上调"]
    r = (changes or pool)[0]
    status = "周末只复核" if day.weekday() >= 5 else "优先复核"
    repeated = all(x["change"] in ("延续","下调") for x in pool)
    if changes:
        status += " · 上限上调"
    elif repeated:
        status = "没有升档，勿重复加仓"
    route = domestic.route(r)
    focus = (f'{status} · {route.product}' if local else
             f'境内新增 0% · {r["trade"]} 暂无合适替代')
    if not local and repeated:
        focus += " · 勿重复加仓"
    if r["kind"]=="bond":
        fact = f'{r["param"]}年期美债收益率 {r["yield_pct"]:.2f}%，近5年第{r["percentile"]:.0f}分位'
        risk = "利率再升，债券仍会跌。人民币升值也会拖累回报。"
    else:
        fact = f'回撤 {r["dd"]:.1f}%，PE 在近{r["years"]:g}年第{r["percentile"]:.1f}分位'
        risk = "指数估值低也可能继续跌。" if r["kind"]=="index" else "先看最近一期财报，估值低也可能继续跌。"
        if r.get("momentum") and max(r["momentum"]) < 0:
            risk = "中长期动量都为负，低估仍可能继续下跌。"
    if local and r["group"]==overlap.GROUP:
        risk = "已按填报的同组仓位扣减，重复信号不重复买。"
    if local and route.grade == "高":
        risk = "核对溢价和停复牌。" + risk
    if local and route.channel in ("券商 → 港股通", "券商 → 创业板"):
        risk = "先查交易权限和可买名单，不能买就跳过。" + risk
    first = min(r["target"],cfg[r["kind"]][0])
    if "probe_cap" in r:
        fact = "试探条件为" + early.explain(r) + "，" + fact
    size = (f'最多补 {min(first,room[r["symbol"]]):g} 个百分点'
            if r["symbol"] in room else f'空仓首笔 ≤{first:g}%')
    prefix = "境内核实后，" if local else "仅原标的，"
    return focus, f'{r["trade"]} {fact}。{prefix}{size}，累计 ≤{r["target"]:g}%。', risk


def render(bundle, raw=""):
    rows = bundle["rows"]
    cfg, day, fund = bundle["cfg"], bundle["date"], bundle["fund"]
    rows = sorted(rows, key=lambda r: (not r["target"], strategy.priority(r)))
    room = {}
    today = date.fromisoformat(day)
    tech = bundle.get("tech")
    extra, disclaimer = exposure(raw, fund, rows, today, cfg, room, tech)
    choices = [r for r in rows if r["target"]]
    missing = sum(r["status"]=="missing" for r in rows)
    headline, why, risk = brief(rows, room, today, cfg, extra)
    subject = f'全球低估日报 | {headline} | {day}'
    text, html = [], ['<html lang="zh-CN"><body style="margin:0;background:#f2f5f7">'
        '<div style="max-width:680px;margin:auto;padding:18px;font:15px/1.65 sans-serif;color:#1b3041">']
    def line(s, style=""):
        text.append(s)
        html.append(f'<div style="margin:6px 0;{style}">{escape(s)}</div>')
    heading = "font-weight:bold;font-size:18px;color:#0d5c53;margin-top:22px"
    small = "font-size:13px;color:#526579"
    html.append('<div style="background:#103f3c;color:#fff;border-radius:12px;padding:14px 18px">')
    line("TL;DR ｜ " + headline, "font-size:20px;font-weight:bold")
    line(why, "color:#ecfffb;font-size:16px")
    line("留意 · "+risk,"color:#ffdc9c;font-size:14px")
    skipped = [r["trade"] for r in choices if not domestic.route(r).usable]
    if skipped:
        line("暂无合适境内替代 · " + "、".join(skipped) + "，境内新增 0%。", "color:#ecfffb;font-size:14px")
    alerts = sorted((r for r in rows if r.get("early")), key=lambda r: not r.get("fresh"))
    if alerts:
        line("指数观察 · " + "、".join(r["name"].split("（")[0] for r in alerts) +
             "。观察本身不追加仓位。", "color:#ffdc9c;font-size:14px")
    html.append("</div>")
    line(f'全球低估日报　{bundle["time"]} 北京时间 · v{cfg["version"]}', small)
    line(f'扫描 {len(rows)} 项 · 模型候选 {len(choices)} 项 · 数据不足 {missing} 项', small)
    if alerts:
        line("哪些指数值得提前看", heading)
        for r in alerts:
            path = domestic.route(r)
            code = path.product.split()[0] if path.usable else r["trade"]
            state = "新增信号" if r.get("fresh") else "延续" if "fresh" in r else "观察"
            action = "只观察，新增 0%"
            if r["target"] and room.get(r["symbol"], r["target"]) > 0:
                action = "按下方候选上限，不叠加" if path.usable else "无合适替代，境内新增 0%"
            labels = early.explain(r)
            if r.get("fresh") and r["fresh"] != r["early"]:
                labels = early.explain({"early":r["fresh"]}) + "，延续 " + early.explain({"early":r["early"] ^ r["fresh"]})
            line(f'{state} · {r["name"]} {code} · {labels} · {action}', "font-weight:bold")
            detail = early.distances(r)
            line(f'距一年高点跌 {r["dd"]:.1f}%' + ("，" + detail if detail else "") +
                 f'。市盈率处在近{r["years"]:g}年最低的 {r["percentile"]:.1f}% 左右。', small)
    event = bundle.get("policy")
    if event:
        line(f'政策复核 · {event["published"]} {event["title"]}。仅在行情和估值均已更新且估值仍低时标记。', small)
        text.append("政策出处 " + event["source"])
        html.append(f'<a href="{escape(event["source"], quote=True)}" style="font-size:13px;color:#0d5c53">政策出处</a>')
    if bundle.get("policy_warning"):
        line("政策资料不全 · " + bundle["policy_warning"] + "。只采用已核实的记录。", small)
    line("仓位占全部可投资资产。原标的与替代品共用一个上限，已买过的勿按日重复买。新增 0% 不要求卖出。")
    line(f"境内渠道核对日 {domestic.REVIEWED}。仅原证券和同指数产品沿用上限，中低匹配仅供比较。"
         "未实时核验权限、限购、停牌与溢价，无法确认或最小一手超预算就跳过。", small)
    line(disclaimer, small)
    if any(r["group"] == overlap.GROUP for r in rows):
        line(overlap.explain(fund, tech, today), small)
    states = [("candidate","模型候选"), ("blocked","基本面或现金流待复核"), ("budget","预算限制"),
              ("wait","等待条件"), ("watch","观察资产"), ("missing","数据不足")]
    for status, title in states:
        batch = [r for r in rows if r["status"] == status]
        if not batch:
            continue
        line(f"{title} · {len(batch)}", heading)
        for r in batch:
            text.append("")
            html.append('<div style="background:#fff;border-radius:8px;margin:10px 0;padding:10px 15px">')
            action = f'原标的第{r["stage"]}档 ≤{r["target"]:g}%' if r["target"] else "暂不新增"
            if "probe_cap" in r and r["target"]:
                action = f'试探累计 ≤{r["target"]:g}%'
            if r["target"] and room.get(r["symbol"]) == 0:
                action = "通过筛选，但本次新增 0%"
            line(f'{r["name"]}　{r["trade"]}　{action} {r["change"]}', "font-weight:bold")
            route = domestic.route(r)
            line(route.describe(), "font-weight:bold;color:#174964")
            line(domestic.guidance(r, room, cfg) + "。" + route.note + "。", "color:#0d5c53;font-size:14px")
            if not route.usable and r["target"] and r["symbol"] not in room:
                line(f'仅原标的 · 空仓首笔 ≤{min(r["target"], cfg[r["kind"]][0]):g}%，不套用到相关产品。', small)
            if r["symbol"] in extra:
                line("原标的 · "+extra[r["symbol"]], "font-weight:bold;color:#885427")
            line(r["reason"])
            for item in (describe(r),trend(r),r["detail"],r["next"] if status in ("wait","candidate") else "",
                         " · ".join(r["warnings"]) if status in ("missing","blocked") else ""):
                if item:
                    line(item, small)
            links = re.findall(r'https?://[^\s]+', r["source"])
            text.append(r["source"])
            for i, url in enumerate(links):
                html.append(f'<a href="{escape(url, quote=True)}" style="font-size:12px;color:#22675b">核对来源 {i+1}</a>　')
            if route.url:
                text.append("境内渠道资料 " + route.url)
                html.append(f'<a href="{escape(route.url, quote=True)}" style="font-size:12px;color:#0d5c53">境内渠道资料</a>')
            html.append("</div>")
    line("怎样使用这份提醒", heading)
    if early.mask(cfg, ("watch", "pilot")):
        line("指数观察看三种情况。第一，距三年高点跌至少 30% 或距五年高点跌至少 40%，同时估值在历史最低的 20%。"
             "第二，估值单独进入最低的 5%。第三，内地宽松政策公布后 30 天内，相关指数估值仍在最低的 20%。"
             "同一指数只算一次，连续出现也不重复加仓。", small)
    line("回撤 30% 指从近一年高点跌了 30%。市盈率（PE）分位 5% 指过去约 5% 的样本估值比现在低或相同。"
         "这些数字不能预测是否见底。债券看收益率分位，收益率越高，分位越高。", small)
    line(f'同组最多 {cfg["group_cap"]}% · 整体机动仓最多 {cfg["total_cap"]}% · 同时最多 {cfg["max_names"]} 个标的。'
         '有定投或其他账户持仓时合并检查，留意汇率、跨境基金溢价、交易费和最小交易单位。', small)
    line("年高取 252 个交易日最高收盘。指数可能采用跟踪基金估值。个股要核实利润、现金流和商业模式，"
         "现金流数据补齐且改善后才重新评估。美债按收益率分位独立筛选。仅供研究，不代下单。", small)
    url = "https://github.com/kdtmac/buffett-engine/blob/main/valuewatch/BACKTEST.md"
    text.append("近三年日线回测及局限 " + url)
    html.append(f'<a href="{url}" style="color:#0d5c53">查看近三年回测、交易和对照组</a>')
    url = url.replace("BACKTEST.md", "EARLY.md")
    text.append("指数观察的历史验证 " + url)
    html.append(f'<br><a href="{url}" style="color:#0d5c53">指数观察的历史验证</a>')
    html.append("</div></body></html>")
    return subject, "\n".join(text), "".join(html)


class MissingMailSettings(ValueError):
    """No configured delivery path, safe to report without naming the recipient."""


def credentials():
    single = os.getenv("QQ_MAIL", "").strip()
    if single:
        user, password = [v.strip() for v in single.splitlines() if v.strip()]
        if not re.fullmatch(r"[a-zA-Z0-9._+-]+@(?:vip\.)?qq\.com", user, re.I):
            raise ValueError("QQ_MAIL 格式错误")
        # A combined credential is bound to the QQ endpoint and can only mail itself.
        return "smtp.qq.com", 465, user, password, user
    if not all(os.environ.get(k, "").strip() for k in ("SMTP_HOST","SMTP_USER","SMTP_PASS","MAIL_TO")):
        raise MissingMailSettings

    host, user, password, to = (os.environ[k].strip() for k in ("SMTP_HOST","SMTP_USER","SMTP_PASS","MAIL_TO"))
    port = int(os.environ.get("SMTP_PORT") or 465)
    if not host or not user or not password or not re.fullmatch(r"[a-zA-Z0-9._+-]+@(?:vip\.)?qq\.com", to, re.I):
        raise ValueError("需配置单个 QQ 收件人和发信参数")
    return host, port, user, password, to


def send(content):
    host, port, user, password, to = credentials()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = user, to, content[0]
    msg.set_content(content[1])
    msg.add_alternative(content[2], subtype="html")
    ctx = ssl.create_default_context()
    starttls = port in (25, 587)
    client = (smtplib.SMTP(host, port, timeout=30) if starttls
              else smtplib.SMTP_SSL(host, port, context=ctx, timeout=30))
    with client as smtp:
        if starttls:
            smtp.starttls(context=ctx)
        smtp.login(user, password)
        if smtp.send_message(msg, from_addr=user, to_addrs=[to]):
            raise RuntimeError("delivery refused")

