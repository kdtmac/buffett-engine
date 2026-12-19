import unittest
from datetime import date, timedelta

from valuewatch import data, long_cycles as study


def series(values):
    return [(str(date(2020, 1, 1) + timedelta(days=i)), px) for i, px in enumerate(values)]


class LongCycleTests(unittest.TestCase):
    def test_entry_at_next_close_and_peak_to_trough(self):
        p = series([80, 100, 150, 90, 120])
        outcome = study.outcomes(p, 0, 3, "2023-01-01")
        self.assertEqual(outcome["exit"], p[-1][0])
        self.assertAlmostEqual(outcome["ret"], .20)
        self.assertAlmostEqual(outcome["mdd"], -.40)
        self.assertEqual(outcome["period"], "early")
        self.assertEqual(study.outcomes(p, 0, 3, p[-1][0])["period"], "cross")
        self.assertEqual(study.outcomes(p, 0, 3, p[0][0])["period"], "later")
        self.assertIsNone(study.outcomes(p, 0, 4, p[-1][0])["ret"])

    def test_independent_edges_cooldown_and_missing_quotes(self):
        p = series([100] * 510)
        def marks(i):
            # A second brief hit is ignored. A sustained hit does not retrigger at expiry.
            base = i in (0, 2, 252)
            deep = i >= 2 and i != 254
            return dict(base=base, long=False, deep=deep, union=base or deep)
        obs = [(d, marks(i)) for i, (d, x) in enumerate(p) if not 246 <= i <= 249]
        rows = list(study.events("x", p, obs))
        self.assertEqual([r["close"] for r in rows if r["rule"] == "base"], [p[0][0], p[252][0]])
        self.assertEqual([r["close"] for r in rows if r["rule"] == "deep"], [p[2][0], p[255][0]])
        union = [r for r in rows if r["rule"] == "union"]
        self.assertEqual([r["close"] for r in union], [p[0][0], p[255][0]])
        self.assertEqual(union[0]["entry"], p[1][0])
        self.assertEqual(union[0]["exit252"], p[253][0])

    def test_pending_excluded_and_splits_not_pooled_silently(self):
        p = series([100] * 260)
        hits = [(p[0][0], dict(base=True, long=False, deep=False, union=True))]
        done, pending = [next(study.events("x", q, hits, p[200][0])) for q in (p, p[:253])]
        stats = study.summarize([done, pending], 252)
        self.assertEqual(stats["cross"]["count"], 1)
        self.assertEqual(stats["pending"], {"count": 1})
        self.assertEqual(stats["all_complete"]["count"], 1)
        self.assertEqual(study.summarize([done, pending], 126)["early"]["count"], 2)

    def test_asof_features_unchanged_by_future_high_or_valuation(self):
        cfg, assets = data.settings()
        asset = next(a for a in assets if a["symbol"] == "000300.SS")
        p = series([170] * 399 + [130] + [100] * 860)
        pe = series([20] * 1259 + [10])
        end = str(date.fromisoformat(p[-1][0]) + study.DAY)
        def obs(prices, ratios):
            item = dict(asset=asset, prices=prices, pe_history=ratios)
            return list(study.observe(item, cfg, p[-1][0], end))
        result = obs(p, pe)
        self.assertEqual(result, obs(p + [(end, 400)], pe + [(end, 1)]))
        flags = result[0][1]
        self.assertFalse(flags["base"])
        self.assertTrue(flags["long"] and flags["deep"] and flags["union"])

    def test_reject_duplicate_missing_and_nonpositive_closes(self):
        p = series([100]*30)
        for prices in (p+p[-1:], p[:1]+p[-1:], series([1, 0, 2])):
            with self.assertRaises(ValueError):
                list(study.events("x", prices, []))
