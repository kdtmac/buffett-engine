// Package config 加载估值规则阈值。引擎只解析 JSON（零外部依赖），
// config/default.yaml 是同内容的人类可读版本。
package config

import (
	"encoding/json"
	"fmt"
	"os"
	"strings"
)

type Config struct {
	YearsTarget   int `json:"years_target"`
	YearsMin      int `json:"years_min"`
	MaxLossYears  int `json:"max_loss_years"`
	MaxDeclineYrs int `json:"max_decline_years"`

	ROEThreshold           float64 `json:"roe_threshold"`
	ROICThreshold          float64 `json:"roic_threshold"`
	GrossMarginSpreadMaxPP float64 `json:"gross_margin_spread_max_pp"`

	DebtToIncomeMax  float64 `json:"debt_to_income_max"`
	NetDebtEBITDAMax float64 `json:"net_debt_ebitda_max"`

	GrowthCap   float64 `json:"growth_cap"`
	GrowthFloor float64 `json:"growth_floor"`

	PECap                    float64 `json:"pe_cap"`
	OEImpliedPERequiredYield float64 `json:"oe_implied_pe_required_yield"`
	BuyReturn                float64 `json:"buy_return"`
	WatchReturn              float64 `json:"watch_return"`

	DeepBuyDiscount float64 `json:"deep_buy_discount"`
	BuyDiscount     float64 `json:"buy_discount"`

	EquityBondSpreadMinPP float64 `json:"equity_bond_spread_min_pp"`

	TreasuryYieldUS float64 `json:"treasury_yield_us"`
	TreasuryYieldCN float64 `json:"treasury_yield_cn"`
	TreasuryYieldHK float64 `json:"treasury_yield_hk"`

	GrahamCoefficient float64 `json:"graham_coefficient"`
	OELookbackYears   int     `json:"oe_lookback_years"`
	HorizonYears      int     `json:"horizon_years"`
	DeltaWCDefault    float64 `json:"delta_wc_default"`
}

func Default() Config {
	return Config{
		YearsTarget: 10, YearsMin: 7, MaxLossYears: 0, MaxDeclineYrs: 1,
		ROEThreshold: 0.15, ROICThreshold: 0.15, GrossMarginSpreadMaxPP: 10,
		DebtToIncomeMax: 4.0, NetDebtEBITDAMax: 2.5,
		GrowthCap: 0.15, GrowthFloor: 0.0,
		PECap: 25, OEImpliedPERequiredYield: 0.15,
		BuyReturn: 0.15, WatchReturn: 0.12,
		DeepBuyDiscount: 0.65, BuyDiscount: 0.85,
		EquityBondSpreadMinPP: 2.0,
		TreasuryYieldUS:       0.030, TreasuryYieldCN: 0.018, TreasuryYieldHK: 0.018,
		GrahamCoefficient: 22.5, OELookbackYears: 5, HorizonYears: 10,
		DeltaWCDefault: 0,
	}
}

func Load(path string) (Config, error) {
	cfg := Default()
	if path == "" {
		return cfg, nil
	}
	raw, err := os.ReadFile(path)
	if err != nil {
		return cfg, fmt.Errorf("读取配置失败: %w", err)
	}
	if err := json.Unmarshal(raw, &cfg); err != nil {
		return cfg, fmt.Errorf("解析配置失败（引擎只接受 JSON；YAML 仅供阅读）: %w", err)
	}
	return cfg, nil
}

// TreasuryYield 返回该市场对应的 10Y 国债收益率锚：
// 美股用美债，A股/港股用中债；环境变量 BUFFETT_TREASURY_{US,CN,HK} 可覆盖。
func (c Config) TreasuryYield(market string) float64 {
	m := strings.ToUpper(market)
	if v := os.Getenv("BUFFETT_TREASURY_" + m); v != "" {
		var y float64
		if _, err := fmt.Sscanf(v, "%g", &y); err == nil && y > 0 {
			return y
		}
	}
	switch m {
	case "US":
		return c.TreasuryYieldUS
	case "CN":
		return c.TreasuryYieldCN
	case "HK":
		return c.TreasuryYieldHK
	default:
		return c.TreasuryYieldUS
	}
}
