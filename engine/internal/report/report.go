// Package report 生成中文 Markdown 估值报告：门槛结论、质量打分、
// Owner Earnings 区间、估值区间与安全边际分档，并为每个关键数字标注出处。
package report

import (
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/gates"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
	"github.com/kdtmac/buffett-engine/engine/internal/ownerearnings"
	"github.com/kdtmac/buffett-engine/engine/internal/provenance"
	"github.com/kdtmac/buffett-engine/engine/internal/quality"
	"github.com/kdtmac/buffett-engine/engine/internal/valuation"
)

type Input struct {
	Fin *model.CanonicalFinancials
	Cfg config.Config
	G   gates.Result
	Q   quality.Result
	OE  ownerearnings.Result
	V   valuation.Result
}

func Generate(in Input) string {
	fin := in.Fin
	var b strings.Builder
	w := func(format string, args ...any) { fmt.Fprintf(&b, format+"\n", args...) }

	name := fin.CompanyName
	if name == "" {
		name = fin.Ticker
	}
	w("# %s（%s:%s）巴菲特式估值报告", name, fin.Market, fin.Ticker)
	w("")
	w("> 生成时间 %s ｜ 数据抓取于 %s ｜ 币种 %s", time.Now().Format("2006-01-02 15:04"), fin.FetchedAt, fin.Currency)
	if fin.Price != nil {
		w("> 现价 %.2f %s（来源: %s, %s）", fin.Price.Value, fin.Price.Currency, fin.Price.Source, fin.Price.AsOf)
	} else {
		w("> ⚠️ 未取得现价，所有含现价的结论（收益率分档、安全边际、股权债券对照）均无法计算")
	}
	w("")

	// ---------- 1. 硬门槛 ----------
	w("## 一、盈利可预测性硬门槛")
	w("")
	if in.G.Pass {
		w("**结论：✅ 通过**")
	} else {
		w("**结论：❌ 淘汰**")
	}
	w("")
	w("| 指标 | 结果 | 出处 |")
	w("|---|---|---|")
	ni := fin.Window(model.KeyNetIncome, in.Cfg.YearsTarget)
	if len(ni) > 0 {
		w("| 归母净利润覆盖年数 | %d~%d 共%d年 | %s |", ni[0].Year, ni[len(ni)-1].Year, len(ni), provenance.Ref(ni[len(ni)-1]))
	}
	w("| 亏损年 | %s | 同上 |", yearsOr(in.G.LossYears, "无"))
	w("| 负增长年 | %s | 同上 |", yearsOr(in.G.DeclineYears, "无"))
	if !math.IsNaN(in.G.EPSCAGR) {
		w("| EPS %d 年 CAGR | %.2f%% | %s |", in.G.EPSYears, in.G.EPSCAGR*100, provenance.LatestRef(fin, model.KeyEPS))
	}
	w("")
	for _, reason := range in.G.Reasons {
		w("- %s", reason)
	}
	if !in.G.Pass {
		w("")
		w("> 未通过硬门槛，以下质量与估值指标仅供参考，不构成买入依据。")
	}
	w("")

	// ---------- 2. 质量分 ----------
	w("## 二、护城河质量打分（%.1f / 100）", in.Q.Total)
	w("")
	w("| 检查项 | 结果 | 是否达标 | 得分 | 口径 |")
	w("|---|---|---|---|---|")
	for _, c := range in.Q.Checks {
		mark := "❌"
		if c.Pass {
			mark = "✅"
		}
		w("| %s | %s | %s | %.0f/%.0f | %s |", c.Name, c.Value, mark, c.Score, c.Max, c.Detail)
	}
	w("")
	w("近三年关键科目出处：净利润 %s；股东权益 %s；收入 %s；毛利 %s。",
		provenance.LatestRef(fin, model.KeyNetIncome),
		provenance.LatestRef(fin, model.KeyEquity),
		provenance.LatestRef(fin, model.KeyRevenue),
		provenance.LatestRef(fin, model.KeyGrossProfit))
	w("")

	// ---------- 3. Owner Earnings ----------
	w("## 三、Owner Earnings（近 %d 年均值）", in.Cfg.OELookbackYears)
	w("")
	if in.OE.Available {
		w("| 口径 | 年均值 | 说明 |")
		w("|---|---|---|")
		w("| OE 保守口径（全额 Capex） | **%s** | NI + D&A − 全额 Capex − ΔWC |", yi(in.OE.MeanLow, fin.Currency))
		w("| OE 乐观口径（维持性 Capex≈折旧） | **%s** | NI + D&A − min(D&A, Capex) − ΔWC（Greenwald） |", yi(in.OE.MeanHigh, fin.Currency))
		w("")
		w("%s 净利润出处 %s，D&A 出处 %s，Capex 出处 %s。",
			in.OE.WCAssumption,
			provenance.LatestRef(fin, model.KeyNetIncome),
			provenance.LatestRef(fin, model.KeyDA),
			provenance.LatestRef(fin, model.KeyCapex))
		w("")
		w("逐年明细：")
		w("")
		w("| 年度 | 净利润 | D&A | Capex | OE_low | OE_high |")
		w("|---|---|---|---|---|---|")
		for _, d := range in.OE.Years {
			w("| %d | %s | %s | %s | %s | %s |",
				d.Year, yi(d.NI, fin.Currency), yi(d.DA, fin.Currency), yi(d.Capex, fin.Currency),
				yi(d.OELow, fin.Currency), yi(d.OEHigh, fin.Currency))
		}
	} else {
		w("净利润、折旧摊销、资本开支三者无共同年度，无法计算 Owner Earnings。")
	}
	w("")

	// ---------- 4. 主估值 ----------
	w("## 四、主估值（Buffettology 未来收益率反推）")
	w("")
	w("| 参数 | 数值 | 出处/口径 |")
	w("|---|---|---|")
	w("| 当前 EPS（摊薄） | %.2f | %s |", in.V.EPS0, provenance.Ref(in.V.EPS0Ref))
	w("| 可持续增长率 g | %.2f%% | ROE 中位数 %.2f%% × 留存率 %.0f%%，封顶 %.0f%% |", in.V.GrowthRate*100, in.V.ROEMedian*100, in.V.Retention*100, in.Cfg.GrowthCap*100)
	w("| PE_target | %.1f | %s |", in.V.PETarget, in.V.PERationale)
	w("| 持有期 | %d 年 | 配置 horizon_years |", in.Cfg.HorizonYears)
	w("| 十年后股价估计 | %.2f | EPS₀×(1+g)¹⁰×PE_target |", in.V.FuturePrice-in.V.DividendAccum)
	w("| 累计分红估计 | %.2f | 分红率按最近留存率反面、随 EPS 增长 |", in.V.DividendAccum)
	w("| 未来总回报对应价格 | **%.2f** | 上述两项之和 |", in.V.FuturePrice)
	w("")
	if in.V.HasPrice {
		w("**隐含年化收益率：%.2f%% → 分档：%s**（≥%.0f%% 买入参考；≥%.0f%% 观察持有；否则放弃）",
			in.V.ImpliedReturn*100, string(in.V.ReturnTier), in.Cfg.BuyReturn*100, in.Cfg.WatchReturn*100)
		w("")
		w("### 安全边际对照")
		w("")
		w("| 指标 | 数值 |")
		w("|---|---|")
		w("| 内在价值估计（按 %.0f%% 折现 %d 年） | %.2f |", in.Cfg.BuyReturn*100, in.Cfg.HorizonYears, in.V.IntrinsicValue)
		w("| 现价 / 内在价值 | %.2f |", in.V.MOSPriceRatio)
		w("| 安全边际分档 | **%s**（≤%.2f 深度买入区；≤%.2f 买入区；否则不买） |", string(in.V.MOSTier), in.Cfg.DeepBuyDiscount, in.Cfg.BuyDiscount)
		w("")
	} else {
		w("缺少现价，无法计算隐含年化与安全边际。")
		w("")
	}

	// ---------- 5. 股权债券对照 ----------
	w("## 五、股权债券对照（E/P vs 10Y 国债）")
	w("")
	if in.V.HasPrice {
		w("| 指标 | 数值 |")
		w("|---|---|")
		w("| 盈利收益率 E/P | %.2f%% |", in.V.EarningsYield*100)
		w("| 10Y 国债收益率锚（%s 市场） | %.2f%% |", fin.Market, in.V.TreasuryYield*100)
		w("| 利差 | %.2fpp |", in.V.SpreadPP)
		if in.V.SpreadWarning {
			w("")
			w("⚠️ 利差 %.2fpp < %.2fpp：相对无风险利率缺乏补偿，警惕估值过高。", in.V.SpreadPP, in.Cfg.EquityBondSpreadMinPP)
		}
	} else {
		w("缺少现价，无法计算。")
	}
	w("")

	// ---------- 6. Graham ----------
	w("## 六、辅助锚：Graham Number")
	w("")
	if in.V.GrahamOK {
		w("Graham Number = √(%.1f × EPS %.2f × BVPS) = **%.2f %s**（EPS 出处 %s，BVPS 由股东权益 %s 与股本≈净利润/EPS 推算）",
			in.Cfg.GrahamCoefficient, in.V.EPS0, in.V.GrahamNumber, fin.Currency,
			provenance.LatestRef(fin, model.KeyEPS), provenance.LatestRef(fin, model.KeyEquity))
		if in.V.HasPrice {
			if fin.Price.Value <= in.V.GrahamNumber {
				w("现价（%.2f）低于 Graham Number，处于格雷厄姆口径的低估区。", fin.Price.Value)
			} else {
				w("现价（%.2f）高于 Graham Number，超出格雷厄姆口径的防御型上限。", fin.Price.Value)
			}
		}
	} else {
		w("股东权益或净利润数据不足，无法计算。")
	}
	w("")

	// ---------- 7. 数据出处附录 ----------
	w("## 附录：数据序列出处一览")
	w("")
	w("| 序列 | 覆盖范围与出处 |")
	w("|---|---|")
	seqNames := []struct{ key, label string }{
		{model.KeyRevenue, "营业收入"},
		{model.KeyGrossProfit, "毛利"},
		{model.KeyNetIncome, "归母净利润"},
		{model.KeyEquity, "股东权益"},
		{model.KeyOCF, "经营现金流"},
		{model.KeyCapex, "资本开支"},
		{model.KeyDA, "折旧摊销"},
		{model.KeyLTDebt, "长期债务"},
		{model.KeyCash, "现金"},
		{model.KeyEPS, "摊薄 EPS"},
		{model.KeyDividends, "分红"},
		{model.KeyWorkingCap, "营运资本"},
	}
	for _, s := range seqNames {
		w("| %s | %s |", s.label, provenance.SeriesCoverage(fin, s.key))
	}
	w("")
	w("---")
	w("")
	w("> **免责声明**：本报告由开源工具全自动生成，所有数字均来自公开财务披露与行情数据并标注出处，仅供学习研究，不构成投资建议。数据可能存在口径调整、披露缺漏或抓取错误，请以原始财报为准。")
	return b.String()
}

func yearsOr(ys []int, empty string) string {
	if len(ys) == 0 {
		return empty
	}
	parts := make([]string, len(ys))
	for i, y := range ys {
		parts[i] = fmt.Sprint(y)
	}
	return strings.Join(parts, "、")
}

// yi 把金额格式化为"亿"单位，增强可读性。
func yi(v float64, currency string) string {
	return fmt.Sprintf("%.2f亿%s", v/1e8, currency)
}
