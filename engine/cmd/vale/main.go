// vale: buffett-engine 估值引擎 CLI。
//
//	vale value --input data/cache/us/aapl.json [--config config/default.json] [--report out.md]
package main

import (
	"flag"
	"fmt"
	"os"

	"github.com/kdtmac/buffett-engine/engine/internal/config"
	"github.com/kdtmac/buffett-engine/engine/internal/gates"
	"github.com/kdtmac/buffett-engine/engine/internal/model"
	"github.com/kdtmac/buffett-engine/engine/internal/ownerearnings"
	"github.com/kdtmac/buffett-engine/engine/internal/quality"
	"github.com/kdtmac/buffett-engine/engine/internal/report"
	"github.com/kdtmac/buffett-engine/engine/internal/valuation"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	switch os.Args[1] {
	case "value":
		cmdValue(os.Args[2:])
	case "-h", "--help", "help":
		usage()
	default:
		fmt.Fprintf(os.Stderr, "未知子命令 %q\n", os.Args[1])
		usage()
		os.Exit(2)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, `用法:
  vale value --input <缓存JSON> [--config <规则JSON>] [--report <报告路径>]

示例:
  vale value --input data/cache/us/aapl.json --config config/default.json --report examples/AAPL-report.md`)
}

func cmdValue(args []string) {
	fs := flag.NewFlagSet("value", flag.ExitOnError)
	input := fs.String("input", "", "数据层产出的 CanonicalFinancials JSON 缓存路径（必填）")
	cfgPath := fs.String("config", "", "规则配置 JSON；缺省使用内置默认值")
	reportPath := fs.String("report", "", "Markdown 报告输出路径；缺省打印到 stdout")
	_ = fs.Parse(args)
	if *input == "" {
		fmt.Fprintln(os.Stderr, "错误: 缺少 --input")
		fs.Usage()
		os.Exit(2)
	}

	fin, err := model.Load(*input)
	if err != nil {
		fmt.Fprintln(os.Stderr, "错误:", err)
		os.Exit(1)
	}
	cfg, err := config.Load(*cfgPath)
	if err != nil {
		fmt.Fprintln(os.Stderr, "错误:", err)
		os.Exit(1)
	}

	g := gates.Evaluate(fin, cfg)
	q := quality.Evaluate(fin, cfg)
	oe := ownerearnings.Evaluate(fin, cfg)
	v := valuation.Evaluate(fin, cfg, q.ROEValues)

	md := report.Generate(report.Input{Fin: fin, Cfg: cfg, G: g, Q: q, OE: oe, V: v})

	if *reportPath != "" {
		if err := os.WriteFile(*reportPath, []byte(md), 0o644); err != nil {
			fmt.Fprintln(os.Stderr, "错误: 写报告失败:", err)
			os.Exit(1)
		}
		fmt.Println("报告已写入:", *reportPath)
	} else {
		fmt.Print(md)
	}

	// 退出码: 0=通过门槛, 1=被淘汰（便于 CI/脚本区分）
	if !g.Pass {
		os.Exit(1)
	}
}
