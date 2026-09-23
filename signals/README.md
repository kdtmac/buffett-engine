# 每日策略信号（513870 纳指100ETF）

每个 A 股交易日收盘后由 GitHub Action 自动运行 `signal_513870.py`，
计算三个信号并发邮件提醒。

## 策略规则（已定稿，勿擅自改）

1. **趋势闸门（10 月均线）**：取月线月末收盘价序列，算最近 10 个月月末收盘的
   均值（当前月用最新价作为临时月末值）。最新价 > 均线 → **持有**；
   最新价 < 均线 → **空仓**（权益转长债/货币）。
2. **股灾网格加仓**：价格相对历史最高收盘价（ATH，后复权口径）回撤
   >30% / >40% / >50% 各触发一档加仓；报告当前第几档（0~3）与下一档触发价。
3. **QDII 溢价预警**：溢价率 = 市价/净值 − 1。QDII 净值有 **T+1 滞后**，
   故标注"近似"。溢价 >3% 提示"不建议追买"。净值接口失败时标注"数据不可用"，
   不会导致整个任务失败。

513870 于 2023-11 上市；若月线样本不足 10 个月，脚本会用全部可用月数并在
报告中注明"样本不足 10 月，仅供参考"。

## 每天邮件长什么样

主题一行看清结论：

```
【513870】持有 | +8.2%偏离均线 | 回撤-5.3%(第0档) | 2026-09-23
```

正文（HTML，兼纯文本 fallback）即 Markdown 报告：现价 / 10 月均线 / 偏离 /
趋势结论、ATH 与回撤档位与下一档触发价、净值与溢价率。

数据拉取连续失败时会发 **失败提醒邮件**（主题含"信号生成失败"）——
没收到邮件不等于一切正常这句话靠它来兜底（前提是 SMTP 已配置）。

## 需要配置的 GitHub Secrets

仓库 → Settings → Secrets and variables → Actions → New repository secret：

| Secret | 说明 |
|---|---|
| `SMTP_HOST` | SMTP 服务器，如 `smtp.qq.com` / `smtp.163.com` |
| `SMTP_PORT` | 端口，QQ/163 的 SSL 端口都是 `465`（163 也可用 `994`） |
| `SMTP_USER` | 发件邮箱地址本身，如 `you@qq.com` |
| `SMTP_PASS` | **SMTP 授权码**，不是邮箱登录密码 |
| `MAIL_TO` | 收件邮箱（可与发件箱相同） |

### QQ 邮箱获取授权码

1. 网页登录 QQ 邮箱 → 顶部 **设置** → **账户** 标签；
2. 找到"POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV服务"，开启 **IMAP/SMTP服务**；
3. 按提示用手机发短信验证后，获得一串 **授权码**；
4. `SMTP_HOST=smtp.qq.com`、`SMTP_PORT=465`、`SMTP_USER=你的QQ邮箱`、`SMTP_PASS=授权码`。

### 163 邮箱

设置 → POP3/SMTP/IMAP → 开启 SMTP 服务并生成客户端授权码；
`SMTP_HOST=smtp.163.com`、`SMTP_PORT=465`（也支持 `994`）、其余同上。

## 本地手动运行

```bash
pip install -r requirements-signals.txt
python signals/signal_513870.py        # 不配 SMTP 时只打印报告并写 signals/out/latest.md
```

配好五个环境变量后运行即发真邮件。脚本除邮件发送失败（exit 1）外一律 exit 0。

## 数据源

- 行情：`akshare.fund_etf_hist_em(symbol="513870", adjust="hfq")`（东财后复权，
  实测 akshare 1.18.64 可用），失败时兜底 `fund_etf_hist_sina`（新浪，不复权）；
- 净值：`akshare.fund_etf_fund_daily_em()`（东财基金日快照；QDII 当日净值未披露
  时自动取最新有值的交易日）。注：`fund_etf_fund_info_em` 在 akshare 1.18.64
  解析已坏，**不要**用它。
