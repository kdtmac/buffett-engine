# Apple Inc.（US:AAPL）巴菲特式估值报告

> 生成时间 2026-09-23 13:59 ｜ 数据抓取于 2026-09-23T05:51:35+00:00 ｜ 币种 USD
> 现价 339.75 USD（来源: akshare(新浪美股日线), 2026-09-22）

## 一、盈利可预测性硬门槛

**结论：❌ 淘汰**

| 指标 | 结果 | 出处 |
|---|---|---|
| 归母净利润覆盖年数 | 2016~2025 共10年 | 〔SEC EDGAR · us-gaap:NetIncomeLoss · FY2025 10-K〕 |
| 亏损年 | 无 | 同上 |
| 负增长年 | 2019、2023、2024 | 同上 |
| EPS 19 年 CAGR | 3.62% | 〔SEC EDGAR · us-gaap:EarningsPerShareDiluted · FY2025 10-K〕 |

- 近 10 年中 3 年净利润负增长（[2019 2023 2024]），超过允许的 1 年

> 未通过硬门槛，以下质量与估值指标仅供参考，不构成买入依据。

## 二、护城河质量打分（100.0 / 100）

| 检查项 | 结果 | 是否达标 | 得分 | 口径 |
|---|---|---|---|---|
| ROE≥15% 年数占比 | 100.00% | ✅ | 40/40 | 口径: 归母净利润 ÷ 期末股东权益（简化，未用期初期末均值） |
| ROIC 均值≥15% | 57.27% | ✅ | 30/30 | 口径: NOPAT≈归母净利润 ÷ (长期债务+股东权益-现金) |
| 毛利率 10 年波动 <10pp | 9.09pp | ✅ | 15/15 | 口径: 每年 毛利÷收入 的 (最大值-最小值) |
| 杠杆（两项都过） | 债务/年均净利=0.79×，NetDebt/EBITDA=0.38 | ✅ | 15/15 | 口径: 长期债务≤4.00×年均净利润，或 NetDebt/EBITDA≤2.50；取最新年度长期债务 |

近三年关键科目出处：净利润 〔SEC EDGAR · us-gaap:NetIncomeLoss · FY2025 10-K〕；股东权益 〔SEC EDGAR · us-gaap:StockholdersEquity · FY2025 10-K〕；收入 〔SEC EDGAR · us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax · FY2025 10-K〕；毛利 〔SEC EDGAR · us-gaap:GrossProfit · FY2025 10-K〕。

## 三、Owner Earnings（近 5 年均值）

| 口径 | 年均值 | 说明 |
|---|---|---|
| OE 保守口径（全额 Capex） | **998.72亿USD** | NI + D&A − 全额 Capex − ΔWC |
| OE 乐观口径（维持性 Capex≈折旧） | **1000.75亿USD** | NI + D&A − min(D&A, Capex) − ΔWC（Greenwald） |

数据层未提供营运资本序列，ΔWC 按 0 处理（偏乐观，请知悉） 净利润出处 〔SEC EDGAR · us-gaap:NetIncomeLoss · FY2025 10-K〕，D&A 出处 〔SEC EDGAR · us-gaap:DepreciationDepletionAndAmortization · FY2025 10-K〕，Capex 出处 〔SEC EDGAR · us-gaap:PaymentsToAcquirePropertyPlantAndEquipment · FY2025 10-K〕。

逐年明细：

| 年度 | 净利润 | D&A | Capex | OE_low | OE_high |
|---|---|---|---|---|---|
| 2021 | 946.80亿USD | 112.84亿USD | 110.85亿USD | 948.79亿USD | 948.79亿USD |
| 2022 | 998.03亿USD | 111.04亿USD | 107.08亿USD | 1001.99亿USD | 1001.99亿USD |
| 2023 | 969.95亿USD | 115.19亿USD | 109.59亿USD | 975.55亿USD | 975.55亿USD |
| 2024 | 937.36亿USD | 114.45亿USD | 94.47亿USD | 957.34亿USD | 957.34亿USD |
| 2025 | 1120.10亿USD | 116.98亿USD | 127.15亿USD | 1109.93亿USD | 1120.10亿USD |

## 四、主估值（Buffettology 未来收益率反推）

| 参数 | 数值 | 出处/口径 |
|---|---|---|
| 当前 EPS（摊薄） | 7.46 | 〔SEC EDGAR · us-gaap:EarningsPerShareDiluted · FY2025 10-K〕 |
| 可持续增长率 g | 15.00% | ROE 中位数 118.97% × 留存率 77%，封顶 15% |
| PE_target | 6.7 | 本版本未集成历史行情 PE 序列，采用兜底口径: min(PE 天花板, 1÷要求 OE 收益率) |
| 持有期 | 10 年 | 配置 horizon_years |
| 十年后股价估计 | 201.20 | EPS₀×(1+g)¹⁰×PE_target |
| 累计分红估计 | 34.89 | 分红率按最近留存率反面、随 EPS 增长 |
| 未来总回报对应价格 | **236.09** | 上述两项之和 |

**隐含年化收益率：-3.57% → 分档：放弃**（≥15% 买入参考；≥12% 观察持有；否则放弃）

### 安全边际对照

| 指标 | 数值 |
|---|---|
| 内在价值估计（按 15% 折现 10 年） | 58.36 |
| 现价 / 内在价值 | 5.82 |
| 安全边际分档 | **不买**（≤0.65 深度买入区；≤0.85 买入区；否则不买） |

## 五、股权债券对照（E/P vs 10Y 国债）

| 指标 | 数值 |
|---|---|
| 盈利收益率 E/P | 2.20% |
| 10Y 国债收益率锚（US 市场） | 3.00% |
| 利差 | -0.80pp |

⚠️ 利差 -0.80pp < 2.00pp：相对无风险利率缺乏补偿，警惕估值过高。

## 六、辅助锚：Graham Number

Graham Number = √(22.5 × EPS 7.46 × BVPS) = **28.71 USD**（EPS 出处 〔SEC EDGAR · us-gaap:EarningsPerShareDiluted · FY2025 10-K〕，BVPS 由股东权益 〔SEC EDGAR · us-gaap:StockholdersEquity · FY2025 10-K〕 与股本≈净利润/EPS 推算）
现价（339.75）高于 Graham Number，超出格雷厄姆口径的防御型上限。

## 附录：数据序列出处一览

| 序列 | 覆盖范围与出处 |
|---|---|
| 营业收入 | 2017~2025 共9年（SEC EDGAR · us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax） |
| 毛利 | 2007~2025 共19年（SEC EDGAR · us-gaap:GrossProfit） |
| 归母净利润 | 2007~2025 共19年（SEC EDGAR · us-gaap:NetIncomeLoss） |
| 股东权益 | 2006~2025 共20年（SEC EDGAR · us-gaap:StockholdersEquity） |
| 经营现金流 | 2007~2025 共18年（SEC EDGAR · us-gaap:NetCashProvidedByUsedInOperatingActivities） |
| 资本开支 | 2013~2025 共13年（SEC EDGAR · us-gaap:PaymentsToAcquirePropertyPlantAndEquipment） |
| 折旧摊销 | 2015~2025 共11年（SEC EDGAR · us-gaap:DepreciationDepletionAndAmortization） |
| 长期债务 | 2014~2025 共12年（SEC EDGAR · us-gaap:LongTermDebtNoncurrent） |
| 现金 | 2006~2025 共20年（SEC EDGAR · us-gaap:CashAndCashEquivalentsAtCarryingValue） |
| 摊薄 EPS | 2007~2025 共19年（SEC EDGAR · us-gaap:EarningsPerShareDiluted） |
| 分红 | 2013~2025 共13年（SEC EDGAR · us-gaap:PaymentsOfDividends） |
| 营运资本 | 缺失 |

---

> **免责声明**：本报告由开源工具全自动生成，所有数字均来自公开财务披露与行情数据并标注出处，仅供学习研究，不构成投资建议。数据可能存在口径调整、披露缺漏或抓取错误，请以原始财报为准。
