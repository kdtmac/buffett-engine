import unittest
from datetime import date, datetime, timedelta, timezone
from unittest.mock import patch

from valuewatch.history_quotes import _parse, fetch


def ts(day, hour=1):
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc, hour=hour).timestamp())


def fixture(symbol='NVDA', currency='USD', zone='America/New_York'):
    return {
        "meta": {"symbol": symbol, "currency": currency, "dataGranularity": "1d",
                 "exchangeTimezoneName": zone},
        "timestamp": [ts('2024-10-14', 14), ts('2024-10-15', 14)],
        "indicators": {"quote": [{"close": [100, 101]}],
                       "adjclose": [{"adjclose": [98.7, 101]}]},
    }


END = date(2024, 10, 15)


class DailyHistoryTests(unittest.TestCase):
    def test_alibaba_ex_date_uses_hkd_cash_once_and_preserves_later_returns(self):
        raw = fixture('9988.HK', 'HKD', 'Asia/Hong_Kong')
        raw['timestamp'] = [ts('2026-06-09'), ts('2026-06-10'), ts('2026-06-11')]
        raw['indicators']['quote'][0]['close'] = [117.1, 116, 117]
        raw['indicators']['adjclose'][0]['adjclose'] = [115.9, 115, 117]
        result = _parse('9988.HK', raw, date(2026, 6, 11))
        before, ex, after = (p for _, p in result['adjusted'])
        self.assertAlmostEqual(ex / before, (116 + .13125 * 7.83612) / 117.1)
        self.assertEqual((ex, after), (115, 117))
        self.assertEqual(result['close'][0][1], 117.1)
        raw['indicators']['quote'][0]['close'][1] = None
        with self.assertRaisesRegex(ValueError, 'ex-date'):
            _parse('9988.HK', raw, date(2026, 6, 11))

    def test_split_metadata_does_not_adjust_prices_twice(self):
        raw = fixture()
        raw['events'] = {'splits': {'1': {'date': raw['timestamp'][1],
                                          'numerator': 10, 'denominator': 1}}}
        result = _parse('NVDA', raw, END)
        self.assertEqual(result['close'][0], ('2024-10-14', 100))
        self.assertEqual(result['adjusted'][0], ('2024-10-14', 98.7))
        self.assertEqual(result['splits'], [('2024-10-15', 10)])
        raw['events']['splits']['1']['denominator'] = 0
        with self.assertRaises(ValueError):
            _parse('NVDA', raw, END)

    def test_unverified_hk_etf_splits_fail_closed(self):
        raw = fixture('3033.HK', 'HKD', 'Asia/Hong_Kong')
        raw['events'] = {'splits': {'1': {'date': raw['timestamp'][1],
                                          'numerator': 10, 'denominator': 1}}}
        with self.assertRaises(ValueError):
            _parse('3033.HK', raw, END)

    def test_missing_final_etf_close_requires_dated_regular_market_price(self):
        raw = fixture('159338.SZ', 'CNY', 'Asia/Shanghai')
        raw['indicators']['quote'][0]['close'][-1] = None
        raw['indicators']['adjclose'][0]['adjclose'][-1] = None
        for day, hour in [('2024-10-14', 7), ('2024-10-15', 6)]:
            raw['meta'].update(regularMarketTime=ts(day, hour), regularMarketPrice=1.02)
            # Oct 14 predates listing. Intraday and stale values are never substituted.
            self.assertEqual(_parse('159338.SZ', raw, END)['close'], [])
        raw['meta']['regularMarketTime'] = ts('2024-10-15', 7)
        result = _parse('159338.SZ', raw, END)
        self.assertEqual(result['close'], [('2024-10-15', 1.02)])
        self.assertEqual(result['close'], result['adjusted'])

    def test_gaps_do_not_borrow_prices_or_dividends(self):
        raw = fixture()
        raw['indicators']['adjclose'][0]['adjclose'][0] = None
        self.assertEqual(_parse('NVDA', raw, END)['close'], [('2024-10-15', 101)])
        self.assertEqual(_parse('NVDA', raw, END - timedelta(days=1))['adjusted'], [])

    def test_fx_uses_exchange_date_and_expected_currency(self):
        raw = fixture('HKDCNY=X', 'CNY', 'Europe/London')
        raw['timestamp'] = [ts('2024-10-13', 23), ts('2024-10-14', 23)]
        self.assertEqual(_parse('HKDCNY=X', raw, END)['close'][0][0], '2024-10-14')
        raw['meta']['currency'] = 'HKD'
        with self.assertRaises(ValueError):
            _parse('HKDCNY=X', raw, END)

    def test_resampled_misaligned_or_broken_series_rejected(self):
        for field, value in [('dataGranularity', '1mo'), ('symbol', 'ABC')]:
            raw = fixture()
            raw['meta'][field] = value
            with self.assertRaises(ValueError):
                _parse('NVDA', raw, END)
        for prices in [[100], [100, float('nan')], [100, 0], [100, 200]]:
            raw = fixture()
            raw['indicators']['quote'][0]['close'] = prices
            with self.assertRaises(ValueError):
                _parse('NVDA', raw, END)

    @patch('valuewatch.history_quotes.time.sleep')
    @patch('valuewatch.history_quotes.read', side_effect=OSError('unavailable'))
    def test_both_hosts_fail(self, read, _sleep):
        with self.assertRaisesRegex(ValueError, 'NVDA'):
            fetch('NVDA')
        self.assertEqual(read.call_count, 2)
        self.assertIn('events=splits', read.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
