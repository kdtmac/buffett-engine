import json
import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from valuewatch import data, strategy, mail, __main__ as app

DAY = date(2026,12,19)
CFG, ASSETS = data.settings()
BY_ID = {a["symbol"]:a for a in ASSETS}


def quote(dd=40, rank=5):
    prices = [((DAY-timedelta(days=252-i)).isoformat(), 100-dd*i/251) for i in range(252)]
    return dict(prices=prices, pe=10, pe_asof=prices[-1][0], pe_percentile=rank,
                pe_years=10, revenue_growth=.03, profit_growth=.01, fcf=110, previous_fcf=100,
                report_date="2026-09-30", period="TTM")


def run(d, s="0700.HK"):
    return strategy.assess(BY_ID[s], d, DAY, CFG)


class Rules(unittest.TestCase):
    def test_joint_boundaries(self):
        for dd, pct, expected in [(40,5,3),(39,1,2),(20,20,1),(20,21,0),(50,11,1),(19,0,0)]:
            self.assertEqual(run(quote(dd,pct))["stage"], expected)

    def test_history_window_and_short_series(self):
        d = quote()
        d["pe_percentile"] = None
        d["pe_history"] = [((DAY-timedelta(days=13*i)).isoformat(), 10 if i < 282 else 2) for i in range(633)]
        self.assertEqual(run(d)["percentile"], 100)
        d["pe_history"] = d["pe_history"][:80]
        self.assertEqual(run(d)["status"], "missing")
        self.assertEqual(run(dict(quote(), pe_years=4))["stage"], 1)

    def test_block(self):
        for key, val in (("profit_growth",-.15), ("revenue_growth",-.05), ("previous_fcf", None),
                         ("fcf",70), ("report_date",None), ("cashflow_warning","经营现金流同比-33%")):
            self.assertEqual(run(dict(quote(), **{key:val}))["status"],"blocked")
        self.assertEqual(run(dict(quote(),fcf=90))["stage"],1)
        self.assertEqual(run(dict(quote(),pe_asof="2026-12-11"))["stage"],1)

    def test_stale_and_spikes(self):
        d = quote()
        for value in (0,-1,None):
            self.assertEqual(run(dict(d,pe=value))["status"],"missing")
        self.assertEqual(run(dict(d,pe_asof="2026-10-10"))["status"],"missing")
        d["prices"][50]=(d["prices"][50][0],500)
        self.assertEqual(run(d)["status"],"missing")
        self.assertEqual(run(dict(d,prices=[]))["status"],"missing")

    def test_rates(self):
        rates = [((DAY-timedelta(days=i)).isoformat(), 4 if i else 5) for i in range(1200,-1,-1)]
        self.assertEqual(run({"rates":rates, "prices":quote()["prices"]},"TLT")["stage"], 3)
        self.assertEqual(run(quote(),"TLT")["stage"], 0)
        self.assertEqual(run(quote(),"GLD")["stage"], 0)

    def test_caps_and_same_day(self):
        inputs = [(a,quote()) for a in ASSETS if a["kind"] in ("stock","index")]
        rows, snap = strategy.scan(inputs,DAY,CFG,{})
        self.assertLessEqual(sum(r["target"] for r in rows), CFG["total_cap"])
        self.assertLessEqual(sum(bool(r["target"]) for r in rows), CFG["max_names"])
        for group in {r["group"] for r in rows}:
            self.assertLessEqual(sum(r["target"] for r in rows if r["group"]==group),CFG["group_cap"])
        rows2, snap2 = strategy.scan(inputs,DAY,CFG,snap)
        self.assertEqual(snap2,snap)
        self.assertTrue(all(r["change"]=="延续" for r in rows2 if r["target"]))
        self.assertNotIn("warnings",json.dumps(snap))
        self.assertNotIn("hold",json.dumps(snap))


class Delivery(unittest.TestCase):
    def setUp(self):
        self.rows, self.snap = strategy.scan([(BY_ID["0700.HK"],quote())],DAY,CFG,{})
        self.bundle = dict(date=str(DAY),time="08:17",cfg=CFG,rows=self.rows,fund=["2026-09-30",{"0700.HK":30}])

    def test_overlap_and_missing_fund(self):
        raw = json.dumps({"asof":str(DAY),"weights":{"0700.HK":1,"513050":5}})
        _, text, _ = mail.render(self.bundle,raw)
        self.assertIn("最多补0.50个百分点",text)
        self.bundle["fund"]=["",{}]
        self.assertIn("基金重叠不明",mail.render(self.bundle,raw)[1])
        for raw in ("bad", '{"asof":"2020-01-01","weights":{}}', '{"asof":"2026-12-19","weights":{"BAD":1}}'):
            self.assertIn("持仓待核",mail.render(self.bundle,raw)[1])

    def test_html_escaping(self):
        self.rows[0]["name"]="<script>"
        self.assertNotIn("<script>",mail.render(self.bundle)[2])

    @patch.dict(os.environ,{"MAIL_TO":"test@qq.com","SMTP_USER":"sender@example.org","SMTP_PASS":"dummy",
                            "SMTP_HOST":"smtp.example.org","SMTP_PORT":"465"})
    @patch("valuewatch.mail.smtplib.SMTP_SSL")
    def test_qq_only(self, smtp):
        send = smtp.return_value.__enter__.return_value.send_message
        send.return_value={}
        mail.send(mail.render(self.bundle))
        self.assertEqual(send.call_args.kwargs["to_addrs"],["test@qq.com"])
        for addr in ("test@gmail.com","a@qq.com,b@qq.com","a@qq.com\nbcc:x@example.org"):
            os.environ["MAIL_TO"]=addr
            with self.assertRaises(ValueError):
                mail.send(mail.render(self.bundle))
        self.assertEqual(send.call_count,1)

    @patch("valuewatch.__main__.mail.send")
    def test_repeated_delivery(self, send):
        with tempfile.TemporaryDirectory() as folder:
            self.bundle["date"]=app.datetime.now(data.SH).date().isoformat()
            app.write_json(Path(folder)/"report.json",self.bundle)
            with patch("sys.argv",["valuewatch","--deliver",folder]), patch("builtins.print"):
                self.assertEqual(app.main(),0)
                self.assertEqual(app.main(),0)
                self.assertEqual(send.call_count,1)


class SingleMailbox(unittest.TestCase):
    @patch.dict(os.environ, {"QQ_MAIL":"test@qq.com\r\nmockpass\n", "SMTP_HOST":"wrong.example"}, clear=True)
    def test_fixed_endpoint(self):
        self.assertEqual(mail.credentials(), ("smtp.qq.com",465,"test@qq.com","mockpass","test@qq.com"))

    @patch.dict(os.environ, {}, clear=True)
    def test_invalid_credentials(self):
        with self.assertRaises(mail.MissingMailSettings):
            mail.credentials()
        for v in ("missing-second-line","someone@example.org\npassword","a@qq.com\nkey\nextra"):
            os.environ["QQ_MAIL"] = v
            with self.assertRaises(ValueError):
                mail.credentials()

class TransportSecurity(unittest.TestCase):
    @patch.dict(os.environ, {"SMTP_PORT":"587","SMTP_HOST":"smtp.example.org","SMTP_USER":"test@example.org",
                             "SMTP_PASS":"dummy","MAIL_TO":"test@qq.com"},clear=True)
    @patch("valuewatch.mail.smtplib.SMTP")
    def test_starttls_before_login(self, smtp):
        channel = smtp.return_value.__enter__.return_value
        channel.send_message.return_value = {}
        mail.send(("subject", "text", "<p>body</p>"))
        self.assertEqual([c[0] for c in channel.method_calls],["starttls","login","send_message"])

    @patch.dict(os.environ, {"SMTP_PORT":"587","SMTP_HOST":"smtp.example.org","SMTP_USER":"test@example.org",
                             "SMTP_PASS":"dummy","MAIL_TO":"test@qq.com"},clear=True)
    @patch("valuewatch.mail.smtplib.SMTP")
    def test_no_login_if_tls_fails(self, smtp):
        channel = smtp.return_value.__enter__.return_value
        channel.starttls.side_effect = OSError("TLS unavailable")
        with self.assertRaises(OSError):
            mail.send(("subject", "text", "<p>body</p>"))
        channel.login.assert_not_called()
        channel.send_message.assert_not_called()
