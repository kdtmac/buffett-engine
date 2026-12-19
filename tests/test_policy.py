"""Point-in-time fixtures for the China policy watch. Never access a live feed."""
import unittest
from datetime import date
from unittest.mock import patch

from valuewatch import policy

DAY = date(2027, 1, 22)
CUT = "中国人民银行决定下调金融机构存款准备金率"
LPR = [("2027-01-20", 3.0, 3.40), ("2026-12-21", 3.0, 3.5)]


def article(stamp, title=CUT):
    return (f'<a href="/goutongjiaoliu/113456/113469/12345/index.html">{title}</a>'
            f'<span class="date">{stamp}</span>')


def table(rows):
    return "".join(f"<tr><td>{d}</td><td>{x}</td><td>{y}</td></tr>" for d, x, y in rows)


class PolicyWatch(unittest.TestCase):
    def test_reviewed_history_no_924_leak_or_persistent_confirmation(self):
        events = policy.history()
        self.assertIsNone(policy.recent(events, date(2024, 9, 24)))
        package = policy.recent(events, date(2024, 9, 25))
        self.assertEqual(package["published"], "2024-09-24")
        self.assertIn("互换便利", package["title"])
        self.assertEqual(policy.recent([package], date(2024, 10, 24)), package)
        self.assertIsNone(policy.recent([package], date(2024, 10, 25)))
        self.assertEqual(policy.recent(events[::-1], date(2024, 10, 22))["published"], "2024-10-21")

    def test_invalid_incomplete_and_stale_lpr(self):
        for rows in (LPR[:1], [LPR[0], ("2026-11-20", 3, 3.5)],
                     [("2027-01-20", 2, 3.5)] + LPR,
                     [("2027-01-20", True, 3.5), LPR[1]],
                     [("2027-01-20", 3.2, 2.5), LPR[1]],
                     [("2026-12-21", 3.0, 3.4), ("2026-11-20", 3, 3.5)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                policy._latest_cut(rows, DAY, policy.CFETS)

    def test_no_cut_same_day_future_unchanged_or_mixed(self):
        for newest in ((3, 3.5), (3.05, 3.4), (3.1, 3.6)):
            rows = [("2027-01-23", 2.8, 3.2), ("2027-01-22", 2.9, 3.3),
                    ("2027-01-20", *newest), LPR[1]]
            self.assertIsNone(policy._latest_cut(rows, DAY, policy.CFETS))

    @patch("valuewatch.china._read")
    def test_official_feeds_and_most_recent_only(self, read):
        read.side_effect = [table(LPR[::-1]), '<a href="other">Other</a>' +
                            article("2027-01-21", "中国人民银行决定于2027年2月5日降低金融机构存款准备金率")]
        events, warning = policy.live(DAY)
        self.assertFalse(warning)
        self.assertIn("五年期以上 LPR 降至 3.40%", events[-2]["title"])
        self.assertEqual(policy.recent(events, DAY)["published"], "2027-01-21")

    @patch("valuewatch.china._read")
    def test_not_a_broad_cut_or_not_yet_public(self, read):
        read.return_value = (article("2027-01-23") + article("2027-01-22") +
                             article("2027-01-21", CUT.replace("存款", "外汇存款")) +
                             article("2027-01-21", CUT.replace("金融", "部分金融")) +
                             article("2027-01-21", CUT + "答记者问") + article("2026-12-20"))
        self.assertIsNone(policy._rrr_cut(DAY))
        for raw in (article("2026-12-30"), article("2027-01-21").replace("/goutong", "https://bad.test/goutong"),
                    "<html>unavailable</html>"):
            read.return_value = raw
            with self.assertRaises(ValueError):
                policy._rrr_cut(DAY)

    @patch("valuewatch.china._read")
    def test_fallback_and_deduplication(self, read):
        rows = [dict(TRADE_DATE=d + " 00:00:00", LPR1Y=x, LPR5Y=y) for d, x, y in LPR]
        read.side_effect = ["", {"result": {"data": rows}}, article("2027-01-20")]
        events, warning = policy.live(DAY)
        self.assertFalse(warning)
        self.assertEqual(events[-1]["source"], policy.EASTMONEY)
        self.assertEqual(len([e for e in events if e["published"] == "2027-01-20"]), 1)

    @patch("valuewatch.china._read", side_effect=OSError("offline"))
    def test_outage_never_invents_or_leaks_confirmation(self, read):
        events, warning = policy.live(date(2024, 9, 24))
        self.assertTrue(warning)
        self.assertTrue(all(e["published"] < "2024-09-24" for e in events))
        self.assertIsNone(policy.recent(events, date(2024, 9, 24)))
        events, _ = policy.live(date(2024, 9, 25))
        self.assertEqual(events[-1]["published"], "2024-09-24")

    @patch("valuewatch.china._read")
    def test_explicit_stock_support_not_commentary(self,read):
        title = "中国人民银行决定创设证券、基金、保险公司互换便利"
        read.return_value = (article("2027-01-20",title)+article("2027-01-21",title+"答记者问"))
        cut = policy._rrr_cut(DAY)
        self.assertEqual((cut["feed"],cut["published"]),("equity","2027-01-20"))
