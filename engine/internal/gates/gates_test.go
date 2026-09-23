package gates

import (
	"math"
	"testing"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

func prov() model.Provenance {
	return model.Provenance{Source: "TEST", Tag: "test:NetIncome", FiscalPeriod: "FY"}
}

func mkFin(ni []float64, eps []float64, startYear int) *model.CanonicalFinancials {
	fin := &model.CanonicalFinancials{Ticker: "T", Market: "US", Series: map[string][]model.DataPoint{}}
	for i, v := range ni {
		fin.Series[model.KeyNetIncome] = append(fin.Series[model.KeyNetIncome],
			model.DataPoint{Year: startYear + i, Value: v, Provenance: prov()})
	}
	for i, v := range eps {
		fin.Series[model.KeyEPS] = append(fin.Series[model.KeyEPS],
			model.DataPoint{Year: startYear + i, Value: v, Provenance: prov()})
	}
	return fin
}

func TestGatePassTidyTenYears(t *testing.T) {
	ni := []float64{10, 11, 12, 13, 14, 15, 16, 17, 18, 19}
	eps := []float64{1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 1.7, 1.8, 2.0}
	r := Evaluate(mkFin(ni, eps, 2016), config.Default())
	if !r.Pass {
		t.Fatalf("应通过但被拒: %v", r.Reasons)
	}
	if len(r.LossYears) != 0 || len(r.DeclineYears) != 0 {
		t.Fatalf("不应有亏损/负增长年: %v %v", r.LossYears, r.DeclineYears)
	}
	// EPS CAGR = (2/1)^(1/9)-1 ≈ 8.01%
	want := math.Pow(2, 1.0/9) - 1
	if math.Abs(r.EPSCAGR-want) > 1e-9 {
		t.Fatalf("EPS CAGR = %v, want %v", r.EPSCAGR, want)
	}
}

func TestGateFailLossYear(t *testing.T) {
	ni := []float64{10, 11, 12, 13, -1, 15, 16, 17, 18, 19}
	eps := []float64{1, 1.1, 1.2, 1.3, -0.1, 1.5, 1.6, 1.7, 1.8, 1.9}
	r := Evaluate(mkFin(ni, eps, 2016), config.Default())
	if r.Pass {
		t.Fatal("含亏损年应淘汰")
	}
	if len(r.LossYears) != 1 || r.LossYears[0] != 2020 {
		t.Fatalf("亏损年识别错误: %v", r.LossYears)
	}
	// 亏损当年 + 次年恢复-if高于亏损年但低于前年，均算负增长
	if len(r.DeclineYears) < 1 {
		t.Fatalf("负增长年识别错误: %v", r.DeclineYears)
	}
}

func TestGateFailTooManyDeclines(t *testing.T) {
	ni := []float64{10, 11, 10.5, 13, 12.5, 15, 16, 17, 18, 19} // 2018、2020 两年负增长
	eps := []float64{1, 1.1, 1.05, 1.3, 1.25, 1.5, 1.6, 1.7, 1.8, 1.9}
	r := Evaluate(mkFin(ni, eps, 2016), config.Default())
	if r.Pass {
		t.Fatal("两年负增长应淘汰（上限 1 年）")
	}
	if len(r.DeclineYears) != 2 {
		t.Fatalf("DeclineYears = %v, want 2 年", r.DeclineYears)
	}
}

func TestGateFailTooShort(t *testing.T) {
	ni := []float64{10, 11, 12, 13, 14}
	r := Evaluate(mkFin(ni, nil, 2021), config.Default())
	if r.Pass {
		t.Fatal("仅 5 年数据应因不足 7 年下限被淘汰")
	}
}

func TestGateTolerateSevenYears(t *testing.T) {
	ni := []float64{10, 11, 12, 13, 14, 15, 16}
	eps := []float64{1, 1.1, 1.2, 1.3, 1.4, 1.5, 1.6}
	r := Evaluate(mkFin(ni, eps, 2019), config.Default())
	if !r.Pass {
		t.Fatalf("7 年干净数据应通过: %v", r.Reasons)
	}
}
