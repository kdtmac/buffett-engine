"""buffett-engine 数据层 CLI。

用法（在仓库根目录或 datasource/ 下均可，缓存自动落到仓库根的 data/cache/）：
  python -m buffett_datasource.cli fetch --ticker AAPL   --market US
  python -m buffett_datasource.cli fetch --ticker 600519 --market CN
  python -m buffett_datasource.cli show  --ticker AAPL   --market US
"""

from __future__ import annotations

import typer

from . import china, edgar, hk, store
from .schema import SERIES_KEYS, CanonicalFinancials
from .treasury import treasury_yield

app = typer.Typer(help="buffett-engine 数据层：拉取并缓存标准化财务 JSON", add_completion=False)

FETCHERS = {"US": edgar.fetch, "CN": china.fetch, "HK": hk.fetch}


def _print_summary(fin: CanonicalFinancials, path_note: str = "") -> None:
    typer.echo(f"== {fin.company_name or fin.ticker} ({fin.market}:{fin.ticker}) ==")
    typer.echo(f"币种: {fin.currency}  抓取时间: {fin.fetched_at}")
    typer.echo(f"10Y 国债收益率锚({fin.market}): {treasury_yield(fin.market):.2%}")
    if fin.price:
        typer.echo(
            f"现价: {fin.price.value} {fin.price.currency} "
            f"(来源 {fin.price.source}, {fin.price.as_of})"
        )
    else:
        typer.echo("现价: 未取得（估值将跳过含现价的指标）")
    for key in SERIES_KEYS:
        pts = fin.series.get(key, [])
        if not pts:
            typer.echo(f"  {key:<26} -- 缺失")
            continue
        years = [p.year for p in sorted(pts, key=lambda p: p.year)]
        last = sorted(pts, key=lambda p: p.year)[-1]
        typer.echo(
            f"  {key:<26} {years[0]}~{years[-1]} 共{len(pts)}年  "
            f"最新={last.value:,.2f}  ({last.provenance.tag}@{last.provenance.fiscal_period})"
        )
    if path_note:
        typer.echo(path_note)


@app.command()
def fetch(
    ticker: str = typer.Option(..., help="股票代码，如 AAPL / 600519 / 00700"),
    market: str = typer.Option(..., help="US / CN / HK"),
) -> None:
    """从数据源拉取并写入 data/cache/{market}/{ticker}.json。"""
    market = market.upper()
    if market not in FETCHERS:
        raise typer.BadParameter(f"market 仅支持 {list(FETCHERS)}")
    try:
        fin = FETCHERS[market](ticker)
    except Exception as e:
        typer.secho(f"抓取失败: {e}", fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    path = store.save(fin)
    _print_summary(fin, f"已写入缓存: {path}")


@app.command()
def show(
    ticker: str = typer.Option(...),
    market: str = typer.Option(...),
) -> None:
    """把本地缓存 JSON 的摘要重新打印出来。"""
    market = market.upper()
    try:
        fin: CanonicalFinancials = store.load(market, ticker)
    except FileNotFoundError as e:
        typer.secho(str(e), fg=typer.colors.RED, err=True)
        raise typer.Exit(code=2)
    _print_summary(fin, f"缓存文件: {store.cache_path(market, ticker)}")


if __name__ == "__main__":
    app()
