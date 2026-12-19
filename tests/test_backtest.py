import json
import unittest
from datetime import date, timedelta

from valuewatch import backtest as bt, data, strategy, mail

CFG, ASSETS = data.settings()
DAYS = [(date(2026,1,1)+timedelta(days=i)).isoformat() for i in range(12)]


def signal(symbol="A"):
    return dict(symbol=symbol, stage=3, group="U", kind="stock", dd=40,
                target=0, status="eligible", reason="candidate", momentum=(-1.,-4.))


class Portfolio(unittest.TestCase):
    def test_next_session_and_no_chasing_signals(self):
        bars = {"A":{DAYS[0]:1., DAYS[2]:2., DAYS[3]:3.}, "B":{d:2. for d in DAYS}}
        st, curve, trades = bt.simulate(bars,{d:[signal()] for d in DAYS},CFG,DAYS[0],DAYS[-1])
        self.assertEqual([t["execution"] for t in trades],[DAYS[2]])
        self.assertEqual(curve[DAYS[1]],1.)
        self.assertAlmostEqual(st["ret"],.005*(.5-.001))
        self.assertEqual(curve[DAYS[-1]],curve[DAYS[3]])

    def test_no_lookahead_and_fee(self):
        bars = {"A":dict.fromkeys(DAYS,1.)}
        first = bt.simulate(bars,{DAYS[1]:[signal()]},CFG,DAYS[0],DAYS[-1])
        bars["A"][DAYS[2]] = 9.
        second = bt.simulate(bars,{DAYS[1]:[signal()]},CFG,DAYS[0],DAYS[-1])
        self.assertEqual(first[2],second[2])
        self.assertAlmostEqual(first[0]["ret"],-.005*bt.FEE)
        self.assertLess(second[0]["ret"],first[0]["ret"])

    def test_no_signal_means_cash(self):
        bars = {"A":dict.fromkeys(DAYS,1.)}
        st,_,orders = bt.simulate(bars,{},CFG,DAYS[0],DAYS[-1])
        self.assertEqual([st["ret"],st["drawdown"],orders],[0,0,[]])

    def test_multi_asset_cap_and_cooldown(self):
        bars = {s:dict.fromkeys(DAYS,1.) for s in "ABC"}
        plan = {day:[signal(s) for s in "ABC"] for day in DAYS}
        cfg = dict(CFG,group_cap=1.25,total_cap=1.5)
        initial = {DAYS[0]:[dict(signal(s),stage=1) for s in "ABC"]}
        _,_,orders = bt.simulate(bars,initial,cfg,DAYS[0],DAYS[-1])
        self.assertAlmostEqual(sum(x["outlay"] for x in orders),.0125)
        _,_,orders = bt.simulate(bars,plan,CFG,DAYS[0],DAYS[-1],cooldown=2)
        self.assertEqual([x["execution"] for x in orders if x["symbol"]=="A"],[DAYS[1],DAYS[4],DAYS[7]])
        _,_,orders = bt.simulate(bars,plan,CFG,DAYS[0],DAYS[-1],cooldown=2,guard=True)
        self.assertEqual(len(orders),3)

    def test_fixed_term_is_charged_both_sides(self):
        bars = {"A":dict.fromkeys(DAYS,1.)}
        st,_,log = bt.simulate(bars,{DAYS[0]:[signal()]},CFG,DAYS[0],DAYS[-1],holding=5)
        self.assertEqual(log[-1]["execution"],DAYS[6])
        self.assertAlmostEqual(st["ret"], -2*.005*bt.FEE)
        self.assertEqual(st["end_weight"],0.)

    def test_holiday_benchmark(self):
        prices={"A":{DAYS[1]:100,DAYS[2]:200}}
        st,_ = bt.benchmark(prices,"A",DAYS[0],DAYS[3])
        self.assertAlmostEqual(st["ret"],.25*(1-bt.FEE))
        m,_ = bt.benchmark(prices,"A",DAYS[0],DAYS[3],ledger=[dict(execution=DAYS[1],outlay=.1)])
        self.assertAlmostEqual(m["ret"],.1*(1-bt.FEE))

    def test_asof(self):
        s=bt.Series({DAYS[1]:1.,DAYS[2]:9.})
        self.assertIsNone(s.last(DAYS[0]))
        self.assertEqual(s.last(DAYS[1]),1.)
        self.assertEqual(s.window(DAYS[1]),[(DAYS[1],1.)])
        self.assertIsNone(s.last(DAYS[9],3))

    def test_momentum_skips_most_recent_month(self):
        p=list(enumerate([100.]*274))
        p[-22]=(252,90)
        p[-1]=(273,200)
        self.assertAlmostEqual(strategy.momentum(p)[0],-10.)
        self.assertIsNone(strategy.momentum(p[:-1]))
        self.assertEqual(strategy.apply_momentum(dict(signal(),momentum=None),True)["stage"],1)
        self.assertEqual(strategy.apply_momentum(dict(signal(),kind="bond"),True)["stage"],3)


class Brief(unittest.TestCase):
    def bundle(self):
        r = dict(signal(),trade="A",name="样本",target=3.,status="candidate",change="延续",
                 years=5,percentile=3.,asof=None,pe=None,yield_pct=None,stamp="",detail="",
                 warnings=[],source="",next="")
        return dict(rows=[r], cfg=CFG, time="08:17",date=DAYS[1],fund=["",{}])

    def test_brief_starts_both_formats(self):
        subject, text, html = mail.render(self.bundle())
        self.assertTrue(text.startswith("TL;DR"))
        self.assertIn("勿重复",subject)
        self.assertIn("首笔 ≤0.5%",text.splitlines()[1])
        self.assertLess(html.index("TL;DR"),html.index("全球低估日报"))
        self.assertIn("动量",text.splitlines()[2])

    def test_no_prompt_when_held_or_bad_data(self):
        for user in ["invalid",json.dumps({"asof":DAYS[1],"weights":{"A":3.}})]:
            _, text, _ = mail.render(self.bundle(),user)
            self.assertIn("暂不新增",text.splitlines()[0])
            self.assertNotIn("空仓首笔",text)
        bundle=self.bundle()
        bundle["rows"][0].update(target=0,status="missing")
        self.assertIn("行情不全",mail.render(bundle)[0])

