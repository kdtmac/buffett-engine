"""Optional chart for BACKTEST.md. Requires matplotlib and a CJK font. Not used by the daily job."""
import csv
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
from matplotlib.dates import DateFormatter, MonthLocator

ROOT = Path(__file__).parent / "results"
with (ROOT / "daily.csv").open() as stream:
    rows = [r for r in csv.DictReader(stream) if r["years"] == "3"]
days = [date.fromisoformat(r["day"]) for r in rows]
plt.rcParams.update({"font.family":["Noto Sans CJK JP","DejaVu Sans"],"axes.unicode_minus":False})
fig, ax = plt.subplots(figsize=(11,5.7))
fig.subplots_adjust(left=.08,right=.84,top=.78,bottom=.19)
ink,grey="#172F42","#516978"
fig.text(.027,.90,"同一笔钱，按相同节奏买入，结果相差多少？",fontsize=21,weight="bold",color=ink)
fig.text(.03,.825,"三年累计收益   /   人民币计价，含未动用资金   /   "+str(days[0])+"  至  "+str(days[-1]),color=grey,fontsize=12)
ax.spines[:].set_visible(False)
ax.tick_params(axis="both",length=0,labelcolor=grey,labelsize=10,pad=8)
ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=0))
ax.grid(axis="y",color="#dce5ea",linewidth=.7)
ax.xaxis.set_major_locator(MonthLocator(bymonth=[1,7]))
ax.xaxis.set_major_formatter(DateFormatter("%Y.%m"))
ax.axhline(0,color="#7c939e",lw=1)
ax.set_xlim(days[0],days[-1])
for name,key,color in [("QQQ","matched_QQQ","#167263"),("全球 VT","matched_VT","#4761AE"),("原策略","original","#C5501D")]:
    returns = [float(r[key])-1 for r in rows]
    ax.plot(days,returns,color=color,lw=1.75 if key=="original" else 1.4)
    point = (days[-1],returns[-1])
    ax.plot(*point, "o",color=color,ms=4,clip_on=False)
    ax.annotate(f"{name}  {returns[-1]:+.2%}",point,xytext=(10,0),textcoords="offset points",color=color,fontsize=11,va="center",weight="bold")
fig.text(.03,.045,"每次按原策略的买入金额改买对应 ETF。遇休市顺延，单边费用 0.1%，闲置现金不计息。历史模拟不代表实际回报。",color=grey,fontsize=10)
fig.savefig(ROOT/"comparison.png",dpi=160,facecolor="white")
