from datetime import date
import unittest
from unittest.mock import patch

from valuewatch import indices

TODAY = date(2026, 1, 10)
HK = """
截至 2026-01-09 交易日，恒生科技（HSTECH）市盈率 PE 为 18.88x，市净率 PB 为 1.99x。
指标 当前值 3年分位 5年分位 10年分位 20年分位 市盈率 PE 18.88 8.00% 3.19% 5.88% 40.88%
市净率 PB 1.99 8.00% 3.19% 5.88% 40.88%
"""
MIRROR = """
静态市盈率 2026-01-08 38.1 81% 99% 滚动市盈率（TTM） 按跟踪ETF（QQQ）持仓加权计算的最近12个月盈利市盈率，
主口径 World PE Ratio · 2026-01-09 25.16 38% 50% 1990年起 偏低 近10年 前瞻市盈率
"""


def chart(values):
    records = ",".join(f"[Date.UTC({2016 + i // 12}, {i % 12}, 1),{value}]"
                       for i, value in enumerate(values))
    return f"""
    <b>The estimated Price-to-Earnings (P/E) Ratio for Nasdaq 100 Index is</b>
    {values[-1]} , calculated on 9 January 2026.
    P/E Ratio is calculated on the QQQ Etf, whose benchmark is the Nasdaq 100 Index.
    <script>detailPE_data = [{records},]; other = [[Date.UTC(2026, 0, 1),1.00]];</script>
    """


class IndexTests(unittest.TestCase):
    def test_calendar_and_percentiles(self):
        raw = chart([4] + [22] * 59 + [24] * 60 + [22])
        record = indices._world(raw, "QQQ", TODAY)
        self.assertEqual(record["pe_percentile"], 50)
        self.assertEqual(record["pe_history"][1], ("2016-02-29", 22.0))
        self.assertEqual(record["pe_history"][-1], ("2026-01-09", 22.0))
        self.assertEqual(record["pe_asof"], "2026-01-09")
        self.assertEqual(record["pe_years"], 10)
        with self.assertRaises(ValueError):
            indices._world(raw, "SPY", TODAY)

    def test_stale_future_corrupt_or_truncated(self):
        raw = chart([22] * 121)
        cases = [raw.replace("9 January", "11 January"),
                 raw.replace("9 January 2026", "9 January 2025"),
                 raw.replace("22 , calculated", "21 , calculated"),
                 raw.replace("2017,", "2018,"),
                 raw.replace("detailPE_data", "marketing_chart"),
                 chart([22] * 120 + [4]), chart([22] * 120 + [0.1]),
                 chart([22] * 110)]
        for example in cases:
            with self.assertRaises(ValueError):
                indices._world(example, "QQQ", TODAY)

    def test_snapshots(self):
        self.assertEqual(indices._mirror(MIRROR, "QQQ", TODAY)["pe_percentile"], 38)
        tech = indices._stockcheck(HK, "HSTECH", TODAY)
        self.assertEqual((tech["pe_years"], tech["pe_percentile"]), (5, 3.19))
        main = indices._stockcheck(HK.replace("HSTECH", "HSI"), "HSI", TODAY)
        self.assertEqual((main["pe_years"], main["pe_percentile"]), (10, 5.88))
        with self.assertRaises(ValueError):
            indices._stockcheck(HK, "HSI", TODAY)
        with self.assertRaises(ValueError):
            indices._stockcheck(HK, "HSTECH", date(2026, 1, 20))

    def test_fetch_fails_closed(self):
        with patch.object(indices, "_download", side_effect=OSError):
            for symbol in ["^N225", "^HSI", "^GSPC"]:
                result = indices.fetch(symbol)
                self.assertTrue(result["warnings"])
                self.assertNotIn("pe_percentile", result)
        with patch.object(indices, "_download", side_effect=[TimeoutError(), MIRROR]), \
             patch.object(indices, "datetime") as clock:
            clock.now.return_value.date.return_value = TODAY
            result = indices.fetch("^NDX")
        self.assertEqual(result["pe"], 25.16)
        self.assertIn("gjdrb", result["source"])
        self.assertTrue(result["warnings"])
