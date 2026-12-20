"""Account-level checks for cash, date alignment, benchmark flows and exits."""

import unittest
from datetime import date, timedelta
from valuewatch import account as a, account_feeds, backtest, data, portfolio_study

CFG, _ = data.settings()
START, END = "2021-12-18", "2022-02-18"
ALL = [str(date.fromisoformat(START) + timedelta(days=i)) for i in range(63)]
DAYS = [d for d in ALL if date.fromisoformat(d).weekday() < 5]
BARS = {s: dict.fromkeys(DAYS, 100.0) for s in (a.QQQ, "VT", "IEF", "X", "Y")}


def signal(tier=3, s="X"):
    return dict(symbol=s, group="test", status="eligible", kind="index", stage=tier, dd=50, target=0)


class AccountTests(unittest.TestCase):
    def test_nontrading_start_and_next_close_only(self):
        book = {DAYS[0]: [signal()]}
        result = a.account(BARS, book, {}, CFG, START, END)
        self.assertEqual(result["curve"][START], 1)
        self.assertEqual(result["ledger"][0]["day"], DAYS[1])
        self.assertAlmostEqual(result["ledger"][0]["value"], 0.015)
        self.assertAlmostEqual(result["stats"]["ret"], -0.015 * 0.001)
        self.assertEqual(result["stats"]["open"], 1)
        self.assertAlmostEqual(sum(result["positions"][END].values()), 1)
        self.assertEqual(book[DAYS[0]][0]["status"], "eligible")

    def test_independent_original_engine_reconciliation_and_cooldown(self):
        signals = {d: [signal(), signal(2, "Y")] for d in DAYS}
        model = a.account(BARS, signals, {}, CFG, START, END)
        old = backtest.simulate(BARS, signals, CFG, START, END)
        self.assertEqual(len(model["ledger"]), 4)
        self.assertEqual(model["ledger"][2]["day"], DAYS[23])
        self.assertAlmostEqual(model["stats"]["ret"], old[0]["ret"])
        for d, v in old[1].items():
            self.assertAlmostEqual(model["curve"][d], v)

    def test_expired_order_not_filled(self):
        bars = {**BARS, "X": {DAYS[0]: 100, DAYS[10]: 101}}
        account = a.account(bars, {DAYS[0]: [signal()]}, {}, CFG, START, END)
        self.assertFalse(account["ledger"])

    def test_exit_is_after_observation_cooldown_applies(self):
        obs = {DAYS[21]: {"X": {"rank": 50}}}
        book = {d: [signal(1)] for d in DAYS}
        result = a.account(BARS, book, obs, CFG, START, END, exit_after=252)
        self.assertEqual(result["ledger"][1]["day"], DAYS[22])
        self.assertEqual(result["episodes"][0]["reason"], "normal")
        self.assertEqual(result["blocks"][DAYS[23], "X"], "cooldown")
        self.assertAlmostEqual(result["episodes"][0]["ret"], 0.999 / 1.001 - 1)
        self.assertAlmostEqual(sum(e["pnl"] for e in result["episodes"]), result["stats"]["ret"])

    def test_income_flows_do_not_manufacture_gain_or_drawdown(self):
        for result in [
            a.account(BARS, {}, {}, CFG, START, END, payroll=True, core=0.75, active=False, fee=0),
            a.fund(BARS, START, END, payroll=True, fee=0),
        ]:
            self.assertAlmostEqual(result["stats"]["annual"], 0)
            self.assertAlmostEqual(result["stats"]["mdd"], 0)
            self.assertAlmostEqual(result["curve"][DAYS[0]], 0.5)
            self.assertAlmostEqual(result["curve"][END], 1)

    def test_identical_dca_trades_different_opportunity_cost(self):
        q = {d: 100 if d < "2022-01-18" else 110 for d in DAYS}
        m = a.fund({a.QQQ: q}, START, END, payroll=True)
        f = a.fund({a.QQQ: q}, START, END, parts="all")
        self.assertAlmostEqual(m["stats"]["ret"], f["stats"]["ret"])
        self.assertGreater(m["stats"]["annual"], f["stats"]["annual"])
        self.assertEqual(f["stats"]["orders"], 2)
        self.assertAlmostEqual(f["stats"]["ret"], 1.05 / 1.001 - 1)

    def test_fund_and_core_at_100_match_and_no_duplication(self):
        with self.assertRaises(ValueError):
            a.account(BARS, {}, {}, CFG, START, END, core=0.75)
        f = a.fund(BARS, START, END)
        r = a.account(BARS, {}, {}, CFG, START, END, active=False, core=1)
        self.assertAlmostEqual(f["stats"]["ret"], r["stats"]["ret"])
        self.assertAlmostEqual(f["stats"]["ret"], 1 / 1.001 - 1)
        b = a.fund(BARS, START, END, "VT", balanced=True)
        self.assertAlmostEqual(b["stats"]["ret"], r["stats"]["ret"])

    def test_no_fundamental_sale_from_unknowns_or_stale_report(self):
        day = date(2022, 2, 1)
        bad = {"report_date": "2021-12-31", "profit_growth": -0.16}
        self.assertTrue(account_feeds.deterioration(bad, day))
        self.assertFalse(account_feeds.deterioration(dict(bad, report_date="2020-09-30"), day))
        self.assertFalse(account_feeds.deterioration({"report_date": "2021-12-31"}, day))
        self.assertEqual(a.sell_reason({"broken": True}, 1, "stock", 252), "fundamental")
        self.assertEqual(a.sell_reason({"rank": 60}, 19, "index", 252), "")
        self.assertEqual(a.sell_reason({"rank": 10}, 20, "bond", 252), "normal")
        self.assertEqual(a.sell_reason({}, 251, "stock", 252), "time")

    def test_drawdown_peak_trough_recovery_and_xirr(self):
        self.assertEqual(a.worst({"a": 1.2, "b": 0.9, "c": 1, "d": 1.3}), (-0.25, "a", "b", "d"))
        self.assertAlmostEqual(a.xirr({"2020-12-18": 1}, "2024-12-18", 1.1**4), 0.1)

    def test_exit_comparison_also_applies_roundtrip_cost(self):
        r = a.account(BARS, {DAYS[0]: [signal()]}, {}, CFG, START, END, exit_after=22)
        lot = next(portfolio_study.lots(r, BARS))
        self.assertAlmostEqual(lot["excess_pnl"], 0.0)
        self.assertEqual(lot["exit"], DAYS[23])

    def test_missing_disclosure_year_does_not_leak_in_baseline(self):
        from valuewatch import history_cn

        row = dict(
            REPORT_DATE="2021-06-30",
            NOTICE_DATE="2021-08-20",
            TOTALOPERATEREVETZ=1,
            PARENTNETPROFIT=10,
            PARENTNETPROFITTZ=5,
        )
        args = ([row], [], False, {}, date(2021, 9, 1))
        self.assertFalse(history_cn._replay(*args))
        self.assertEqual(list(history_cn._replay(*args, first_year=2019)), ["2021-08-21"])
