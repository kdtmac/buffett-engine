// Package gates 实现"盈利可预测性"硬门槛：
// 近 N 年（目标 10 年，下限 7 年）归母净利润无亏损年，且负增长年数 ≤ 阈值。
// 不通过即淘汰并报告原因。同时计算 EPS 的多年 CAGR 供估值参考。
package gates

import (
	"fmt"
	"math"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

type Result struct {
	Pass         bool
	YearsUsed    int
	LossYears    []int
	DeclineYears []int
	EPSCAGR      float64 // 首尾 EPS 的 CAGR（无法计算时为 NaN）
	EPSYears     int
	Reasons      []string
}

func Evaluate(fin *model.CanonicalFinancials, cfg config.Config) Result {
	ni := fin.Window(model.KeyNetIncome, cfg.YearsTarget)
	r := Result{Pass: true, YearsUsed: len(ni), EPSCAGR: math.NaN()}

	if len(ni) < cfg.YearsMin {
		r.Pass = false
		r.Reasons = append(r.Reasons,
			fmt.Sprintf("归母净利润年度序列只有 %d 年（下限 %d 年），历史不足以判断盈利可预测性", len(ni), cfg.YearsMin))
	}

	for i, p := range ni {
		if p.Value < 0 {
			r.LossYears = append(r.LossYears, p.Year)
		}
		if i > 0 && ni[i-1].Value > 0 && p.Value < ni[i-1].Value {
			r.DeclineYears = append(r.DeclineYears, p.Year)
		}
	}
	if len(r.LossYears) > cfg.MaxLossYears {
		r.Pass = false
		r.Reasons = append(r.Reasons,
			fmt.Sprintf("近 %d 年中 %d 年归母净利润为负（%v），超过允许的 %d 年",
				len(ni), len(r.LossYears), r.LossYears, cfg.MaxLossYears))
	}
	if len(r.DeclineYears) > cfg.MaxDeclineYrs {
		r.Pass = false
		r.Reasons = append(r.Reasons,
			fmt.Sprintf("近 %d 年中 %d 年净利润负增长（%v），超过允许的 %d 年",
				len(ni), len(r.DeclineYears), r.DeclineYears, cfg.MaxDeclineYrs))
	}

	eps := fin.Sorted(model.KeyEPS)
	// EPS CAGR 用最长可用序列的首尾非负值
	if len(eps) >= 2 && eps[0].Value > 0 && eps[len(eps)-1].Value > 0 {
		n := eps[len(eps)-1].Year - eps[0].Year
		if n > 0 {
			r.EPSCAGR = math.Pow(eps[len(eps)-1].Value/eps[0].Value, 1.0/float64(n)) - 1
			r.EPSYears = n + 1
		}
	}
	return r
}
