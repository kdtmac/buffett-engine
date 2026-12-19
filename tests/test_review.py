import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, timedelta
from pathlib import Path

from valuewatch.review import events, report, snapshots, stats


def stamp(i):
    return (date(2025, 1, 6) + timedelta(days=i)).isoformat()


def snap(i, price=100, target=1, *, ticker='ABC', ver='1.0', asof=None, rank=15):
    row = dict(symbol=ticker, stage=int(target > 0), target=target, close=price,
               percentile=rank, asof=stamp(i if asof is None else asof),
               pe=11, dd=22, peak=150, yield_pct=None)
    return dict(date=stamp(i), version=ver, rows=[row])


class ReviewTests(unittest.TestCase):
    def test_presented_once_and_later_prices_attributed_to_original_version(self):
        rows = [snap(0), snap(1, asof=0), snap(2, 110, ver='2.0'),
                snap(3, 132, 0, ver='2.0'), snap(4, 99, ver='2.0')]
        groups = events(rows)
        done, pending, broken, gain, worst = stats(groups['1.0', 'ABC'], 2)
        self.assertEqual((done, pending, broken), (1, 0, 0))
        self.assertAlmostEqual(gain, -.10)
        self.assertAlmostEqual(worst, -.25)
        self.assertEqual(stats(groups['2.0', 'ABC'], 1), (0, 1, 0, None, None))

    def test_unknown_zeros_and_duplicate_quote_do_not_reset(self):
        rows = [snap(0), snap(1, target=0, asof=0), snap(2, target=0, rank=None),
                snap(3), snap(4, None, 0), snap(5), snap(6, target=0, asof=0), snap(7)]
        group = events(rows)['1.0', 'ABC']
        self.assertEqual(len(group), 1)
        self.assertEqual(stats(group, 1)[:3], (1, 0, 0))
        self.assertEqual(stats(group, 21)[:3], (0, 0, 1))

    def test_truncated_or_missing_data_does_not_create_a_second_signal(self):
        for rows in ([snap(0), snap(2)], [snap(0), snap(1, ticker='XYZ'), snap(2)],
                     [snap(0), snap(1, 150), snap(2)], [snap(0), snap(1, 0), snap(2)],
                     [snap(0), snap(1, 102, asof=0)], [snap(0), snap(6, asof=0)]):
            self.assertEqual(stats(events(rows)['1.0', 'ABC'], 1)[:3], (0, 0, 1))

    def test_no_return_measured_before_snapshot_or_using_stale_signal(self):
        rows = [snap(2, asof=0), snap(3, 94, asof=1), snap(4, 110, asof=2), snap(5, 99)]
        self.assertAlmostEqual(stats(events(rows)['1.0', 'ABC'], 1)[3], -.1)
        self.assertFalse(events([snap(6, asof=0)]))

    def test_horizons_require_entry_plus_n_distinct_closes(self):
        rows = [snap(i) for i in range(254)]
        for n in (21, 63, 252):
            self.assertEqual(stats(events(rows[:n+1])['1.0', 'ABC'], n)[:3], (0, 1, 0))
            self.assertEqual(stats(events(rows[:n+2])['1.0', 'ABC'], n)[:3], (1, 0, 0))

    def test_confirmed_supersedes_pending_on_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sub, price in [("observations", 90), ("snapshots", 100)]:
                file = root/sub/'2025/01/06.json'
                file.parent.mkdir(parents=True)
                file.write_text(json.dumps(snap(0, price)))
            self.assertEqual([s["rows"][0]["close"] for s in snapshots(root)], [100])

    def test_offline_loading_validates_paths_and_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            file = base / '2025/01/06.json'
            file.parent.mkdir(parents=True)
            file.write_text(json.dumps(snap(0)))
            output = io.StringIO()
            with redirect_stdout(output):
                report(events(snapshots(base)))
            self.assertIn('| 1.0 | ABC | 252 | 0 | 1 | 0 |', output.getvalue())
            for bad in [snap(1), snap(0, asof=1), snap(0, float('nan'))]:
                file.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    list(snapshots(base))


if __name__ == '__main__':
    unittest.main()
