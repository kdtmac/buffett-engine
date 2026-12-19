"""Offline release-date and historical cash-flow checks."""
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from valuewatch import history_cn as h
from valuewatch.strategy import quality


def mainland(end, notice, profit=100, ocf=100):
    return dict(REPORT_DATE=end, NOTICE_DATE=notice, PARENTNETPROFIT=profit,
                PARENTNETPROFITTZ=10, TOTALOPERATEREVETZ=5, NETCASH_OPERATE=ocf,
                CONSTRUCT_LONG_ASSET=20)


class HistoricalQuality(unittest.TestCase):
    def test_disclosure_cutoff_and_cash_arriving_later(self):
        old = mainland("2022-06-30", "2022-08-12")
        new = mainland("2023-06-30", "2023-08-10", ocf=120)
        cash = [old, dict(new, NOTICE_DATE="2023-08-14")]
        future = mainland("2023-09-30", "2023-10-14", ocf=1)
        args = ([new, future, old], cash + [future], False, {})
        self.assertEqual(h._replay(*args, date(2023, 8, 10)), {})
        records = h._replay(*args, date(2023, 10, 14))
        self.assertEqual(list(records), ["2023-08-11", "2023-08-15"])
        first, second = records.values()
        self.assertIsNone(first["fcf"])
        self.assertTrue(first["cashflow_warning"])
        self.assertEqual((second["fcf"], second["previous_fcf"]), (100, 80))
        self.assertEqual(second["profit_growth"], .1)
        self.assertFalse(quality(second, date(2023, 8, 15)))

    def test_same_day_tie_and_later_old_period(self):
        last = mainland("2024-03-31", "2024-04-28")
        annual = mainland("2023-12-31", "2024-04-28")
        prior = mainland("2023-03-31", "2023-04-28", profit=-10)
        late = mainland("2023-09-30", "2024-05-01")
        rows = [last, annual, prior, late]
        records = h._replay(rows, rows, False, {}, date(2024, 5, 3))
        self.assertEqual(list(records), ["2023-04-29", "2024-04-29"])
        current = records["2024-04-29"]
        self.assertEqual(current["report_date"], "2024-03-31")
        self.assertIsNone(current["profit_growth"])

    @patch("valuewatch.china._read")
    def test_hk_notice_title_and_issuer_match(self, read):
        def item(title, published, code="00700", category="011001003011"):
            return dict(title=title, notice_date=published,
                        columns=[dict(column_code=category)],
                        codes=[dict(stock_code=code, ann_type="H")])
        read.return_value = {"data": {"list": [
            item('截至二零二三年十二月三十一日止全年<font>业绩</font>公布',
                 "2024-03-20", category="011001003005"),
            item("2 0 2 4 年三月底止季度业绩公告", "2024-05-15"),
            item("截至2024年6月30日业绩公告", "2024-08-01", code="09988"),
            item("截至2024年9月30日业绩公告", "2024-11-03", category="011001003002"),
            item("截至2025年3月31日业绩公告", "2025-03-28"),
        ]}}
        self.assertEqual(h._hk_notices("00700"), {
            date(2023, 12, 31): date(2024, 3, 20),
            date(2024, 3, 31): date(2024, 5, 15),
        })

    @patch("valuewatch.china._read")
    def test_hk_missing_capex_blocks_even_with_growth(self, read):
        end = "2024-06-30"
        def records(rows):
            return {"result": {"data": [
                dict(row, SECUCODE="00700.HK", REPORT_DATE=end, DATE_TYPE_CODE="002")
                for row in rows]}}
        read.side_effect = [
            {"data": {"list": [
                dict(title="截至2024年6月30日业绩公告", notice_date="2024-08-14",
                     codes=[dict(stock_code="00700", ann_type="H")],
                     columns=[dict(column_code="011001003007")])]}},
            records([dict(HOLDER_PROFIT=100, HOLDER_PROFIT_YOY=24, OPERATE_INCOME_YOY=7)]),
            records([dict(STD_ITEM_CODE="003999", AMOUNT=150),
                     dict(STD_ITEM_CODE="005005", AMOUNT=-20)]),
        ]
        res = h.history({"symbol": "0700.HK"}, through=date(2024, 8, 16))
        self.assertEqual(list(res), ["2024-08-15"])
        report = res["2024-08-15"]
        self.assertEqual((report["date_basis"], report["revenue_growth"]), ("notice", .07))
        self.assertIsNone(report["fcf"])
        self.assertIn("自由现金流未核实", quality(report, date(2024, 8, 16)))

    @patch("valuewatch.history_cn._hk_notices", side_effect=OSError)
    @patch("valuewatch.history_cn._rows")
    def test_hk_fiscal_year_lag_is_flagged(self, rows, _notices):
        end = date(2024, 3, 31)
        annual = dict(REPORT_DATE=str(end), DATE_TYPE_CODE="001", HOLDER_PROFIT=100)
        rows.side_effect = [[annual], [], [annual], []]
        asset = {"symbol": "9988.HK"}
        day = end + timedelta(days=125)
        self.assertEqual(h.history(asset, through=day - timedelta(days=1)), {})
        result = h.history(asset, through=day)
        self.assertEqual(result[str(day)]["date_basis"], "lag")
        interim = dict(annual, DATE_TYPE_CODE="002")
        self.assertEqual(h._available(interim, True, {}), (end + timedelta(days=95), "lag"))

    @patch("valuewatch.china._read")
    def test_mismatched_symbols_and_non_stocks_rejected(self, read):
        with self.assertRaises(ValueError):
            h.history({"kind": "index", "symbol": "000300.SS"})
        read.assert_not_called()
        read.return_value = {"result": {"data": [dict(SECUCODE="000858.SZ")]}}
        with self.assertRaises(ValueError):
            h._rows("600519.SH", False, True)
