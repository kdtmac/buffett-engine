// Package ownerearnings 计算巴菲特口径的 Owner Earnings 区间：
//
//	OE_low  = 净利润 + 折旧摊销 - 全额资本开支 - ΔWC        （保守口径）
//	OE_high = 净利润 + 折旧摊销 - min(折旧摊销, 资本开支) - ΔWC （维持性 Capex 以折旧近似，Greenwald 口径）
//
// 输出近 N 年均值的区间。ΔWC 如数据层未提供 working_capital 序列，
// 按配置的 delta_wc_default（默认 0）处理，并在结果中注明。
package ownerearnings

import (
	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

type YearDetail struct {
	Year    int
	NI      float64
	DA      float64
	Capex   float64
	DeltaWC float64
	OELow   float64
	OEHigh  float64
}

type Result struct {
	Available    bool
	Years        []YearDetail
	MeanLow      float64
	MeanHigh     float64
	WCAssumption string
	NIRef        model.DataPoint // 最新一年 NI 数据点（provenance 用）
}

func Evaluate(fin *model.CanonicalFinancials, cfg config.Config) Result {
	// 三个序列的共同年份
	years := intersect3(
		yearsOf(fin, model.KeyNetIncome),
		yearsOf(fin, model.KeyDA),
		yearsOf(fin, model.KeyCapex),
	)
	if len(years) > cfg.OELookbackYears {
		years = years[len(years)-cfg.OELookbackYears:]
	}
	var r Result
	if len(years) == 0 {
		return r
	}

	hasWC := len(fin.Series[model.KeyWorkingCap]) > 0
	if hasWC {
		r.WCAssumption = "ΔWC 取自数据层 working_capital 序列的年度变动"
	} else {
		r.WCAssumption = "数据层未提供营运资本序列，ΔWC 按 0 处理（偏乐观，请知悉）"
	}

	prevWC, prevOK := 0.0, false
	wcSet := map[int]float64{}
	for _, p := range fin.Sorted(model.KeyWorkingCap) {
		wcSet[p.Year] = p.Value
	}

	for _, y := range years {
		ni, _ := fin.ValueAt(model.KeyNetIncome, y)
		da, _ := fin.ValueAt(model.KeyDA, y)
		capex, _ := fin.ValueAt(model.KeyCapex, y)
		dwc := cfg.DeltaWCDefault
		if hasWC {
			if wc, ok := wcSet[y]; ok {
				if prevOK {
					dwc = wc - prevWC
				}
				prevWC, prevOK = wc, true
			}
		}
		stalwart := da
		if capex < da {
			stalwart = capex
		}
		d := YearDetail{
			Year: y, NI: ni, DA: da, Capex: capex, DeltaWC: dwc,
			OELow:  ni + da - capex - dwc,
			OEHigh: ni + da - stalwart - dwc,
		}
		r.Years = append(r.Years, d)
	}

	var lows, highs []float64
	for _, d := range r.Years {
		lows = append(lows, d.OELow)
		highs = append(highs, d.OEHigh)
	}
	r.MeanLow = model.Mean(lows)
	r.MeanHigh = model.Mean(highs)
	r.Available = true
	if p, ok := fin.Latest(model.KeyNetIncome); ok {
		r.NIRef = p
	}
	return r
}

func yearsOf(fin *model.CanonicalFinancials, key string) map[int]bool {
	m := map[int]bool{}
	for _, p := range fin.Sorted(key) {
		m[p.Year] = true
	}
	return m
}

func intersect3(a, b, c map[int]bool) []int {
	var out []int
	for y := range a {
		if b[y] && c[y] {
			out = append(out, y)
		}
	}
	for i := 1; i < len(out); i++ {
		for j := i; j > 0 && out[j-1] > out[j]; j-- {
			out[j-1], out[j] = out[j], out[j-1]
		}
	}
	return out
}
