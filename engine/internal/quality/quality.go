// Package quality 计算护城河质量分（满分 100）：
//   - ROE 达标年数占比（净利润 / 期末股东权益，简化口径）          0~40
//   - ROIC 均值（NOPAT≈净利润 / (长期债务+权益-现金)）           0~30
//   - 毛利率 10 年波动（最大-最小，pp）                          0~15
//   - 杠杆（长期债务 ≤ N×年均净利润 或 NetDebt/EBITDA ≤ 阈值）  0~15
package quality

import (
	"fmt"
	"math"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

type Check struct {
	Name   string
	Value  string
	Pass   bool
	Score  float64
	Max    float64
	Detail string
}

type Result struct {
	Checks    []Check
	Total     float64
	ROEValues []model.DataPoint
	ROICMean  float64
	SpreadPP  float64
}

func Evaluate(fin *model.CanonicalFinancials, cfg config.Config) Result {
	var r Result

	// --- ROE：达标年数占比 × 40 ---
	years := fin.AlignedYears(model.KeyNetIncome, model.KeyEquity)
	roeYears := years[len(years)-min(len(years), cfg.YearsTarget):]
	pass := 0
	for _, y := range roeYears {
		ni, _ := fin.ValueAt(model.KeyNetIncome, y)
		eq, _ := fin.ValueAt(model.KeyEquity, y)
		if eq <= 0 {
			continue
		}
		roe := ni / eq
		r.ROEValues = append(r.ROEValues, model.DataPoint{Year: y, Value: roe})
		if roe >= cfg.ROEThreshold {
			pass++
		}
	}
	roeScore := 0.0
	if len(r.ROEValues) > 0 {
		roeScore = 40 * float64(pass) / float64(len(r.ROEValues))
	}
	r.Checks = append(r.Checks, Check{
		Name:  "ROE≥15% 年数占比",
		Value: pctOrDash(len(r.ROEValues), pass),
		Pass:  len(r.ROEValues) > 0 && float64(pass)/float64(len(r.ROEValues)) >= 0.8,
		Score: roeScore, Max: 40,
		Detail: "口径: 归母净利润 ÷ 期末股东权益（简化，未用期初期末均值）",
	})

	// --- ROIC 均值 × 30（NI / (LTD + equity - cash)）---
	var roicVals []float64
	for _, y := range roeYears {
		ni, _ := fin.ValueAt(model.KeyNetIncome, y)
		eq, ok := fin.ValueAt(model.KeyEquity, y)
		if !ok {
			continue
		}
		ltd, _ := fin.ValueAt(model.KeyLTDebt, y)
		cash, _ := fin.ValueAt(model.KeyCash, y)
		ic := eq + ltd - cash
		if ic <= 0 {
			continue
		}
		roicVals = append(roicVals, ni/ic)
	}
	r.ROICMean = model.Mean(roicVals)
	roicScore := 0.0
	if len(roicVals) > 0 {
		roicScore = 30 * math.Min(r.ROICMean/cfg.ROICThreshold, 1.0)
	}
	r.Checks = append(r.Checks, Check{
		Name:  "ROIC 均值≥15%",
		Value: formatPct(r.ROICMean, len(roicVals) > 0),
		Pass:  r.ROICMean >= cfg.ROICThreshold,
		Score: roicScore, Max: 30,
		Detail: "口径: NOPAT≈归母净利润 ÷ (长期债务+股东权益-现金)",
	})

	// --- 毛利率波动 0~15 ---
	gmy := fin.AlignedYears(model.KeyGrossProfit, model.KeyRevenue)
	gmy = gmy[len(gmy)-min(len(gmy), cfg.YearsTarget):]
	var margins []float64
	for _, y := range gmy {
		gp, _ := fin.ValueAt(model.KeyGrossProfit, y)
		rev, _ := fin.ValueAt(model.KeyRevenue, y)
		if rev > 0 {
			margins = append(margins, gp/rev)
		}
	}
	r.SpreadPP = math.NaN()
	marginScore := 0.0
	marginPass := false
	if len(margins) >= 2 {
		lo, hi := margins[0], margins[0]
		for _, m := range margins[1:] {
			lo = math.Min(lo, m)
			hi = math.Max(hi, m)
		}
		r.SpreadPP = (hi - lo) * 100
		marginPass = r.SpreadPP < cfg.GrossMarginSpreadMaxPP
		if marginPass {
			marginScore = 15
		} else {
			// 超出阈值线性递减，20pp 及以上为 0
			marginScore = 15 * model.Clamp((2*cfg.GrossMarginSpreadMaxPP-r.SpreadPP)/cfg.GrossMarginSpreadMaxPP, 0, 1)
		}
	}
	r.Checks = append(r.Checks, Check{
		Name:  "毛利率 10 年波动 <10pp",
		Value: formatPP(r.SpreadPP),
		Pass:  marginPass,
		Score: marginScore, Max: 15,
		Detail: "口径: 每年 毛利÷收入 的 (最大值-最小值)",
	})

	// --- 杠杆 0~15：两项都过 15，过一项 8，都不过 0 ---
	ltdPts := fin.Window(model.KeyLTDebt, cfg.OELookbackYears)
	ltd := 0.0
	ltdNote := "长期债务序列缺失，按 0 处理"
	if len(ltdPts) > 0 {
		ltd = ltdPts[len(ltdPts)-1].Value
		ltdNote = "取最新年度长期债务"
	}
	niMean := 0.0
	if ni := fin.Window(model.KeyNetIncome, cfg.OELookbackYears); len(ni) > 0 {
		vals := make([]float64, len(ni))
		for i, p := range ni {
			vals[i] = p.Value
		}
		niMean = model.Mean(vals)
	}
	debtToNI := math.Inf(1)
	if niMean > 0 {
		debtToNI = ltd / niMean
	}
	check1 := debtToNI <= cfg.DebtToIncomeMax

	cash := 0.0
	if c, ok := fin.Latest(model.KeyCash); ok {
		cash = c.Value
	}
	daMean := 0.0
	if da := fin.Window(model.KeyDA, cfg.OELookbackYears); len(da) > 0 {
		vals := make([]float64, len(da))
		for i, p := range da {
			vals[i] = p.Value
		}
		daMean = model.Mean(vals)
	}
	ebitda := niMean + daMean
	netDebtEBITDA := math.Inf(1)
	if ebitda > 0 {
		netDebtEBITDA = (ltd - cash) / ebitda
	}
	check2 := netDebtEBITDA <= cfg.NetDebtEBITDAMax

	levScore := 0.0
	switch {
	case check1 && check2:
		levScore = 15
	case check1 || check2:
		levScore = 8
	}
	if ltd == 0 {
		check1, check2 = true, true
		levScore = 15
	}
	r.Checks = append(r.Checks, Check{
		Name:  "杠杆（两项都过）",
		Value: formatLeverage(debtToNI, netDebtEBITDA),
		Pass:  check1 && check2,
		Score: levScore, Max: 15,
		Detail: "口径: 长期债务≤" + f2(cfg.DebtToIncomeMax) + "×年均净利润，或 NetDebt/EBITDA≤" + f2(cfg.NetDebtEBITDAMax) + "；" + ltdNote,
	})

	r.Total = roeScore + roicScore + marginScore + levScore
	return r
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func pctOrDash(n, pass int) string {
	if n == 0 {
		return "数据缺失"
	}
	return formatPct(float64(pass)/float64(n), true)
}

func formatPct(v float64, ok bool) string {
	if !ok || math.IsNaN(v) {
		return "数据缺失"
	}
	return f2(v*100) + "%"
}

func formatPP(v float64) string {
	if math.IsNaN(v) {
		return "数据缺失"
	}
	return f2(v) + "pp"
}

func formatLeverage(a, b float64) string {
	sa := "∞"
	if !math.IsInf(a, 1) {
		sa = f2(a) + "×"
	}
	sb := "∞"
	if !math.IsInf(b, 1) {
		sb = f2(b)
	}
	return "债务/年均净利=" + sa + "，NetDebt/EBITDA=" + sb
}

func f2(v float64) string {
	return fmt.Sprintf("%.2f", v)
}
