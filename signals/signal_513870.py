"""513870（纳指100ETF，QDII）每日策略信号 + 邮件提醒。

策略规则：
1. 趋势闸门（10 月均线）：最近 10 个月月末收盘均值（当月用最新价作临时月末值）。
   最新价 > 均线 → 持有；最新价 < 均线 → 空仓（权益转长债/货币）。
2. 股灾网格加仓：相对历史最高收盘价（后复权）回撤 >30%/>40%/>50% 各触发一档。
3. QDII 溢价预警：溢价率 = 市价/净值 − 1（净值 T+1 滞后，近似）；>3% 不建议追买。

用法：python signals/signal_513870.py
- 报告打到 stdout，同时写 signals/out/latest.md；
- 配置了 SMTP_* / MAIL_TO 环境变量则发 HTML 邮件；没配置只打印，不报错；
- 数据拉取失败也会发失败提醒邮件（避免"没收到邮件=一切正常"）；
- 除邮件发送失败（exit 1）外一律 exit 0。
"""

from __future__ import annotations

import os
import smtplib
import ssl
import sys
import time
from datetime import date
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from html import escape
from pathlib import Path

SYMBOL = "513870"
FUND_NAME = "纳指ETF富国"
MA_MONTHS = 10
DRAWDOWN_TIERS = [0.30, 0.40, 0.50]  # 回撤加仓档位
PREMIUM_WARN = 0.03  # QDII 溢价预警线
OUT_FILE = Path(__file__).resolve().parent / "out" / "latest.md"
RETRIES = 4


def _retry(fn, label: str):
    last_err: Exception | None = None
    for attempt in range(RETRIES):
        try:
            return fn()
        except Exception as e:  # 东财/新浪接口偶发断连，重试即可
            last_err = e
            print(f"[warn] {label} 第 {attempt + 1}/{RETRIES} 次失败: {type(e).__name__}: {e}")
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"{label} 连续 {RETRIES} 次失败: {last_err}")


def fetch_daily() -> tuple[list[tuple[date, float]], str]:
    """全历史日线收盘价，返回 [(date, close)] 与行情来源/复权口径说明。"""
    import akshare as ak

    try:
        df = _retry(
            lambda: ak.fund_etf_hist_em(symbol=SYMBOL, adjust="hfq"),
            "fund_etf_hist_em(东财,后复权)",
        )
        rows = [
            (r["日期"].date() if hasattr(r["日期"], "date") else date.fromisoformat(str(r["日期"])), float(r["收盘"]))
            for _, r in df.iterrows()
        ]
        return rows, "akshare fund_etf_hist_em（东财，后复权 hfq）"
    except RuntimeError:
        df = _retry(
            lambda: ak.fund_etf_hist_sina(symbol=f"sh{SYMBOL}"),
            "fund_etf_hist_sina(新浪,不复权)",
        )
        rows = [
            (r["date"].date() if hasattr(r["date"], "date") else date.fromisoformat(str(r["date"])), float(r["close"]))
            for _, r in df.iterrows()
        ]
        return rows, "akshare fund_etf_hist_sina（新浪，不复权 —— 兜底来源，注意口径差异）"


def month_ends(rows: list[tuple[date, float]]) -> list[tuple[str, float]]:
    """月末收盘序列；当前月用最新价作为临时月末值。"""
    by_month: dict[str, tuple[date, float]] = {}
    for d, c in rows:
        key = f"{d.year:04d}-{d.month:02d}"
        if key not in by_month or d > by_month[key][0]:
            by_month[key] = (d, c)
    return [(k, by_month[k][1]) for k in sorted(by_month)]


def trend_gate(rows: list[tuple[date, float]]) -> dict:
    me = month_ends(rows)
    window = me[-MA_MONTHS:]
    ma = sum(c for _, c in window) / len(window)
    latest_d, latest = rows[-1]
    dev = latest / ma - 1
    return {
        "latest_date": latest_d,
        "latest": latest,
        "ma": ma,
        "dev": dev,
        "months_used": len(window),
        "sample_short": len(window) < MA_MONTHS,
        "hold": latest > ma,
    }


def drawdown_grid(rows: list[tuple[date, float]]) -> dict:
    ath = max(c for _, c in rows)
    latest = rows[-1][1]
    dd = latest / ath - 1  # 负值
    tier = sum(1 for t in DRAWDOWN_TIERS if -dd > t)
    if tier < len(DRAWDOWN_TIERS):
        next_t = DRAWDOWN_TIERS[tier]
        next_price = ath * (1 - next_t)
    else:
        next_t, next_price = None, None
    return {"ath": ath, "dd": dd, "tier": tier, "next_t": next_t, "next_price": next_price}


def fetch_nav() -> dict | None:
    """最新净值与溢价率。失败返回 None（不阻塞主流程）。

    用 fund_etf_fund_daily_em（东财基金日快照）：QDII 当日净值常未披露，
    逐列找最新一个有数值的"单位净值"；市价取快照里的当日市价。
    """
    import akshare as ak

    try:
        df = _retry(ak.fund_etf_fund_daily_em, "fund_etf_fund_daily_em(东财,净值快照)")
        row = df[df["基金代码"].astype(str) == SYMBOL]
        if row.empty:
            return None
        row = row.iloc[0]
        nav_cols = sorted(
            (c for c in df.columns if c.endswith("-单位净值")), reverse=True
        )
        nav, nav_date = None, None
        for c in nav_cols:
            v = str(row[c])
            if v not in ("---", "nan", ""):
                nav = float(v)
                nav_date = c[:10]
                break
        if nav is None:
            return None
        price_v = str(row.get("市价", "---"))
        price = float(price_v) if price_v not in ("---", "nan", "") else None
        return {"nav": nav, "nav_date": nav_date, "price": price}
    except Exception as e:
        print(f"[warn] 净值获取失败: {type(e).__name__}: {e}")
        return None


def build_report(trend: dict, grid: dict, nav: dict | None, source: str) -> tuple[str, str]:
    """返回 (markdown, 邮件主题)。"""
    d = trend["latest_date"].isoformat()
    state = "持有" if trend["hold"] else "空仓（权益转长债/货币）"
    adjust_label = "后复权" if "hfq" in source else "不复权"
    premium = None
    if nav and nav.get("price"):
        premium = nav["price"] / nav["nav"] - 1

    subject = (
        f"【{SYMBOL}】{'持有' if trend['hold'] else '空仓'} | "
        f"{trend['dev']:+.1%}偏离均线 | 回撤{grid['dd']:.1%}(第{grid['tier']}档) | {d}"
    )

    lines = [
        f"# {SYMBOL} {FUND_NAME} 每日信号（{d}）",
        "",
        f"- **现价**: {trend['latest']:.3f}（{source}）",
        f"- **10 月均线**: {trend['ma']:.3f}（用 {trend['months_used']} 个月月末值" +
        ("，**样本不足 10 个月，仅供参考**" if trend["sample_short"] else "") + "）",
        f"- **偏离均线**: {trend['dev']:+.2%} → 趋势闸门结论：**{state}**",
        "",
        "## 股灾网格加仓",
        "",
        f"- 历史最高收盘（ATH，{adjust_label}口径）: {grid['ath']:.3f}",
        f"- 当前回撤: **{grid['dd']:.2%}** → 处于第 **{grid['tier']}** 档"
        f"（档位线：回撤 >30% />40% />50% 各触发一档）",
    ]
    if grid["next_price"] is not None:
        lines.append(f"- 下一档（>{grid['next_t']:.0%}）触发价: **{grid['next_price']:.3f}**")
    else:
        lines.append("- 已触发全部三档，无下一档")
    lines += ["", "## QDII 溢价预警", ""]
    if nav and premium is not None:
        warn = " ⚠️ **不建议追买**" if premium > PREMIUM_WARN else ""
        lines += [
            f"- 最新净值: {nav['nav']:.4f}（{nav['nav_date']}，QDII 净值 T+1 滞后，**近似值**）",
            f"- 市价/净值 溢价率: **{premium:+.2%}**{warn}",
        ]
    elif nav:
        lines.append(f"- 已有净值 {nav['nav']:.4f}（{nav['nav_date']}），但快照市价缺失，无法计算溢价率")
    else:
        lines.append("- 净值数据**不可用**（接口失败），溢价预警本次跳过")
    lines += [
        "",
        "---",
        "> 自动信号，仅供个人参考，不构成投资建议。",
    ]
    return "\n".join(lines), subject


def send_mail(subject: str, md: str) -> None:
    host = os.environ.get("SMTP_HOST")
    user = os.environ.get("SMTP_USER")
    password = os.environ.get("SMTP_PASS")
    mail_to = os.environ.get("MAIL_TO")
    if not all([host, user, password, mail_to]):
        print("未配置 SMTP（SMTP_HOST/SMTP_USER/SMTP_PASS/MAIL_TO），仅打印报告，不发邮件。")
        return
    port = int(os.environ.get("SMTP_PORT", "465"))

    msg = MIMEMultipart("alternative")
    msg["From"] = user
    msg["To"] = mail_to
    msg["Subject"] = Header(subject, "utf-8")
    msg.attach(MIMEText(md, "plain", "utf-8"))
    html = f'<pre style="font-family:monospace;font-size:14px;white-space:pre-wrap">{escape(md)}</pre>'
    msg.attach(MIMEText(html, "html", "utf-8"))

    ctx = ssl.create_default_context()
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with smtplib.SMTP_SSL(host, port, context=ctx, timeout=30) as smtp:
                smtp.login(user, password)
                smtp.sendmail(user, [mail_to], msg.as_string())
            print(f"邮件已发送至 {mail_to}: {subject}")
            return
        except Exception as e:
            last_err = e
            print(f"[warn] SMTP 发送第 {attempt + 1}/3 次失败: {e}")
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"邮件发送失败: {last_err}")


def main() -> int:
    today = date.today().isoformat()
    try:
        rows, source = fetch_daily()
        if not rows:
            raise RuntimeError("行情序列为空")
        trend = trend_gate(rows)
        grid = drawdown_grid(rows)
        nav = fetch_nav()
        md, subject = build_report(trend, grid, nav, source)
    except Exception as e:
        md, subject = (
            f"# 【{SYMBOL}】每日信号生成失败（{today}）\n\n数据拉取失败: **{type(e).__name__}: {e}**\n\n"
            "提示：数据源接口偶发故障，请关注明天的信号或手动重跑。",
            f"【{SYMBOL}】信号生成失败 | {today}",
        )
        print(md)
        try:
            send_mail(subject, md)
        except RuntimeError as e2:
            print(f"[error] {e2}")
            return 1
        return 0

    print(md)
    try:
        OUT_FILE.parent.mkdir(parents=True, exist_ok=True)
        OUT_FILE.write_text(md, encoding="utf-8")
    except Exception as e:
        print(f"[warn] 写文件失败（不影响流程）: {e}")
    try:
        send_mail(subject, md)
    except RuntimeError as e:
        print(f"[error] {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
