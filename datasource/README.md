# buffett-engine 数据层（datasource）

负责把多市场的财务与行情数据标准化成统一的 CanonicalFinancials JSON，
写入 `data/cache/{market}/{ticker}.json`，供 Go 估值引擎离线消费。

## 安装

```bash
cd datasource
pip install -e .
```

> 在中国大陆网络环境下，akshare / baostock / SEC EDGAR 均可直连。
> 国际数据源（yfinance 等）**未采用**：大陆被封且财报历史太短。

## 用法

```bash
# 在仓库根目录或 datasource/ 下运行均可（缓存自动落到仓库根 data/cache/）
python -m buffett_datasource.cli fetch --ticker AAPL   --market US
python -m buffett_datasource.cli fetch --ticker 600519 --market CN
python -m buffett_datasource.cli fetch --ticker 00700  --market HK
python -m buffett_datasource.cli show  --ticker AAPL   --market US
```

也可使用安装后生成的 `buffett-fetch` 命令（参数相同）。

## 适配器说明

| 模块 | 市场 | 数据源 | 说明 |
|---|---|---|---|
| `edgar.py` | US | SEC EDGAR companyfacts XBRL | 免费无 key，≤10 req/s 自带限流；User-Agent 声明身份；同一概念多 us-gaap 标签并存时取"最长连续年度序列"；只保留 10-K / FY 年度点 |
| `china.py` | CN | akshare 东方财富按报告期三表 + baostock 行情 | 免费无 key；东财接口每个报告期至多重试 3 次，失败会给出明确原因 |
| `hk.py` | HK | akshare 东方财富港股财报 + 港股日线 | 港股半年报口径常见，序列可能稀疏，估值引擎按可容忍下限处理 |
| `store.py` | - | 本地磁盘 | 缓存根目录规则：`BUFFETT_CACHE_DIR` 环境变量 > 向上找含 datasource/+engine/ 的仓库根 > cwd |
| `treasury.py` | - | 配置 | 10Y 国债收益率锚：US=3.0%、CN/HK=1.8%，可用环境变量 `BUFFETT_TREASURY_{US,CN,HK}` 覆盖 |

## schema

`schema.py` 中的 `CanonicalFinancials` 是 Python 与 Go 之间的唯一契约：
公司基本信息 + 各年度序列（净利润/股东权益/毛利/收入/OCF/Capex/折旧摊销/
长期债务/现金/EPS/分红/营运资本），**每个数据点都带
provenance（source / tag / fiscal_period）**。
