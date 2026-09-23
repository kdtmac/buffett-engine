package quality

import (
	"math"
	"testing"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

func prov() model.Provenance {
	return model.Provenance{Source: "TEST", Tag: "test:X", FiscalPeriod: "FY"}
}

// 高质量的类茅台序列：ROE≈30%、ROIC 高、毛利率稳定、基本无杠杆。
func qualityFin() *model.CanonicalFinancials {
	fin := &model.CanonicalFinancials{Ticker: "GOOD", Market: "CN", Series: map[string][]model.DataPoint{}}
	put := func(key string, year int, v float64) {
		fin.Series[key] = append(fin.Series[key], model.DataPoint{Year: year, Value: v, Provenance: prov()})
	}
	for i := 0; i < 10; i++ {
		y := 2016 + i
		ni := 100 * math.Pow(1.15, float64(i))
		eq := ni / 0.30 // ROE=30%
		rev := ni / 0.45
		put(model.KeyNetIncome, y, ni)
		put(model.KeyEquity, y, eq)
		put(model.KeyRevenue, y, rev)
		put(model.KeyGrossProfit, y, rev*0.90) // 毛利率恒 90%
		put(model.KeyEPS, y, ni/1e9)
		put(model.KeyCash, y, 500)
		put(model.KeyDA, y, 10)
		put(model.KeyLTDebt, y, 0)
	}
	return fin
}

// 平庸序列：ROE≈6%、毛利率波动大、杠杆高。
func junkFin() *model.CanonicalFinancials {
	fin := &model.CanonicalFinancials{Ticker: "BAD", Market: "CN", Series: map[string][]model.DataPoint{}}
	put := func(key string, year int, v float64) {
		fin.Series[key] = append(fin.Series[key], model.DataPoint{Year: year, Value: v, Provenance: prov()})
	}
	for i := 0; i < 10; i++ {
		y := 2016 + i
		ni := 100.0
		eq := ni / 0.06 // ROE=6%
		rev := ni / 0.05
		gm := 0.20 + 0.02*float64(i) // 毛利率 20%~38%，波动 18pp
		put(model.KeyNetIncome, y, ni)
		put(model.KeyEquity, y, eq)
		put(model.KeyRevenue, y, rev)
		put(model.KeyGrossProfit, y, rev*gm)
		put(model.KeyEPS, y, ni/1e9)
		put(model.KeyCash, y, 10)
		put(model.KeyDA, y, 5)
		put(model.KeyLTDebt, y, 2000) // 20× 年均净利
	}
	return fin
}

func TestQualityHighForMoatyProfile(t *testing.T) {
	r := Evaluate(qualityFin(), config.Default())
	if r.Total < 90 {
		t.Fatalf("高质量画像得分应≥90, got %.1f (明细 %+v)", r.Total, r.Checks)
	}
	for _, c := range r.Checks {
		if !c.Pass {
			t.Fatalf("高质量画像检查项应全部达标: %s", c.Name)
		}
	}
}

func TestQualityLowForJunkProfile(t *testing.T) {
	r := Evaluate(junkFin(), config.Default())
	if r.Total >= 40 {
		t.Fatalf("平庸画像得分应<40, got %.1f", r.Total)
	}
	if r.SpreadPP <= 10 {
		t.Fatalf("毛利率波动应为 18pp, got %.1f", r.SpreadPP)
	}
	// 杠杆两项都不过应得 0 分
	for _, c := range r.Checks {
		if c.Name == "杠杆（两项都过）" && c.Score != 0 {
			t.Fatalf("高杠杆应得 0 分, got %.0f", c.Score)
		}
	}
}
