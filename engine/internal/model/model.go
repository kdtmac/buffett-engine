// Package model 定义与 Python 数据层约定一致的 CanonicalFinancials 结构，
// 以及年度序列查询助手。
package model

import (
	"encoding/json"
	"fmt"
	"os"
	"sort"
)

// 年度序列的标准 key，与 datasource/src/buffett_datasource/schema.py 保持一致。
const (
	KeyRevenue     = "revenue"
	KeyGrossProfit = "gross_profit"
	KeyNetIncome   = "net_income"
	KeyEquity      = "shareholders_equity"
	KeyOCF         = "operating_cash_flow"
	KeyCapex       = "capex"
	KeyDA          = "depreciation_amortization"
	KeyLTDebt      = "long_term_debt"
	KeyCash        = "cash"
	KeyEPS         = "eps_diluted"
	KeyDividends   = "dividends"
	KeyWorkingCap  = "working_capital"
)

type Provenance struct {
	Source       string `json:"source"`
	Tag          string `json:"tag"`
	FiscalPeriod string `json:"fiscal_period"`
}

type DataPoint struct {
	Year       int        `json:"year"`
	Value      float64    `json:"value"`
	Provenance Provenance `json:"provenance"`
}

type Price struct {
	Value    float64 `json:"value"`
	Currency string  `json:"currency"`
	Source   string  `json:"source"`
	AsOf     string  `json:"as_of"`
}

type CanonicalFinancials struct {
	SchemaVersion string                 `json:"schema_version"`
	Ticker        string                 `json:"ticker"`
	Market        string                 `json:"market"`
	CompanyName   string                 `json:"company_name"`
	Currency      string                 `json:"currency"`
	FetchedAt     string                 `json:"fetched_at"`
	Price         *Price                 `json:"price"`
	Series        map[string][]DataPoint `json:"series"`
}

func Load(path string) (*CanonicalFinancials, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, fmt.Errorf("读取缓存文件失败: %w", err)
	}
	var f CanonicalFinancials
	if err := json.Unmarshal(raw, &f); err != nil {
		return nil, fmt.Errorf("解析 JSON 失败（文件应为数据层产出的 CanonicalFinancials）: %w", err)
	}
	if f.Series == nil {
		f.Series = map[string][]DataPoint{}
	}
	return &f, nil
}

// Sorted 返回按年份升序的年度序列。
func (f *CanonicalFinancials) Sorted(key string) []DataPoint {
	pts := append([]DataPoint(nil), f.Series[key]...)
	sort.Slice(pts, func(i, j int) bool { return pts[i].Year < pts[j].Year })
	return pts
}

// Latest 返回序列中最新年份的数据点。
func (f *CanonicalFinancials) Latest(key string) (DataPoint, bool) {
	pts := f.Sorted(key)
	if len(pts) == 0 {
		return DataPoint{}, false
	}
	return pts[len(pts)-1], true
}

// Window 返回最近 n 年的年度序列（不足则全部返回）。
func (f *CanonicalFinancials) Window(key string, n int) []DataPoint {
	pts := f.Sorted(key)
	if len(pts) > n {
		pts = pts[len(pts)-n:]
	}
	return pts
}

// ValueAt 返回指定年份的值。
func (f *CanonicalFinancials) ValueAt(key string, year int) (float64, bool) {
	for _, p := range f.Sorted(key) {
		if p.Year == year {
			return p.Value, true
		}
	}
	return 0, false
}

// AlignedYears 返回两个序列都有值的共同年份（升序）。
func (f *CanonicalFinancials) AlignedYears(a, b string) []int {
	by := map[int]int{}
	ya := map[int]bool{}
	yb := map[int]bool{}
	for _, p := range f.Sorted(a) {
		ya[p.Year] = true
		by[p.Year]++
	}
	for _, p := range f.Sorted(b) {
		yb[p.Year] = true
	}
	var years []int
	for y := range ya {
		if yb[y] {
			years = append(years, y)
		}
	}
	sort.Ints(years)
	return years
}

func Mean(xs []float64) float64 {
	if len(xs) == 0 {
		return 0
	}
	s := 0.0
	for _, x := range xs {
		s += x
	}
	return s / float64(len(xs))
}

func Median(xs []float64) float64 {
	if len(xs) == 0 {
		return 0
	}
	ys := append([]float64(nil), xs...)
	sort.Float64s(ys)
	n := len(ys)
	if n%2 == 1 {
		return ys[n/2]
	}
	return (ys[n/2-1] + ys[n/2]) / 2
}

func Clamp(x, lo, hi float64) float64 {
	if x < lo {
		return lo
	}
	if x > hi {
		return hi
	}
	return x
}
