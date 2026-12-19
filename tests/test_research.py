"""Offline fixtures for the historical experiment, including boundary conditions."""

import io
import json
import unittest
from datetime import date, timedelta
from unittest.mock import patch

from valuewatch.research import episodes, history, percentiles, summary, table


def prices(*closes):
    day = date(2019, 1, 1)
    return [((day + timedelta(days=i)).isoformat(), price) for i, price in enumerate(closes)]


class ResearchTests(unittest.TestCase):
    def test_next_close_and_worst_loss_not_peak_to_trough(self):
        data = prices(100, 95, 80, 75, 100, 60, 90, 20)
        event = episodes(data, {}, lookback=3, horizon=3)[0]
        self.assertEqual(event['signal'], data[2][0])
        self.assertEqual(event['entry'], data[3][0])
        self.assertAlmostEqual(event['net'], 0.2)
        self.assertAlmostEqual(event['worst'], -0.2)

    def test_partial_rebound_does_not_reset_but_new_high_does(self):
        data = prices(100, 99, 98, 80, 79, 81, 79, 101, 80, 80)
        events = episodes(data, {}, lookback=4, horizon=1)
        self.assertEqual([e['signal'] for e in events], [data[3][0], data[8][0]])

    def test_threshold_uses_rolling_high_even_during_long_decline(self):
        data = prices(100, 95, 80, 70, 60, 56, 54)
        events = episodes(data, {}, lookback=3, horizon=1)
        self.assertEqual([e['rule'] for e in events], ['20%'])

    def test_first_crossing_per_rule_allows_large_gap(self):
        data = prices(100, 95, 60, 61, 60, 59)
        events = episodes(data, {}, lookback=3, horizon=1)
        self.assertEqual([e['rule'] for e in events], ['20%', '30%', '40%'])

    def test_crossing_split_and_unfinished_not_in_completed_samples(self):
        data = prices(100, 100, 80, 75, 72, 101, 80)
        events = episodes(data, {}, split=data[4][0], lookback=3, horizon=1)
        self.assertEqual([e['sample'] for e in events], ['跨区间', '待满期'])
        self.assertIsNone(events[-1]['net'])
        self.assertIsNone(events[-1]['entry'])
        self.assertEqual(summary(events, '20%', '早期'), '0 轮')
        self.assertEqual(summary(events, '20%', '验证'), '0 轮')
        self.assertEqual(episodes(data, {}, split=data[2][0], lookback=3, horizon=1)[0]['sample'],
                         '验证')

    def test_percentile_cannot_see_the_future_or_use_missing_pe(self):
        data = prices(100, 100, 100, 80, 79, 78, 77)
        pe = dict(zip((d for d, _ in data), [15, 14, 13, 12, 10, None, 1]))
        self.assertEqual(list(percentiles(data, pe, 5))[:6],
                         [None, None, None, None, 0.2, None])
        for path in [data[:5], data]:
            events = episodes(path, pe, lookback=3, horizon=1, minimum_pe=5)
            self.assertEqual([(e['rule'], e['signal']) for e in events],
                             [('20%', data[3][0]), ('20% 且低估', data[4][0])])

    def test_window_expires_and_invalid_pe_does_not_count(self):
        observations = {'2005-01-01': 18, '2016-02-01': 13, '2016-02-02': 0,
                        '2016-02-03': -3, '2016-02-04': float('nan'), '2016-02-05': 13}
        self.assertEqual(list(percentiles(list(observations.items()), observations, 2)),
                         [None] * 5 + [1.0])

    @patch('valuewatch.research.urlopen')
    def test_reject_yahoo_silent_resampling(self, urlopen):
        body = {'chart': {'result': [{'meta': {'symbol': '^NDX', 'dataGranularity': '3mo'}}]}}
        urlopen.return_value = io.StringIO(json.dumps(body))
        with self.assertRaises(ValueError):
            history('^NDX', date(2021, 1, 1))

    def test_short_or_duplicate_history_rejected(self):
        for data in [prices(100, 110), [('2021-01-01', 100)] * 600]:
            with self.assertRaises(ValueError):
                table('^NDX', data, {}, '2020-01-01', False, date(2021, 1, 1))


if __name__ == '__main__':
    unittest.main()
