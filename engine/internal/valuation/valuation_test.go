package valuation

import (
	"testing"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

func prov() model.Provenance {
	return model.Provenance{Source: "TEST", Tag: "test:X", FiscalPeriod: "FY"}
}

// 构造：ROE 恒 25%、不分红 → g=min(25%×100%, 15%)=15%；EPS0=1。
func finWith(price float64) *model.CanonicalFinancials {
	fin := &model.CanonicalFinancials{
		Ticker: "T", Market: "US",
		Price:  &model.Price{Value: price, Currency: "USD", Source: "TEST", AsOf: "2026-01-01"},
		Series: map[string][]model.DataPoint{},
	}
	put := func(key string, year int, v float64) {
		fin.Series[key] = append(fin.Series[key], model.DataPoint{Year: year, Value: v, Provenance: prov()})
	}
	for i := 0; i < 10; i++ {
		y := 2016 + i
		ni := 100.0 * pow(1.15, float64(i))
		put(model.KeyNetIncome, y, ni)
		put(model.KeyEquity, y, ni/0.25)
	}
	put(model.KeyEPS, 2025, 1.0)
	return fin
}

func pow(b, e float64) float64 {
	r := 1.0
	for ; e > 0; e-- {
		r *= b
	}
	return r
}

func roeValues(fin *model.CanonicalFinancials) []model.DataPoint {
	var out []model.DataPoint
	for _, y := range fin.AlignedYears(model.KeyNetIncome, model.KeyEquity) {
		ni, _ := fin.ValueAt(model.KeyNetIncome, y)
		eq, _ := fin.ValueAt(model.KeyEquity, y)
		out = append(out, model.DataPoint{Year: y, Value: ni / eq})
	}
	return out
}

func TestValuationBuyTierWhenCheap(t *testing.T) {
	cfg := config.Default()
	fin := finWith(5.0) // 未来价 ≈ 1×1.15^10×6.67 ≈ 27.0 → 年化 (27/5)^0.1-1 ≈ 18.4%
	r := Evaluate(fin, cfg, roeValues(fin))
	if !r.HasPrice {
		t.Fatal("应有现价")
	}
	if r.GrowthRate != cfg.GrowthCap {
		t.Fatalf("g 应封顶 15%%, got %.4f", r.GrowthRate)
	}
	if r.ReturnTier != TierBuy {
		t.Fatalf("年化 %.2f%% 应落入买入参考区间, got %s", r.ImpliedReturn*100, r.ReturnTier)
	}
	if r.MOSTier != TierDeepBuy && r.MOSTier != TierBuyZone {
		t.Fatalf("现价 5 / IV %.2f 应在买入区, got %s", r.IntrinsicValue, r.MOSTier)
	}
}

func TestValuationPassTierWhenExpensive(t *testing.T) {
	cfg := config.Default()
	fin := finWith(100.0) // 未来价 ≈27 → 年化 ≈ (0.27)^0.1-1 < 0
	r := Evaluate(fin, cfg, roeValues(fin))
	if r.ReturnTier != TierPass {
		t.Fatalf("贵价应放弃, got %s (年化 %.2f%%)", r.ReturnTier, r.ImpliedReturn*100)
	}
	if r.MOSTier != TierNoBuy {
		t.Fatalf("MOS 应为不买, got %s", r.MOSTier)
	}
	if !r.SpreadWarning {
		t.Fatal("E/P=1% vs 国债3%，利差 -2pp 应告警")
	}
}

func TestValuationNoPrice(t *testing.T) {
	cfg := config.Default()
	fin := finWith(0)
	fin.Price = nil
	r := Evaluate(fin, cfg, roeValues(fin))
	if r.HasPrice || r.ReturnTier != TierUnknown || r.MOSTier != TierUnknown {
		t.Fatalf("无价时应全部 Unknown, got %+v", r)
	}
}

func TestGrahamNumber(t *testing.T) {
	cfg := config.Default()
	fin := finWith(10)
	r := Evaluate(fin, cfg, roeValues(fin))
	// EPS=1, NI=100×1.15^9, equity=NI/0.25 → shares=NI, BVPS=4, GN=sqrt(22.5×1×4)=√90≈9.49
	if !r.GrahamOK {
		t.Fatal("Graham Number 应可用")
	}
	if r.GrahamNumber < 9.4 || r.GrahamNumber > 9.6 {
		t.Fatalf("Graham Number = %.2f, want ≈9.49", r.GrahamNumber)
	}
}
