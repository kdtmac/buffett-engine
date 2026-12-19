"""Reviewed mainland access paths. Pure presentation layer, no account or quote APIs."""
from dataclasses import dataclass

REVIEWED = "2026-12-19"
HK_LIST = "https://www.sse.com.cn/services/hkexsc/disclo/eligible/"
SSE = "https://www.sse.com.cn/assortment/fund/list/etfinfo/basic/index.shtml?FUNDID="
CROSS_BORDER = "核对溢价、汇率和停复牌，未核清暂缓"
HK_CHECK = "须开通权限且当日可买，否则无合适替代、境内新增 0%"


@dataclass(frozen=True)
class Route:
    grade: str
    product: str
    channel: str
    note: str
    url: str = ""

    @property
    def usable(self):
        # Only the original security and ETFs tracking the same index share a cap.
        return self.grade in ("同一证券", "高")

    def describe(self):
        if self.usable:
            return f"境内 · {self.product}｜{self.channel}｜匹配度 {self.grade}"
        if self.product:
            return f"境内 · 暂无合适替代｜仅供比较 {self.product}｜{self.channel}｜匹配度 {self.grade}"
        return "境内 · 暂无合适替代｜无对应购买渠道｜匹配度 无"


def unavailable(note):
    return Route("无", "", "", note)


def hk(stock):
    return Route("同一证券", stock, "券商 → 港股通", HK_CHECK, HK_LIST)


def tracker(product, index, url="", otc=""):
    note = f"同样跟踪{index}。{CROSS_BORDER}"
    if otc:
        note += f"。场外也可在支付宝 → 基金查 {otc}，限额以页面为准，二选一"
    return Route("高", product, "券商 → 场内 ETF", note,
                 url or SSE + product.split()[0])


def treasury(tenor):
    return Route("低", "003972 国富美元债一年持有期（人民币）", "支付宝 → 基金",
                 f"主动管理，未限定{tenor}美国国债，每笔至少持有一年。先查申购限制",
                 "https://www.ftsfund.com/qxjj/jjxq/003972")


ROUTES = {
    "000300.SS": Route("同一证券", "510300 华泰柏瑞沪深300ETF", "券商 → 沪市场内 ETF",
                      "原 ETF，留意折溢价", SSE + "510300"),
    "000510.SS": Route("同一证券", "159338 国泰中证A500ETF", "券商 → 深市场内 ETF",
                      "原 ETF，留意折溢价", "https://www.szse.cn/disclosure/notice/t20241010_609897.html"),
    "600519.SS": Route("同一证券", "600519 贵州茅台", "券商 → 沪市 A 股", "一手超出预算就跳过"),
    "000858.SZ": Route("同一证券", "000858 五粮液", "券商 → 深市 A 股", "一手超出预算就跳过"),
    "300750.SZ": Route("同一证券", "300750 宁德时代", "券商 → 创业板", "无创业板权限则无合适替代、境内新增 0%"),
    "0700.HK": hk("00700 腾讯控股"),
    "9988.HK": hk("09988 阿里巴巴"),
    "1810.HK": hk("01810 小米集团"),
    "9992.HK": hk("09992 泡泡玛特"),
    "^HSI": tracker("159920 华夏恒生ETF", "恒生指数",
                    "https://www.chinaamc.com/upload/resources/file/2026/05/29/6857ff7e1d1743be9f1f64009fe54711.pdf"),
    "HSTECH.HK": tracker("513180 华夏恒生科技ETF", "恒生科技指数", otc="013402 华夏恒生科技ETF联接A"),
    "^NDX": tracker("513870 富国纳斯达克100ETF", "纳斯达克100指数", otc="016452 南方纳斯达克100指数A"),
    "^GSPC": tracker("513500 博时标普500ETF", "标普500指数"),
    "^RUT": unavailable("未核实到跟踪罗素2000的境内产品，大盘指数无法替代美国小盘股"),
    "VT": unavailable("未核实到同时覆盖全球发达、新兴市场及大中小盘的同类宽基"),
    "EWJ": Route("中", "513800 南方顶峰TOPIX ETF", "券商 → 沪市场内 ETF",
                 "日本 TOPIX 与 MSCI 日本指数的成分和权重有别",
                 "https://www.sse.com.cn/disclosure/fund/announcement/c/new/2026-05-21/513800_20260521_UP2L.pdf"),
    "VGK": Route("低", "006282 摩根欧洲动力策略A", "摩根基金直销 → 场外基金",
                 "欧洲主动选股，无法复制欧洲全市值指数，申购以页面为准",
                 "https://www.cifm.com/fund/006282/announce/"),
    "INDA": Route("中", "164824 工银瑞信印度市场LOF", "券商 → 深市场内 LOF",
                  "印度基金组合，持仓与 MSCI 印度指数有别",
                  "https://disc.static.szse.cn/disc/disk03/finalpage/2026-10-27/2d2a5d34-5a8d-4529-92cb-c26fdf677197.PDF"),
    "EWZ": Route("中", "520870 易方达巴西ETF", "券商 → 沪市场内 ETF",
                 "巴西 IBOVESPA 与 MSCI 巴西 25/50 指数的选股和权重有别",
                 "https://etf.sse.com.cn/fundtrends/c/c_20251112_10798044.shtml"),
    "IEF": treasury("7–10年期"),
    "TLT": treasury("20年以上"),
    "GLD": Route("中", "518880 华安黄金ETF", "券商 → 沪市场内 ETF",
                 "国内黄金现货与国际金价有价差，黄金仅观察", SSE + "518880"),
    **{symbol: unavailable("境内行业或宽基基金分散持股，无法复制这只美股的单股风险")
       for symbol in ("NVDA", "MSFT", "AAPL", "GOOGL", "AMZN", "META", "COST")},
}
UNKNOWN = unavailable("新增标的尚未核验境内渠道，保留资金")


def route(row):
    return ROUTES.get(row["symbol"], UNKNOWN)


def size(row, room, cfg):
    """Upper bound in percentage points. A zero private gap must never fall back to model size."""
    if row["status"] != "candidate" or not row["target"] or not route(row).usable:
        return 0
    return max(0, min(row["target"], cfg[row["kind"]][0], room.get(row["symbol"], row["target"])))


def guidance(row, room, cfg):
    amount = size(row, room, cfg)
    if not amount:
        return "境内建议 · 新增 0%"
    step = (f"最多补 {amount:g} 个百分点" if row["symbol"] in room else f"空仓首笔 ≤{amount:g}%")
    return f'境内建议 · 核实后{step}，与原标的合计 ≤{row["target"]:g}%'
