# buffett-engine

> [全球低估日报](valuewatch/README.md)　每天北京时间 08:17 扫描中外股票、指数和美债，列出候选、累计仓位上限与暂停原因。可查看[运行状态](https://github.com/kdtmac/buffett-engine/actions/workflows/valuewatch.yml)、[近三年日线回测](valuewatch/BACKTEST.md)和[历史压力测试](valuewatch/RESEARCH.md)。

> 📮 **每日信号 Action**：513870（纳指100ETF）趋势闸门 + 股灾网格 + QDII 溢价预警，每交易日收盘后自动邮件提醒 —— 见 [signals/README.md](signals/README.md)。

**完全基于数据的巴菲特/芒格式长期持有估值引擎。** 输入一个股票代码
（A 股 / 美股 / 港股），无需人工理解公司业务，自动拉取 10 年以上财务与行情
数据，输出：质量打分、Owner Earnings 区间、内在价值区间、安全边际分档，
以及**每个数字的出处**（数据源 + 报表期 + 字段标签）。

## 架构

```
                ┌─────────────────────────────────────────────┐
  数据源        │  US: SEC EDGAR companyfacts XBRL（免费无key）│
                │  CN: akshare(东方财富三表) + baostock(行情)  │
                │  HK: akshare(东方财富港股)                   │
                └──────────────┬──────────────────────────────┘
                               │ HTTP（仅数据层联网）
                               ▼
   ┌────────────────────────────────────────────────────────┐
   │ datasource/  Python（akshare / baostock / requests）    │
   │  ┌──────────────────────────────────────────────────┐  │
   │  │ CanonicalFinancials：统一 JSON Schema             │  │
   │  │ 每条年度数据带 provenance(source/tag/fiscal_period)│  │
   │  └──────────────────────────────────────────────────┘  │
   │  缓存: data/cache/{market}/{ticker}.json                │
   └──────────────────────────┬─────────────────────────────┘
                              │ 本地 JSON 文件（唯一接口）
                              ▼
   ┌────────────────────────────────────────────────────────┐
   │ engine/  Go（纯计算，零网络、零第三方依赖）             │
   │  gates → quality → ownerearnings → valuation → report  │
   │  输出: 中文 Markdown 报告（含逐项出处）                │
   └────────────────────────────────────────────────────────┘
```

Python 只管"取数与标准化"，Go 只管"规则与计算"，两边通过磁盘上的
JSON 缓存解耦——引擎可离线、可在 CI 中确定性运行。

## 快速开始

依赖：Python ≥3.10、Go ≥1.22。

```bash
# 1. 安装数据层
cd datasource && pip install -e . && cd ..

# 2. 拉取数据（写入 data/cache/）
python -m buffett_datasource.cli fetch --ticker AAPL   --market US
python -m buffett_datasource.cli fetch --ticker 600519 --market CN

# 3. 估值（输出中文 Markdown 报告）
cd engine && go build ./... && cd ..
./engine/vale value --input data/cache/us/aapl.json \
  --report out.md          # Windows: engine\vale.exe
```

现成示例见 `examples/`（真实抓取的 AAPL / 600519 缓存 JSON 与报告）。

## 估值规则一览

所有阈值都在 `config/default.yaml` / `config/default.json` 中，可整体覆盖
（`--config` 指向自定义 JSON）：

1. **硬门槛**：近 10 年（下限 7 年）归母净利润无亏损年，负增长年 ≤1 年；不通过直接淘汰并写明原因。
2. **护城河质量分（100）**：ROE≥15% 年数占比（40）、ROIC 均值≥15%（30）、毛利率 10 年波动 <10pp（15）、杠杆（15）。
3. **可持续增长率** g = ROE 中位数 × 留存率，封顶 15%、下限 0%。
4. **Owner Earnings 区间**：保守口径（全额 Capex）与 Greenwald 口径（维持性 Capex≈折旧）的 5 年均值。
5. **主估值（Buffettology 反推）**：未来价 = EPS₀×(1+g)¹⁰×PE_target + 累计分红估计；隐含年化 ≥15% 买入参考、12%~15% 观察持有、<12% 放弃。
6. **安全边际分档**：现价 ≤0.65×内在价值 = 深度买入区；≤0.85 = 买入区；否则不买。
7. **股权债券对照**：E/P 与 10 年国债收益率（美股=美债、A股/港股=中债，默认 3.0%/1.8%）利差 <2pp 告警。
8. **辅助锚**：Graham Number = √(22.5×EPS×BVPS)。

## 数据源说明

| 市场 | 基本面 | 行情 | 备注 |
|---|---|---|---|
| US | SEC EDGAR companyfacts XBRL，免费无 key，≤10 req/s 自带限流；UA 声明身份 | Alpha Vantage（配置 `ALPHA_VANTAGE_KEY`，可选）→ akshare 新浪美股日线 | 多 us-gaap 标签并存时优先"覆盖最新财年 + 最长连续序列" |
| CN | akshare 东方财富按报告期三表，免费无 key | baostock 日 K | 接口限流自动重试 3 次并给出明确报错 |
| HK | akshare 东方财富港股财报 | akshare 港股日线 | 半年报口径常见，序列稀疏时引擎按下限规则容缺 |

刻意**未**采用的依赖：yfinance（大陆被封且财报仅 4 年）、FMP（免费档无三表）、
Marketstack（免费档功能不足）、SimFin（数据不可打包再分发）、stooq（已上 PoW 反爬）。

## 贡献指南

1. 数据层与引擎之间的唯一契约是 `CanonicalFinancials` JSON Schema
   （`datasource/src/buffett_datasource/schema.py` 与 `engine/internal/model/model.go`），
   修改须两边同步并保持向后兼容。
2. 新估值规则请实现为独立包或配置项，默认值进 `config/default.json|yaml`，
   并在 `gates/quality/valuation` 风格位置附单测（fixture 用手工构造序列）。
3. 任何新数字进报告时必须带 provenance。
4. 提交信息遵循 Conventional Commits（`feat:` / `fix:` / `docs:` 等）。

## 免责声明

本项目仅供学习研究。所有输出均为规则化计算的机械结果，不构成投资建议。
公开数据源可能存在披露缺漏、口径调整或抓取错误，关键决策请以公司原始财报
（10-K / 年报）为准。作者与贡献者不对任何投资损失负责。
