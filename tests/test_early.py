"""Daily integration, point-in-time restrictions and experimental budget safety."""
import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from valuewatch import __main__ as app
from valuewatch import backtest, data, early, history, mail, policy, review, strategy
from valuewatch.compare_early import variant

CFG, ASSETS = data.settings()
INDEX = {a["symbol"]: a for a in ASSETS}
CSI = "000300.SS"
DAY = date(2024, 9, 25)
EVENT = policy.recent(policy.history(), DAY)
PILOT = dict(CFG, early=dict(long="pilot", deep="pilot", policy="pilot", cap=.5))


def quote(rank=10, last=60, top=100, n=1260):
    price = []
    d = DAY - timedelta(days=1)
    while len(price) < n:
        if d.weekday() < 5:
            price.append((d.isoformat(), last + (top-last)*len(price)/(n-1)))
        d -= timedelta(days=1)
    return dict(prices=price[::-1], pe=10, pe_percentile=rank, pe_asof=price[0][0], pe_years=7)


def scan(q, cfg=CFG, symbol=CSI, event=None, prev=None):
    return strategy.scan([(INDEX[symbol], q)], DAY, cfg, prev or {}, event)


def report(rows, cfg=CFG):
    return dict(rows=rows, date=str(DAY), time="08:17", cfg=cfg, fund=["",{}], tech=["",{}])


class EarlyTests(unittest.TestCase):
    def test_history_coverage_bad_older_quote_and_thresholds(self):
        bars = quote()["prices"]
        self.assertEqual(early.drawdowns(bars)[1], 40)
        self.assertIsNone(early.drawdowns(bars[1:])[1])
        self.assertEqual(early.drawdowns(bars[-755:]), (None,None))
        bars[100] = (bars[100][0], 1000)
        a,b = early.drawdowns(bars)
        self.assertIsNotNone(a)
        self.assertIsNone(b)
        self.assertTrue(early.flags(30, None, 20)["long"])
        self.assertFalse(early.flags(31, 44, 20.01)["long"])
        self.assertFalse(early.flags(29.9, 39.9, 10)["long"])

    def test_multiyear_decline_and_independent_cheap_signal(self):
        rows, snap = scan(quote())
        r = rows[0]
        self.assertEqual((r["early"],r["target"],r["status"]), (1,0,"wait"))
        self.assertLess(r["dd"],20)
        self.assertEqual(scan(quote(5,100,n=252))[0][0]["early"], 2)
        self.assertEqual(scan(quote(5.01,100,n=252))[0][0]["early"], 0)
        rows2,_ = scan(quote(5), prev=snap)
        self.assertEqual(rows2[0]["fresh"], 2)
        self.assertEqual(scan(quote(),prev=snap)[0][0]["fresh"], 0)
        self.assertNotIn("fresh", snap["rows"][0])

    def test_publication_order_and_territory(self):
        self.assertEqual(scan(quote(),event=EVENT)[0][0]["early"], 5)
        for event in (dict(EVENT,published=str(DAY)),dict(EVENT,published="2024-09-26"),
                      dict(EVENT,published="2024-08-25"),dict(EVENT,before_close=False)):
            self.assertEqual(scan(quote(),event=event)[0][0]["early"],1)
        for symbol,q in (("^HSI",dict(quote(),pe_asof="2024-09-20")), ("^NDX",quote())):
            self.assertEqual(scan(q,symbol=symbol,event=EVENT)[0][0]["early"],1)
        self.assertEqual(scan(quote(21),event=EVENT)[0][0]["early"],0)

    def test_stale_short_and_non_index_stay_blocked(self):
        for s, q in ((CSI,dict(quote(4),pe_asof="2024-08-30")), (CSI,quote(4,n=251)),
                     ("0700.HK",quote(3)), ("000510.SS",quote(1)), ("TLT",quote(3))):
            r = scan(q, PILOT, s, EVENT)[0][0]
            self.assertNotIn("early",r)
            self.assertEqual(r["target"],0)

    def test_disable_and_mix(self):
        cfg = dict(CFG,early=dict(long="off",policy="off",deep="watch",cap=.5))
        self.assertEqual(scan(quote(5),cfg,event=EVENT)[0][0]["early"],2)
        self.assertEqual(scan(quote(10),cfg,event=EVENT)[0][0]["early"],0)
        cfg["early"]["long"] = "pilot"
        self.assertEqual(scan(quote(5,100),cfg,event=EVENT)[0][0]["target"],0)

    def test_single_cap_never_displaces_formal_order(self):
        r = scan(quote(4),PILOT,event=EVENT)[0][0]
        self.assertEqual((r["early"],r["target"]),(7,.5))
        base = quote(4,n=252)
        inputs = [(INDEX[CSI],quote(4)), (INDEX["^NDX"],base)]
        rows,_ = strategy.scan(inputs,DAY,dict(PILOT,max_names=1),{},EVENT)
        self.assertEqual([r["target"] for r in rows],[0,6])
        self.assertNotIn("probe_cap",rows[1])
        self.assertEqual(rows[0]["status"],"budget")

    def test_report_and_private_overlap_hold(self):
        rows,_ = scan(quote(5))
        _,plain,html = mail.render(report(rows))
        for text in (plain,html):
            for word in ("510300", "估值最低5%", "距5年高点跌 40.0%", "只观察，新增 0%"):
                self.assertIn(word,text)
        rows,_ = scan(quote(4),PILOT,"HSTECH.HK")
        subject,plain,_ = mail.render(report(rows,PILOT))
        self.assertIn("新增 0%",subject)
        self.assertNotIn("空仓首笔",plain)

    def test_archive_and_separate_latches(self):
        _,snap = scan(quote(4))
        records = []
        for i,bits in enumerate([3,3,None,1,3]):
            r = dict(snap["rows"][0],asof=str(DAY+timedelta(days=i-1)),secret="private")
            if bits is None:
                del r["early"]
            else:
                r["early"] = bits
            records.append(history.public(dict(snap, rows=[r],date=str(DAY+timedelta(days=i)))))
        self.assertFalse(review.events(records))
        self.assertEqual([sum(map(len,review.events(records,b).values())) for b in (1,2,4)], [1,2,0])
        self.assertNotIn("private",json.dumps(records))
        for key, bad in (("early",True),("early",8),("dd5",101),("dd3",float("nan"))):
            with self.assertRaises(ValueError):
                history.public(dict(snap, rows=[dict(snap["rows"][0], **{key:bad})]))

    def test_stored_announcement_does_not_roll_forward_its_date(self):
        _,snap = scan(quote(4))
        snap = history.public(dict(snap,policy_date="2024-09-24",policy_feed="rrr",title="private"))
        self.assertNotIn("private",json.dumps(snap))
        self.assertEqual(policy.carry(snap,date(2024,10,24))["published"],"2024-09-24")
        self.assertIsNone(policy.carry(snap,date(2024,10,25)))
        with self.assertRaises(ValueError):
            history.public(dict(snap,policy_feed="private"))
        with self.assertRaises(ValueError):
            history.public(dict(snap,policy_date=str(DAY)))

    @patch("valuewatch.__main__.datetime")
    @patch("valuewatch.china.etf_holdings",return_value=("",{}))
    @patch("valuewatch.data.collect",return_value=[(INDEX[CSI],quote(5))])
    @patch("valuewatch.policy.live")
    def test_feed_failure_and_dated_live_event(self,live,collect,holdings,now):
        now.now.return_value.date.return_value=DAY
        live.side_effect = OSError("private")
        bundle,_ = app.build({})
        self.assertEqual(bundle["rows"][0]["early"],3)
        self.assertIn("政策资料不全",mail.render(bundle)[1])
        self.assertNotIn("private",bundle["policy_warning"])
        live.side_effect = None
        live.return_value = ([dict(EVENT,feed="equity")],"")
        bundle,snapshot = app.build({})
        self.assertEqual(history.public(snapshot)["policy_feed"],"equity")
        self.assertEqual(bundle["rows"][0]["early"],7)
        self.assertIn(EVENT["source"],mail.render(bundle)[2])

    def test_simulator_first_fill_cooldown_and_no_daily_probes(self):
        d = [str(DAY+timedelta(days=n)) for n in range(32)]
        px = {CSI:dict.fromkeys(d,100)}
        early_row = strategy.assess(INDEX[CSI],quote(4),DAY,CFG)
        early_row["early"] = 7
        normal = strategy.assess(INDEX[CSI],quote(18,n=252),DAY,CFG)
        book = {day:[early_row if i<8 else normal] for i,day in enumerate(d)}
        plan = variant(book,7,.5)
        _,_,trades = backtest.simulate(px,plan,CFG,d[0],d[-1])
        self.assertEqual([t["tier"] for t in trades],[0,1])
        self.assertEqual([t["execution"] for t in trades],[d[1],d[23]])
        self.assertAlmostEqual(trades[0]["outlay"],.005)
        self.assertLess(sum(t["outlay"] for t in trades),.015)
        self.assertNotIn("probe_cap",early_row)
        self.assertNotIn(d[0],variant(book,0,.5))
