from datetime import date
import json
import unittest
from unittest.mock import patch

from valuewatch import data, mail, overlap, strategy, __main__ as app

CFG, ASSETS = data.settings()
DAY = date(2026,12,19)
STAMP = "2026-09-30"
FUND = (STAMP, {"0700.HK": 31.18, "9988.HK": 27.2, "PDD": 6.92, "1810.HK": 5.99, "3690.HK": 5.82,
                "9999.HK": 4.83, "9618.HK": 3.39, "9961.HK": 2.61, "9888.HK": 2.44, "2423.HK": 1.23})
TECH = (STAMP, {"9999.HK": 8.45, "0700.HK": 8.09, "9988.HK": 8, "3690.HK": 7.75, "0992.HK": 7.69,
                "1810.HK": 7.59, "0981.HK": 7.3, "1211.HK": 7.1, "9618.HK": 4.83, "9888.HK": 4.06})


def example():
    rows, _ = strategy.scan([(a,{}) for a in ASSETS], DAY, CFG, {})
    for r in rows:
        if r["symbol"] == overlap.TECH:
            r.update(status="candidate", stage=1, target=1.5, dd=39.6, percentile=3.6, years=5)
    return dict(cfg=CFG, date=str(DAY), time="08:17", rows=rows, fund=FUND, tech=TECH)


def holdings(weights):
    return json.dumps(dict(asof=str(DAY), weights=weights))


class Overlap(unittest.TestCase):
    def test_comparison_is_directional(self):
        common, weight = overlap.shared(FUND, TECH, DAY)
        self.assertEqual(len(common), 7)
        self.assertAlmostEqual(weight, 48.77)
        self.assertAlmostEqual(overlap.shared(TECH, FUND, DAY)[1], 80.85)
        _, text, html = mail.render(example())
        for content in text, html:
            self.assertIn("48.77%", content)
            self.assertIn("7 只相同", content)
            self.assertNotIn("空仓首笔", content)
            self.assertNotIn("未核清前", content)
            self.assertIn("恒生科技新增 0%", content)
            self.assertNotIn("≤1.5%", content)

    def test_missing_old_incomplete_or_misaligned_disclosure(self):
        for report in [None, ("", {}), ("2026-06-30", TECH[1]), ("2026-09-29", TECH[1]),
                       (STAMP, {"0700.HK":8.09})]:
            msg = dict(example(), tech=report)
            self.assertIsNone(overlap.shared(FUND, report, DAY))
            subject, text, _ = mail.render(msg, holdings({"513050":2, "0700.HK":1}))
            self.assertIn("恒生科技新增 0%", subject)
            self.assertIn("基金重叠不明", text)

    def test_each_fund_once_and_each_stock_looked_through(self):
        weights = {"0700.HK":1, "513050":2, "513180":0.5, "013402":0.25, "3033.HK":0.25}
        _, text, _ = mail.render(example(), holdings(weights))
        self.assertIn("中国互联网合计 4.00%", text)
        self.assertIn("其中腾讯约 1.70%", text)
        self.assertIn("最多补 0.5 个百分点", text)

    def test_missing_positions_and_full_group_block(self):
        for weights in ({"513050":1}, {"0700.HK":1}, {"0700.HK":2, "513050":6}):
            subject, text, _ = mail.render(example(), holdings(weights))
            self.assertIn("恒生科技新增 0%", subject)
            self.assertNotIn("空仓首笔", text)
        self.assertIn("上限", mail.render(example(), holdings({"0700.HK":2, "513050":6}))[1].splitlines()[1])

    @patch.object(app.data, "collect", return_value=[])
    @patch.object(app.china, "etf_holdings", side_effect=[ValueError(), TECH])
    def test_failure_isolated_and_no_archive_of_positions(self, fetch, collect):
        bundle, snapshot = app.build({})
        self.assertEqual([a.args[0] for a in fetch.call_args_list], ["513050","513180"])
        self.assertEqual(bundle["fund"], ("", {}))
        self.assertEqual(bundle["tech"], TECH)
        self.assertNotIn("tech", snapshot)
