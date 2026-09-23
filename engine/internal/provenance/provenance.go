// Package provenance 把数据点的出处渲染成统一的中文标注格式。
package provenance

import (
	"fmt"

	"github.com/kdtmac/buffett-engine/engine/internal/model"
)

// Ref 形如: "〔SEC EDGAR · us-gaap:NetIncomeLoss · FY2025 10-K〕"
func Ref(p model.DataPoint) string {
	return fmt.Sprintf("〔%s · %s · %s〕", p.Provenance.Source, p.Provenance.Tag, p.Provenance.FiscalPeriod)
}

// Inline 简写: "(SEC EDGAR us-gaap:NetIncomeLoss, FY2025 10-K)"
func Inline(p model.DataPoint) string {
	return fmt.Sprintf("(%s %s, %s)", p.Provenance.Source, p.Provenance.Tag, p.Provenance.FiscalPeriod)
}

// LatestRef 取某序列最新数据点的出处。
func LatestRef(fin *model.CanonicalFinancials, key string) string {
	p, ok := fin.Latest(key)
	if !ok {
		return "(该序列缺失)"
	}
	return Ref(p)
}

// SeriesCoverage 形如 "2007~2025 共19年（SEC EDGAR · us-gaap:NetIncomeLoss）"。
func SeriesCoverage(fin *model.CanonicalFinancials, key string) string {
	pts := fin.Sorted(key)
	if len(pts) == 0 {
		return "缺失"
	}
	first, last := pts[0], pts[len(pts)-1]
	return fmt.Sprintf("%d~%d 共%d年（%s · %s）",
		first.Year, last.Year, len(pts), last.Provenance.Source, last.Provenance.Tag)
}
