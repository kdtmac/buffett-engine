import copy
import json
import unittest
from datetime import date
from html import escape

from valuewatch import data, domestic, mail, strategy


DAY = date(2026, 12, 19)
CFG, ASSETS = data.settings()
ASSET = {a["symbol"]: a for a in ASSETS}


def candidate(symbol, target=3):
    row = strategy.assess(ASSET[symbol], {}, DAY, CFG)
    row.update(stage=3, target=target, status="candidate", change="", dd=41, years=5,
               percentile=98 if row["kind"] == "bond" else 2, reason="模拟")
    if row["kind"] == "bond":
        row.update(yield_pct=5.4)
    return row


def bundle(*rows):
    return dict(rows=list(rows), cfg=CFG, date=str(DAY), time="08:17", fund=["", {}])


def portfolio(weights, **other):
    return json.dumps(dict(asof=str(DAY), weights=weights, **other))


class Domestic(unittest.TestCase):
    def test_entire_universe_even_when_every_feed_fails(self):
        self.assertEqual(set(ASSET), set(domestic.ROUTES))
        rows, snapshot = strategy.scan([(a, {}) for a in ASSETS], DAY, CFG, {})
        saved = copy.deepcopy(rows)
        _, text, html = mail.render(bundle(*rows))
        self.assertEqual(rows, saved)
        self.assertNotIn("境内", json.dumps(snapshot, ensure_ascii=False))
        for version in text, html:
            self.assertEqual(version.count("境内建议 · 新增 0%"), len(rows))
            self.assertEqual(version.count("匹配度 "), len(rows))
        for row in rows:
            route = domestic.route(row)
            self.assertIn(route.describe(), text)
            self.assertIn(escape(route.describe()), html)
            self.assertTrue(route.note)
            if route.product:
                self.assertTrue(route.channel)
            if route.url:
                self.assertTrue(route.url.startswith("https://"))

    def test_bond_and_single_name_do_not_turn_into_substitute_buys(self):
        msg = bundle(candidate("TLT"), candidate("IEF"), candidate("NVDA"))
        subject, text, html = mail.render(msg)
        self.assertIn("境内新增 0%", subject)
        for version in text, html:
            self.assertIn("暂无合适替代", version)
            self.assertIn("003972", version)
            self.assertIn("支付宝", version)
            self.assertIn("原标的第3档 ≤3%", version)
            self.assertEqual(version.count("境内建议 · 新增 0%"), 3)
            self.assertNotIn("境内建议 · 核实后", version)

    def test_local_tracker_first_and_shared_cap(self):
        msg = bundle(candidate("TLT"), candidate("^NDX", 6))
        subject, text, _ = mail.render(msg)
        self.assertIn("513870", subject)
        self.assertIn("QQQ", text.splitlines()[1])
        self.assertIn("TLT", text.splitlines()[3])
        self.assertIn("016452", text)
        self.assertIn("空仓首笔 ≤1.5%，与原标的合计 ≤6%", text)
        _, text, _ = mail.render(msg, portfolio({"^NDX": 5.75}))
        self.assertIn("最多补 0.25 个百分点", text.splitlines()[1])
        self.assertIn("核实后最多补 0.25 个百分点", text)
        self.assertNotIn("空仓首笔", text)

    def test_private_and_group_blocks_win(self):
        msg = bundle(candidate("HSTECH.HK", 1.5))
        for raw in (portfolio({"HSTECH.HK": 1.5}), portfolio({}, hold=["HSTECH.HK"]),
                    portfolio({"513050": 2}), "invalid", '{"asof":"2020-01-01","weights":{}}'):
            subject, text, html = mail.render(msg, raw)
            self.assertIn("暂不新增", subject)
            for version in text, html:
                self.assertIn("境内建议 · 新增 0%", version)
                self.assertNotIn("空仓首笔", version)
        msg = bundle(candidate("0700.HK"), candidate("9988.HK"))
        self.assertIn("核实后最多补 0.25 个百分点", mail.render(msg, portfolio({"9988.HK": 7.75}))[1])

    def test_permissions_and_fallback(self):
        self.assertIn("港股通", mail.render(bundle(candidate("0700.HK")))[1])
        self.assertIn("创业板权限", mail.render(bundle(candidate("300750.SZ")))[1])
        for symbol in ("EWJ", "VGK", "INDA", "EWZ", "VT", "^RUT", "NEW"):
            row = dict(candidate("EWJ"), symbol=symbol)
            self.assertEqual(domestic.size(row, {}, CFG), 0)
            self.assertIn("暂无合适替代", domestic.route(row).describe())

    def test_no_signal_never_gets_positive_position(self):
        for status in ("watch", "wait", "blocked", "budget", "missing"):
            row = dict(candidate("^HSI"), target=0, status=status)
            self.assertEqual(domestic.size(row, {}, CFG), 0)
            self.assertIn("境内建议 · 新增 0%", mail.render(bundle(row))[1])
