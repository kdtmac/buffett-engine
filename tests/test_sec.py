"""All SEC tests run without a network connection or credentials."""
import os
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from valuewatch import sec


AGENT = "Test Only research@example.org"


def statement(doc, start, end, filed, net, shares=10, form="10-Q"):
    # Synthetic fiscal statements. Cash = 2× earnings, cash capex = 1×.
    data = doc["facts"]["us-gaap"]
    for tag, value in (
        ("NetIncomeLoss", net),
        ("RevenueFromContractWithCustomerExcludingAssessedTax", net * 10),
        ("WeightedAverageNumberOfDilutedSharesOutstanding", shares),
        ("NetCashProvidedByUsedInOperatingActivities", net * 2),
        ("PaymentsToAcquirePropertyPlantAndEquipment", abs(net)),
    ):
        unit = "shares" if "Shares" in tag else "USD"
        data.setdefault(tag, {"units": {unit: []}})["units"][unit].append(
            dict(start=start, end=end, filed=filed, val=value, form=form)
        )


class SECProviderTest(unittest.TestCase):
    def setUp(self):
        self.raw = {"cik": 42, "facts": {"us-gaap": {}}}
        statement(self.raw, "2024-01-01", "2024-06-30", "2024-08-01", 40)
        statement(self.raw, "2024-01-01", "2024-12-31", "2025-02-01", 100, form="10-K")
        statement(self.raw, "2025-01-01", "2025-06-30", "2025-08-01", 50)
        statement(self.raw, "2025-01-01", "2025-12-31", "2026-02-01", 120, form="10-K")
        mock = patch.object(sec, "_download", return_value=self.raw)
        self.download = mock.start()
        self.addCleanup(mock.stop)

    def test_reporting_lag_and_no_double_count(self):
        statement(self.raw, "2026-01-01", "2026-06-30", "2026-08-03", 70)
        statement(self.raw, "2026-04-01", "2026-06-30", "2026-08-03", 32)
        statement(self.raw, "2026-01-01", "2026-06-30", "2026-08-06", 80, form="10-Q/A")
        prices = [(d, 120) for d in ["2026-02-02", "2026-08-03", "2026-08-04"]]
        data = sec.fetch("CIK42", prices, AGENT, splits=[])
        self.assertEqual(data["warnings"], [])
        self.assertEqual(data["report_date"], "2026-06-30")
        self.assertEqual((data["fcf"], data["previous_fcf"]), (140, 110))
        self.assertAlmostEqual(data["revenue_growth"], 1400 / 1100 - 1)
        self.assertAlmostEqual(data["profit_growth"], 140 / 110 - 1)
        pe = dict(data["pe_history"])
        self.assertEqual(pe["2026-02-02"], 10)
        self.assertAlmostEqual(pe["2026-08-04"], 1200 / 140)
        revised = sec.fetch("42", prices + [("2026-08-07", 120)], AGENT, splits=[])
        self.assertEqual(revised["pe_history"][:3], data["pe_history"])
        self.assertAlmostEqual(revised["pe_history"][-1][1], 1200 / 150)
        self.assertIn("CIK0000000042.json", revised["source"])

    def test_split_between_statements(self):
        statement(self.raw, "2026-01-01", "2026-03-31", "2026-05-01", 40, shares=40)
        statement(self.raw, "2025-01-01", "2025-03-31", "2026-05-01", 40, shares=40)
        prices = [("2026-02-02", 30), ("2026-04-21", 30), ("2026-05-04", 30)]
        result = sec.fetch("42", prices, AGENT, splits=[("2026-04-20", 4)])
        self.assertEqual(result["pe_history"], [(d, 10) for d, _ in prices])

    def test_diluted_eps_when_share_count_missing(self):
        ledger = self.raw["facts"]["us-gaap"]
        del ledger["WeightedAverageNumberOfDilutedSharesOutstanding"]
        ledger["EarningsPerShareDiluted"] = {"units": {"USD/shares": [{
            "filed": "2026-02-01", "start": "2025-01-01", "end": "2025-12-31",
            "val": 12, "form": "10-K",
        }]}}
        result = sec.fetch("42", [("2026-02-02", 30), ("2026-04-21", 30)], AGENT,
                           splits=[("2026-04-20", 4)])
        self.assertEqual(result["pe_history"][0][1], 10)
        self.assertEqual(result["pe_history"][1][1], 10)

    def test_ytd_sales_alongside_direct_rolling_profit(self):
        statement(self.raw, "2026-01-01", "2026-06-30", "2026-08-03", 70)
        self.raw["facts"]["us-gaap"]["NetIncomeLoss"]["units"]["USD"].append({
            "filed": "2026-08-03", "start": "2025-07-01", "end": "2026-06-30",
            "val": 140, "form": "10-Q",
        })
        data = sec.fetch("42", [("2026-08-04", 120)], AGENT, splits=[])
        self.assertAlmostEqual(data["revenue_growth"], 1400 / 1100 - 1)
        self.assertEqual(data["fcf"], 140)

    def test_retail_fiscal_calendar(self):
        self.raw["facts"]["us-gaap"].clear()
        start = date(2023, 1, 1)
        for year in range(3):
            for weeks in (12, 24, 36, 52):
                finish = start + timedelta(weeks=weeks, days=-1)
                filed = finish + timedelta(days=20)
                statement(self.raw, start.isoformat(), finish.isoformat(), filed.isoformat(),
                          (year + 1) * weeks, form="10-K" if weeks == 52 else "10-Q")
                if year == 2 and weeks != 52:
                    price_day = (filed + timedelta(days=1)).isoformat()
                    data = sec.fetch("42", [(price_day, 100)], AGENT, splits=[])
                    self.assertEqual(data["report_date"], finish.isoformat())
                    self.assertEqual(data["fcf"], 104 + weeks)
                    self.assertEqual(data["previous_fcf"], 52 + weeks)
                    self.assertAlmostEqual(data["pe_history"][-1][1], 1000 / (104 + weeks))
            start += timedelta(weeks=52)

    def test_missing_or_disjoint_cash_data_never_becomes_zero(self):
        self.raw["facts"]["us-gaap"]["PaymentsToAcquirePropertyPlantAndEquipment"]["units"]["USD"][-1]["end"] = "2025-12-30"
        result = sec.fetch("42", [("2026-02-02", 100)], AGENT, splits=[])
        self.assertIsNone(result["fcf"])
        self.assertEqual(result["previous_fcf"], 100)
        self.assertTrue(result["warnings"])

    def test_losses_and_stale_facts(self):
        statement(self.raw, "2025-01-01", "2025-12-31", "2026-02-02", -30, form="10-K/A")
        active = sec.fetch("42", [("2026-02-03", 90)], AGENT, splits=[])
        self.assertIsNone(active["pe_history"][-1][1])
        self.assertAlmostEqual(active["profit_growth"], -1.30)
        stale = sec.fetch("42", [("2026-08-01", 90)], AGENT, splits=[])
        self.assertIsNone(stale["fcf"])
        self.assertIsNone(stale["pe_history"][-1][1])

    @patch.dict(os.environ, {"SEC_USER_AGENT": ""})
    def test_bad_inputs_do_not_call_sec(self):
        for cik, agent, splits in [("42", "", []), ("4x", AGENT, []), ("42", AGENT, [("2026-01-01", 0)])]:
            data = sec.fetch(cik, [("2026-02-02", 20)], agent, splits=splits)
            self.assertEqual(data["pe_history"], [])
            self.assertTrue(data["warnings"])
        self.download.assert_not_called()

    def test_bad_response_does_not_expose_contact(self):
        self.download.side_effect = OSError(AGENT)
        data = sec.fetch("42", [("2026-02-02", 20)], AGENT, splits=[])
        self.assertNotIn(AGENT, repr(data))
        self.assertTrue(data["warnings"])
        self.assertIsNone(data["report_date"])
