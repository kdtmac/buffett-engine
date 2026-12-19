import unittest
from unittest.mock import patch

from valuewatch import history_us, sec


class HistoryUSTest(unittest.TestCase):
    def setUp(self):
        self.facts = {}
        self.download = patch.object(sec, "_download", return_value={
            "cik": 42, "facts": {"us-gaap": self.facts}})
        self.mock = self.download.start()
        self.addCleanup(self.download.stop)
        self.add(2023, "2024-02-01", 80)
        self.add(2024, "2025-02-07", 100)

    def add(self, year, filed, profit, shares=10):
        for tag, val, unit in [
            ("NetIncomeLoss", profit, "USD"), ("Revenues", 5 * profit, "USD"),
            ("NetCashProvidedByUsedInOperatingActivities", profit + 10, "USD"),
            ("PaymentsToAcquirePropertyPlantAndEquipment", 10, "USD"),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares"),
        ]:
            self.facts.setdefault(tag, {"units": {unit: []}})["units"][unit].append(
                dict(start=f"{year}-01-01", end=f"{year}-12-31", filed=filed,
                     form="10-K", val=val))

    def replay(self, dates, **kwargs):
        return history_us.history({"param": "42"}, [(d, 80) for d in dates],
                                  kwargs.get("splits", []), "research@example.org")

    def test_filing_lag_and_restatement(self):
        self.add(2024, "2025-02-11", 125)
        days = ["2025-02-07", "2025-02-10", "2025-02-11", "2025-02-12"]
        pe, reports = self.replay(days)
        self.assertEqual([v for _, v in pe], [None, 8, 8, 6.4])
        self.assertNotIn(days[2], reports)
        self.assertEqual(reports[days[1]], dict(report_date="2024-12-31", period="TTM",
            revenue_growth=0.25, profit_growth=0.25, fcf=100, previous_fcf=80))
        self.assertEqual(reports[days[3]]["fcf"], 125)

    def test_known_split_and_unexplained_jump(self):
        self.add(2024, "2025-02-14", 100, 40)
        days = ["2025-02-10", "2025-02-12", "2025-02-18", "2025-06-30"]
        pe, _ = self.replay(days, splits=[("2025-02-12", 4)])
        self.assertEqual([v for _, v in pe], [32, 32, 32, None])
        pe, _ = self.replay(days)
        self.assertEqual([v for _, v in pe], [8, 8, None, None])

    def test_no_contact_or_bad_split(self):
        self.assertEqual(history_us.history({"param": "42"}, [("2025-02-10", 80)], [], ""), ([], {}))
        self.assertEqual(self.replay(["2025-02-10"], splits=[("2025-02-08", 0)]), ([], {}))
        self.mock.assert_not_called()
