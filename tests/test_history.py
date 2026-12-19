"""Exercise all history operations against mocked responses, never a real repository."""
import base64
import json
import unittest
from datetime import date
from unittest.mock import call, patch

from valuewatch import history as h


def snapshot(day="2026-12-19"):
    return dict(date=day, version="1.0", rows=[
        dict(symbol="^NDX", asof="2026-12-18", stage=1, close=100,
             dd=25.6, pe=None, percentile=88.0, yield_pct=None, target=2.5, peak=134.4),
    ])


def response(day):
    content = base64.b64encode(json.dumps(snapshot(day)).encode()).decode()
    return dict(type="file", encoding="base64", content=content)


@patch.dict("os.environ", {"GITHUB_SHA": "f"*40, "GITHUB_REF": "refs/heads/main"}, clear=True)
@patch.object(h, "_api")
class HistoryTest(unittest.TestCase):
    def test_publication_discards_private_fields(self, api):
        api.side_effect = [None, {"ref": "refs/heads/valuewatch-history"}, None, {}]
        data = snapshot()
        data["portfolio"] = {"units": 100}
        data["rows"][0]["email"] = "private"
        h.publish(data)
        self.assertEqual(api.call_args_list[1],
                         call("/git/refs", "POST", {"ref": "refs/heads/valuewatch-history", "sha": "f"*40}))
        path, method, body = api.call_args.args
        self.assertEqual((path, method), ("/contents/snapshots/2026/12/19.json", "PUT"))
        self.assertEqual(body["branch"], "valuewatch-history")
        self.assertNotIn("sha", body)
        self.assertEqual(json.loads(base64.b64decode(body["content"])), snapshot())

    def test_today_is_preferred_and_never_overwritten(self, api):
        api.side_effect = [response("2026-12-19"), {"ref": h.REF}, response("2026-12-19")]
        self.assertEqual(h.previous(date(2026, 12, 19)), snapshot())
        h.publish(snapshot())
        self.assertEqual(api.call_count, 3)
        self.assertTrue(all(len(item.args) == 1 for item in api.call_args_list))

    def test_yesterday_and_missing(self, api):
        api.side_effect = [None, response("2026-12-18"), None, None]
        self.assertEqual(h.previous(date(2026, 12, 19)), snapshot("2026-12-18"))
        self.assertEqual(h.previous(date(2026, 12, 19)), {})

    def test_bad_history_is_not_trusted_or_logged(self, api):
        api.side_effect = OSError("private")
        with patch("builtins.print") as message:
            self.assertEqual(h.previous(date(2026, 12, 19)), {})
            self.assertNotIn("private", repr(message.call_args))

    def test_invalid_values_refuse_writes(self, api):
        for key, bad in (("symbol", "abc@x"), ("stage", True), ("asof", "2027-01-01"),
                         ("target", 1000), ("percentile", -1), ("pe", float("inf")),
                         ("dd", {"portfolio": 0.1}), ("peak", "private")):
            data = snapshot()
            data["rows"][0][key] = bad
            with self.assertRaises(ValueError):
                h.publish(data)
        with self.assertRaises(ValueError):
            h.publish(snapshot("../../main"))
        with patch.dict("os.environ", {"GITHUB_REF": "refs/heads/fork"}):
            with self.assertRaises(ValueError):
                h.publish(snapshot())
        api.assert_not_called()

class Pending(unittest.TestCase):
    @patch.dict("os.environ", {"GITHUB_SHA": "a"*40, "GITHUB_REF": "refs/heads/main"}, clear=True)
    @patch.object(h, "_api")
    def test_pending_does_not_block_retry(self, api):
        api.side_effect = [{"ref": h.REF}, None, {}, None, None]
        h.publish(snapshot(), pending=True)
        self.assertIn("observations/", api.call_args_list[2].args[0])
        self.assertEqual(h.previous(date(2026,12,19)), {})
