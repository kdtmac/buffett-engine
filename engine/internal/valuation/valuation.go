// Package valuation 实现主估值与辅助锚：
//   - 可持续增长率 g = ROE 中位数 × 留存率（分红超过净利润的年份按 0 留存），封顶/封底
//   - Buffettology 未来收益率反推：未来价 = EPS0×(1+g)^N×PE_target + 累计分红估计
//   - 隐含年化收益分档：≥buy=买入参考区间 / ≥watch=观察持有 / 否则放弃
//   - 安全边际：内在价值 = 未来价按 buy_return 折现回现价的可比口径
//   - Graham Number、股权债券（E/P vs 10Y 国债）对照
package valuation

import (
	"math"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

type Tier string

const (
	TierBuy     Tier = "买入参考区间"
	TierWatch   Tier = "观察持有"
	TierPass    Tier = "放弃"
	TierDeepBuy Tier = "深度买入区"
	TierBuyZone Tier = "买入区"
	TierNoBuy   Tier = "不买"
	TierUnknown Tier = "缺少现价，无法分档"
)

type Result struct {
	HasPrice bool
	Price    float64
	EPS0     float64
	EPS0Ref  model.DataPoint

	// 可持续增长率
	ROEMedian  float64
	Retention  float64
	GrowthRate float64

	// 目标 PE
	PETarget    float64
	PERationale string

	// 主估值
	FuturePrice    float64
	DividendAccum  float64
	ImpliedReturn  float64
	ReturnTier     Tier
	IntrinsicValue float64 // 按下限收益率折现
	MOSPriceRatio  float64 // 现价 / 内在价值
	MOSTier        Tier

	// 辅助
	GrahamNumber  float64
	GrahamOK      bool
	EarningsYield float64 // E/P
	TreasuryYield float64
	SpreadPP      float64
	SpreadWarning bool
}

func Evaluate(fin *model.CanonicalFinancials, cfg config.Config, roeValues []model.DataPoint) Result {
	var r Result
	if fin.Price != nil && fin.Price.Value > 0 {
		r.HasPrice = true
		r.Price = fin.Price.Value
	}
	r.TreasuryYield = cfg.TreasuryYield(fin.Market)

	eps, ok := fin.Latest(model.KeyEPS)
	if !ok || eps.Value <= 0 {
		return r
	}
	r.EPS0 = eps.Value
	r.EPS0Ref = eps

	// ---- 可持续增长率 ----
	var roes []float64
	for _, p := range roeValues {
		roes = append(roes, p.Value)
	}
	r.ROEMedian = model.Median(roes)

	// 留存率 = 1 - 分红/净利润，负分红（异常）当 0，分红>净利润当 0 留存
	var rets []float64
	for _, y := range intersect(yearsOf(fin, model.KeyDividends), yearsOf(fin, model.KeyNetIncome)) {
		div, _ := fin.ValueAt(model.KeyDividends, y)
		ni, _ := fin.ValueAt(model.KeyNetIncome, y)
		if ni <= 0 || div <= 0 {
			rets = append(rets, 1)
			continue
		}
		rets = append(rets, model.Clamp(1-div/ni, 0, 1))
	}
	r.Retention = model.Median(rets)
	if len(rets) == 0 {
		r.Retention = 1 // 无分红序列：按不分红处理
	}
	r.GrowthRate = model.Clamp(r.ROEMedian*r.Retention, cfg.GrowthFloor, cfg.GrowthCap)

	// ---- PE_target: 历史 PE 中位数缺失（本版未集成价格长序列），
	// 用 min(PE 天花板, OE 收益率隐含 PE) 兜底 ----
	impliedPE := math.Inf(1)
	if cfg.OEImpliedPERequiredYield > 0 {
		impliedPE = 1 / cfg.OEImpliedPERequiredYield
	}
	r.PETarget = math.Min(cfg.PECap, impliedPE)
	r.PERationale = "本版本未集成历史行情 PE 序列，采用兜底口径: min(PE 天花板, 1÷要求 OE 收益率)"

	// ---- 未来价 & 隐含年化 ----
	n := float64(cfg.HorizonYears)
	g := r.GrowthRate
	epsN := r.EPS0 * math.Pow(1+g, n)

	// 累计分红估计：分红率固定为最近留存率口径的反面，EPS 按 g 增长
	payout := 1 - r.Retention
	if payout > 0 {
		if g > 0 {
			r.DividendAccum = r.EPS0 * payout * (math.Pow(1+g, n) - 1) / g
		} else {
			r.DividendAccum = r.EPS0 * payout * n
		}
	}
	r.FuturePrice = epsN*r.PETarget + r.DividendAccum

	if r.HasPrice {
		r.ImpliedReturn = math.Pow(r.FuturePrice/r.Price, 1/n) - 1
		switch {
		case r.ImpliedReturn >= cfg.BuyReturn:
			r.ReturnTier = TierBuy
		case r.ImpliedReturn >= cfg.WatchReturn:
			r.ReturnTier = TierWatch
		default:
			r.ReturnTier = TierPass
		}
		// 内在价值 = 使隐含年化恰为买入下限的现价
		r.IntrinsicValue = r.FuturePrice / math.Pow(1+cfg.BuyReturn, n)
		if r.IntrinsicValue > 0 {
			r.MOSPriceRatio = r.Price / r.IntrinsicValue
			switch {
			case r.MOSPriceRatio <= cfg.DeepBuyDiscount:
				r.MOSTier = TierDeepBuy
			case r.MOSPriceRatio <= cfg.BuyDiscount:
				r.MOSTier = TierBuyZone
			default:
				r.MOSTier = TierNoBuy
			}
		}

		// ---- 股权债券对照 ----
		r.EarningsYield = r.EPS0 / r.Price
		r.SpreadPP = (r.EarningsYield - r.TreasuryYield) * 100
		r.SpreadWarning = r.SpreadPP < cfg.EquityBondSpreadMinPP
	} else {
		r.ReturnTier = TierUnknown
		r.MOSTier = TierUnknown
	}

	// ---- Graham Number = sqrt(22.5 × EPS × BVPS) ----
	// BVPS 用 权益 × EPS / NI 近似（股本 = NI/EPS）
	if ni, ok := fin.Latest(model.KeyNetIncome); ok && ni.Value > 0 {
		if eq, ok := fin.Latest(model.KeyEquity); ok && eq.Value > 0 {
			shares := ni.Value / r.EPS0
			bvps := eq.Value / shares
			gn := math.Sqrt(cfg.GrahamCoefficient * r.EPS0 * bvps)
			r.GrahamNumber = gn
			r.GrahamOK = !math.IsNaN(gn) && gn > 0
		}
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

func intersect(a, b map[int]bool) []int {
	var out []int
	for y := range a {
		if b[y] {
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
