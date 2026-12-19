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


def exposure(raw, fund, rows, today, cfg):
    if not raw:
        return {}, "尚未输入持仓。下列为累计仓位上限，下单前扣除已有股票及基金内的同类敞口。"
    try:
        p = json.loads(raw)
        if not 0 <= (today-date.fromisoformat(p["asof"])).days <= 31:
            raise ValueError
        weights = p["weights"]
        if any(type(v) not in (float, int) or not 0 <= v <= 100 for v in weights.values()) or sum(weights.values())>100:
            raise ValueError
        ids = {r["symbol"] for r in rows}
        if set(weights)-ids-{"513050"} or not isinstance(p.get("hold", []), list) or set(p.get("hold", []))-ids:
            raise ValueError
        groups = {}
        for r in rows:
            group = r["group"]
            groups[group] = groups.get(group, 0) + weights.get(r["symbol"], 0)
        groups["中国互联网"] = groups.get("中国互联网", 0) + weights.get("513050",0)
        budget = max(0, cfg["total_cap"] - sum(weights.values()))
        targets = {}
        for r in rows:
            s, group = r["symbol"], r["group"]
            w = weights.get(s, 0)
            if s in p.get("hold", []):
                targets[s] = "已设暂停新增"
                continue
            if group == "中国互联网" and weights.get("513050",0):
                if s not in fund[1]:
                    targets[s] = "基金重叠不明，暂停新增"
                    continue
                w += weights["513050"]*fund[1][s]/100
            gap = max(0, min(r["target"] - w, budget, cfg["group_cap"]-groups[group]))
            groups[group] += gap
            budget -= gap
            targets[s] = f"已知敞口约{w:.2f}% · 最多补{math.floor(gap*100)/100:.2f}个百分点"
        return targets, f"已计入 {p['asof']} 所填仓位，未填按零处理。仅自动穿透 513050 的已披露重仓股，其他基金重叠需手动核对。"
    except Exception:
        return {r["symbol"]: "持仓待核，暂停新增" for r in rows}, "持仓配置有误或超过31天，请更新后再评估。"


def describe(r):
    parts = []
    if r["asof"]:
        parts.append(f'{r["asof"]} 收 {r["close"]:,.2f} {r["currency"]}，年高 {r["peak"]:,.2f}，回撤 {r["dd"]:.1f}%')
    if r["pe"] is not None:
        parts.append(f'PE {r["pe"]:.2f} 倍')
    if r["yield_pct"] is not None:
        parts.append(f'国债收益率 {r["yield_pct"]:.2f}%')
    if r["percentile"] is not None:
        parts.append(f'{r["stamp"]} · 近{r["years"]:g}年分位 {r["percentile"]:.1f}%')
    return " · ".join(parts)


def render(bundle, raw=""):
    rows = bundle["rows"]
    cfg, day, fund = bundle["cfg"], bundle["date"], bundle["fund"]
    rows = sorted(rows, key=lambda r: (not r["target"], -r["stage"], r["kind"]=="stock",
                                        -float(r["dd"] or 0), r["symbol"]))
    extra, disclaimer = exposure(raw, fund, rows, date.fromisoformat(day), cfg)
    choices = [r for r in rows if r["target"]]
    total = sum(r["target"] for r in choices)
    missing = sum(r["status"]=="missing" for r in rows)
    highlights = "、".join(f'{r["name"]} {r["trade"]} ≤{r["target"]:g}%' for r in choices[:4])
    subject = f'全球低估日报 | {day} | ' + (f'{len(choices)} 个候选 · {choices[0]["trade"]}' if choices else "暂无新增")
    intro = (f"优先复核 {highlights}。共{len(choices)}项，模型上限合计 {total:g}%。"
             if choices else "今日暂无通过全部条件的新增机会，保留机动资金。")
    if missing:
        intro += f" {missing} 项数据不足，暂停判断。"
    text, html = [subject], ['<html lang="zh-CN"><body style="margin:0;background:#f2f5f7">'
        '<div style="max-width:680px;margin:auto;padding:18px;font:15px/1.65 sans-serif;color:#1b3041">']
    def line(s, style=""):
        text.append(s)
        html.append(f'<div style="margin:6px 0;{style}">{escape(s)}</div>')
    heading = "font-weight:bold;font-size:18px;color:#0d5c53;margin-top:22px"
    small = "font-size:13px;color:#526579"
    line(f'全球低估日报　{bundle["time"]} 北京时间 · v{cfg["version"]}', small)
    line(intro, "font-size:21px;font-weight:bold")
    line("仓位均占全部可投资资产。当天显示的是累计上限，不能按日重复买入。信号消失只暂停新增，无自动卖出指令。")
    line(disclaimer, small)
    if any(r["group"] == "中国互联网" for r in choices):
        line("已有中概互联仓位时，先核对恒生科技、腾讯和阿里等重叠敞口。未核清前，这组暂不加仓。", small)
    if fund[1].get("0700.HK"):
        line(f'持有中概互联 513050 时，每 1% 基金仓位约含 {fund[1]["0700.HK"]/100:.3f}% 腾讯敞口'
             f'（{fund[0]} 披露，权重会变）。', small)
    else:
        line("513050 持仓数据未核实，持有时需先核对腾讯、阿里等重叠风险。", small)
    states = [("candidate","可分批评估"), ("blocked","基本面或现金流待复核"), ("budget","预算限制"),
              ("wait","等待条件"), ("watch","观察资产"), ("missing","数据不足")]
    for status, title in states:
        batch = [r for r in rows if r["status"] == status]
        if not batch:
            continue
        line(f"{title} · {len(batch)}", heading)
        for r in batch:
            text.append("")
            html.append('<div style="background:#fff;border-radius:8px;margin:10px 0;padding:10px 15px">')
            action = f'第{r["stage"]}档 ≤{r["target"]:g}%' if r["target"] else "暂不新增"
            line(f'{r["name"]}　{r["trade"]}　{action} {r["change"]}', "font-weight:bold")
            if r["target"] and r["stage"] > 1:
                line(f'若从零建仓，首笔上限 {min(r["target"], cfg[r["kind"]][0]):g}%，复核后再分批。', small)
            if r["symbol"] in extra:
                line(extra[r["symbol"]], "font-weight:bold;color:#885427")
            line(r["reason"])
            for item in (describe(r),r["detail"],r["next"] if status in ("wait","candidate") else "",
                         " · ".join(r["warnings"]) if status in ("missing","blocked") else ""):
                if item:
                    line(item, small)
            links = re.findall(r'https?://[^\s]+', r["source"])
            text.append(r["source"])
            for i, url in enumerate(links):
                html.append(f'<a href="{escape(url, quote=True)}" style="font-size:12px;color:#22675b">核对来源 {i+1}</a>　')
            html.append("</div>")
    line("怎样使用这份提醒", heading)
    line(f'同组最多 {cfg["group_cap"]}% · 整体机动仓最多 {cfg["total_cap"]}% · 同时最多 {cfg["max_names"]} 个标的。'
         '有定投或其他账户持仓时合并检查，留意汇率、跨境基金溢价、交易费和最小交易单位。', small)
    line("年高取 252 个交易日最高收盘。指数可能采用跟踪基金估值。个股要核实利润、现金流和商业模式，"
         "现金流数据补齐且改善后才重新评估。美债按收益率分位独立筛选。仅供研究，不代下单。", small)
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

