"""Offline fixtures for CN/HK feeds. Run via python -m unittest discover -s tests."""
import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from valuewatch import china


class ChinaFeeds(unittest.TestCase):
    def setUp(self):
        self.day = datetime.now(china._CHINA).date()

    @patch("valuewatch.china._read")
    def test_index_alignment_and_pe_gaps(self, read):
        day, prev = self.day, self.day - timedelta(days=1)
        read.return_value = {"data": [
            dict(indexCode="000510", tradeDate=day.strftime("%Y%m%d"), close=92, peg=15),
            dict(indexCode="000510", tradeDate=prev.strftime("%Y%m%d"), close=90, peg=None),
        ]}
        res = china.fetch("000510.SS", "index")
        self.assertEqual(res["prices"], [(prev.isoformat(), 90), (day.isoformat(), 92)])
        self.assertEqual(res["pe_history"], [(prev.isoformat(), None), (day.isoformat(), 15)])
        self.assertEqual(read.call_count, 1)

    @patch("valuewatch.china._read")
    def test_chinese_stock_source_and_units(self, read):
        day = str(self.day)
        def row(**kw):
            return {"result": {"data": [dict(SECUCODE="600519.SH", **kw)]}}
        read.side_effect = [
            row(TRADE_DATE=day, PE_TTM=12.2, CLOSE_PRICE=25.2),
            row(REPORT_DATE=day, TOTALOPERATEREVETZ=9.8, PARENTNETPROFITTZ=-5, PARENTNETPROFIT=60),
            row(REPORT_DATE=day, NETCASH_OPERATE=120, CONSTRUCT_LONG_ASSET=33),
        ]
        data = china.fetch("600519.SS", "stock")
        self.assertEqual(data["pe_history"], [(day, 12.2)])
        self.assertAlmostEqual(data["revenue_growth"], .098)
        self.assertEqual(data["profit_growth"], -.05)
        self.assertEqual(data["fcf"], 87)
        self.assertIsNone(data["previous_fcf"])

    def test_baidu_hk_sampled_observations(self):
        chart = dict(header=["市盈率(TTM)"], body=[["2023-01-01", "10.30"], ["2023-01-08", "-"]])
        info = {"result": {"code": "00700", "chartInfo": [chart]}}
        raw = {"Result": [{"DisplayData": {"resultData": {"tplData": info}}}]}
        with patch.object(china, "_read", return_value=raw):
            self.assertEqual(china._baidu("00700", True, date(2023, 2, 1)),
                             [("2023-01-01", 10.30), ("2023-01-08", None)])
            with self.assertRaises(ValueError):
                china._baidu("09988", True, date(2023, 2, 1))

    @patch("valuewatch.china._read")
    def test_fallback_pe_pct_is_not_reconstructed_history(self, read):
        d = str(self.day)
        obj = {"symbol": "00700.HK", "valuationSummary": {"pe": {
            "date": d, "start": str(self.day - timedelta(days=1095)), "multiple": 11.2,
            "count": 739, "percentile": 0.009}}}
        read.side_effect = [
            {"data": {"hk00700": {"day": [[d, "330", "331", "332"]]}}},
            OSError("unavailable"),
            '<script id="initial-detail">' + json.dumps(obj) + '</script>',
            OSError("no fundamentals"),
        ]
        result = china.fetch("0700.HK", "stock")
        self.assertEqual(result["prices"], [(d, 331)])
        self.assertEqual(result["pe_history"], [])
        self.assertAlmostEqual(result["pe_percentile"], .9)
        self.assertEqual(result["pe_asof"], d)
        self.assertEqual(result["pe_years"], 3)
        self.assertIsNone(result["report_date"])
        self.assertTrue(result["warnings"])

    def test_ytd_cashflow_sign_and_missing_capex(self):
        def item(year, code, amount):
            return dict(REPORT_DATE=f"{year}-09-30", STD_ITEM_CODE=code, AMOUNT=amount)
        rows = [item(2025, "003999", 100), item(2026, "003999", 60),
                item(2025, "005005", -30), item(2025, "005007", -5)]
        data = china._cashflows(rows, True, date(2026, 9, 30))
        self.assertAlmostEqual(data["operating_cash_growth"], -.4)
        self.assertIn("-40.0%", data["cashflow_warning"])
        self.assertIsNone(data["fcf"])
        self.assertEqual(data["previous_fcf"], 65)
        rows.extend([item(2026, "005005", -45), item(2026, "005007", -22)])
        self.assertEqual(china._cashflows(rows, True, date(2026, 9, 30))["fcf"], -7)

    def test_exclude_future_and_invalid_reports(self):
        reports = [
            dict(REPORT_DATE="2025-09-30", HOLDER_PROFIT=-11),
            dict(REPORT_DATE="2026-09-30", HOLDER_PROFIT=18, HOLDER_PROFIT_YOY=120, OPERATE_INCOME_YOY=18),
            dict(REPORT_DATE="2026-12-31", NOTICE_DATE="2027-04-01", OPERATE_INCOME_YOY=19),
        ]
        data = china._growth(reports, True, date(2027, 1, 12))
        self.assertEqual(data["report_date"], "2026-09-30")
        self.assertAlmostEqual(data["revenue_growth"], .18)
        self.assertIsNone(data["profit_growth"])
        with self.assertRaises(ValueError):
            china._growth(reports, True, date(2028, 1, 1))

    @patch("valuewatch.china._read")
    def test_stale_snapshot_rejected(self, read):
        stale = str(self.day - timedelta(days=10))
        read.return_value = f"（000510）近 5 年历史分位。PE 13，PE 分位 1.2%。数据截至 {stale}"
        with self.assertRaises(ValueError):
            china._fallback("000510", self.day, True)

    @patch("valuewatch.china._read")
    def test_bad_inputs_never_create_signals(self, read):
        self.assertFalse(china.fetch('abc").SS', "stock")["prices"])
        read.assert_not_called()
        read.side_effect = TimeoutError("sensitive error")
        result = china.fetch("0700.HK", "stock")
        self.assertFalse(result["prices"])
        self.assertFalse(result["pe_history"])
        self.assertTrue(result["warnings"])
        self.assertNotIn("sensitive", str(result["warnings"]))

    def test_wrong_symbol_and_nonfinite(self):
        with self.assertRaises(ValueError):
            china._from_rows([{"SECUCODE": "foo"}], "bar", "day", "p", "pe", "SECUCODE", self.day)
        d = str(self.day)
        self.assertEqual(china._series([(d, "NaN")], self.day), [(d, None)])
        self.assertEqual(china._series([(d, "inf")], self.day, positive=True), [])


class FundHoldings(unittest.TestCase):
    EXAMPLE = """
    <table><tr><th>股票名称</th><th>持仓占比</th></tr>
    <tr><td><a href="//quote.eastmoney.com/unify/r/116.00700">腾讯控股</a></td>
    <td class="alignRight">31.18%</td><td>4.96%</td></tr>
    <tr><td><a href="//quote.eastmoney.com/unify/r/105.PDD">拼多多</a></td>
    <td class="alignRight">6.92%</td></tr></table>
    <a href="https://fundf10.eastmoney.com/ccmx_513050.html">前十持仓占比合计：</a>
    <span class="sum-num">38.10%</span><span>持仓截止日期: 2026-09-30</span>
    """

    def test_dated_top_positions(self):
        day, weights = china._holdings(self.EXAMPLE, "513050", date(2026, 12, 19))
        self.assertEqual(day, "2026-09-30")
        self.assertEqual(weights, {"0700.HK": 31.18, "PDD": 6.92})
        self.assertEqual(china._listed_symbol("1", "600519"), "600519.SS")
        self.assertEqual(china._listed_symbol("0", "300750"), "300750.SZ")

    def test_invalid_portfolio_never_returns_zero_weight(self):
        for page in (self.EXAMPLE.replace("38.10%", "45.99%"),
                     self.EXAMPLE.replace("105.PDD", "116.00700"),
                     self.EXAMPLE.replace("2026-09-30", "2025-12-31"),
                     self.EXAMPLE.replace("513050", "513100"),
                     self.EXAMPLE.replace("105.PDD", "198.0001")):
            with self.assertRaises(ValueError):
                china._holdings(page, "513050", date(2026, 12, 19))

    @patch("valuewatch.china._read", side_effect=TimeoutError("unavailable"))
    def test_errors_are_explicit(self, read):
        with self.assertRaises(ValueError):
            china.etf_holdings("513050/..")
        read.assert_not_called()
        with self.assertRaises(ValueError):
            china.etf_holdings("513050")


if __name__ == "__main__":
    unittest.main()
