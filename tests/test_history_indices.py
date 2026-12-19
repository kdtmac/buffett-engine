import unittest
from datetime import date
from unittest.mock import patch

from valuewatch import history_indices as hist

TODAY = date(2024, 3, 9)
HK = """
截至 2024-03-08 交易日，恒生科技（HSTECH）市盈率 PE 为 17.10x。
<script>window.__SSG_CHART__ = {"20Y":{
"dates":["2024-02-16","2024-02-23","2024-03-01","2024-03-08"],
"pe":[null,20,null,17.1],"pb":[null,3,4,5]}};</script>
"""
ETF = """
The estimated P/E Ratio is 0.25 , calculated on 8 March 2024 .
P/E Ratio is calculated on the EWZ Etf, whose benchmark is the Brazil Stock Market.
<script>detailPE_data = [[Date.UTC(2024, 0, 1),9.00],[Date.UTC(2024, 1, 1),10.00],
[Date.UTC(2024, 2, 1),0.2477],]; other = [[Date.UTC(2024, 3, 1),42]];</script>
"""


class HistoryIndexTests(unittest.TestCase):
    def test_no_interpolation_or_prelaunch_values(self):
        with patch.object(hist.indices, "_download", return_value=HK):
            self.assertEqual(hist.history("HSTECH.HK"), [
                ("2024-02-23", 20.0), ("2024-03-01", None), ("2024-03-08", 17.1)])
            self.assertEqual(hist.history("^HSI"), [])

    def test_weekly_reject_misalignment_or_mismatched_latest(self):
        for bad in (HK.replace(",20,", ","), HK.replace("03-01", "02-23"),
                    HK.replace("03-01", "03-10"), HK.replace("17.10x", "18.10x"),
                    HK.replace("20Y", "3Y"), HK.replace("03-08", "03-15")):
            with self.assertRaises(ValueError):
                hist._weekly(bad, "HSTECH", TODAY)

    def test_month_end_not_first_of_month_and_quarantine_spike(self):
        expected = [("2024-01-31", 9.0), ("2024-02-29", 10.0), ("2024-03-08", None)]
        self.assertEqual(hist._monthly(ETF, "EWZ", TODAY), expected)
        jump = ETF.replace("0.25", "4.25").replace("0.2477", "4.2477")
        self.assertEqual(hist._monthly(jump, "EWZ", TODAY), expected)
        with self.assertRaises(ValueError):
            hist._monthly(ETF, "SPY", TODAY)
        with self.assertRaises(ValueError):
            hist._monthly(ETF.replace("8 March", "10 March"), "EWZ", TODAY)

    def test_on_failure_return_no_history(self):
        with patch.object(hist.indices, "_download", side_effect=TimeoutError):
            for symbol in ("^HSI", "EWZ", "UNKNOWN"):
                self.assertEqual(hist.history(symbol), [])
