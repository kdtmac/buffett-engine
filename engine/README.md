# buffett-engine 估值引擎（engine）

纯计算、零网络依赖、零第三方依赖的 Go 估值引擎。输入是数据层
（`datasource/`，Python）产出的 CanonicalFinancials JSON，输出中文
Markdown 估值报告。

## 构建与运行

```bash
cd engine
go build ./...
go test ./...

# 在仓库根目录下运行
go run ./engine/cmd/vale value \
  --input data/cache/us/aapl.json \
  --config config/default.json \
  --report examples/AAPL-report.md
```

参数：

- `--input`：数据层缓存 JSON（必填）
- `--config`：规则配置 JSON；缺省为内置默认值（与 `config/default.json` 相同；YAML 版仅供人类阅读）
- `--report`：报告输出路径；缺省打印到 stdout

退出码：`0` = 通过盈利可预测性硬门槛；`1` = 被淘汰（便于脚本/CI 区分）。

## 内部结构

| 包 | 职责 |
|---|---|
| `internal/model` | CanonicalFinancials 结构体、JSON 解码、年度序列助手 |
| `internal/config` | 阈值加载；10Y 国债收益率锚（美股=美债，A股/港股=中债；环境变量 `BUFFETT_TREASURY_{US,CN,HK}` 可覆盖） |
| `internal/gates` | 硬门槛：近 N 年归母净利润无亏损、负增长年数 ≤ 阈值；EPS CAGR |
| `internal/quality` | 护城河质量分（ROE 达标占比 / ROIC 均值 / 毛利率波动 / 杠杆，满分 100） |
| `internal/ownerearnings` | Owner Earnings 区间：保守（全额 Capex）与 Greenwald（维持性 Capex≈折旧）口径的 N 年均值 |
| `internal/valuation` | 可持续增长率（封顶/封底）、未来收益率反推、安全边际分档、Graham Number、股权债券对照 |
| `internal/provenance` | 出处渲染（数据源 · 字段标签 · 报表期） |
| `internal/report` | 中文 Markdown 报告组装 |

## 已知口径限制

- ROIC 简化口径（NOPAT≈归母净利润）在回购/财务公司资金重分类等情况下会失真（如 AAPL 经理、茅台超大现金池场景），仅作相对参照。
- 历史 PE 中位数需要多年行情序列，本版未集成，PE_target 采用兜底口径 `min(pe_cap, 1/要求OE收益率)`，较为保守。
- ΔWC 在数据层未提供 working_capital 序列时按 0 处理（偏乐观），报告中有注明。
