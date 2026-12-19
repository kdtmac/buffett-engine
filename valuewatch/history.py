"""Publish only public market snapshots. No portfolio, mail or account fields."""
from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

REPO = "kdtmac/buffett-engine"
BRANCH = "valuewatch-history"
REF = "refs/heads/" + BRANCH
API = "https://api.github.com/repos/" + REPO


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _api(path, method="GET", body=None):
    token = os.environ.get("GITHUB_TOKEN", "")
    if not token or os.environ.get("GITHUB_REPOSITORY", "").lower() != REPO:
        raise ValueError("Missing repository access")
    request = Request(API + path, method=method, headers={
        "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2026-03-10",
        "User-Agent": "ValueWatch-History",
    }, data=None if body is None else json.dumps(body).encode())
    try:
        with build_opener(_NoRedirect()).open(request, timeout=15) as response:
            return json.load(response)
    except HTTPError as exc:
        if method == "GET" and exc.code == 404:
            return None
        raise


def _day(value):
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Use YYYY-MM-DD")
    return day


def public(data):
    """Rebuild the entire payload from scalar allow-lists before any write."""
    day, version = _day(data["date"]), data["version"]
    if not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}", version):
        raise ValueError("Invalid version")
    if not isinstance(data["rows"], list):
        raise ValueError("Expected rows")
    rows, seen = [], set()
    for item in data["rows"]:
        symbol, asof, stage = item["symbol"], item["asof"], item["stage"]
        if not re.fullmatch(r"[A-Za-z0-9^][A-Za-z0-9^.=_-]{0,21}", symbol) or symbol in seen:
            raise ValueError("Invalid or repeated symbol")
        seen.add(symbol)
        if asof is not None and _day(asof) > day:
            raise ValueError("Future quote")
        if type(stage) is not int or not 0 <= stage <= 3:
            raise ValueError("Invalid stage")
        row = {"symbol": symbol, "asof": asof, "stage": stage}
        if "early" in item:
            bits = item["early"]
            if type(bits) is not int or not 0 <= bits <= 7:
                raise ValueError("Invalid early warning flags")
            row["early"] = bits
            for key in ("dd3", "dd5"):
                value = item.get(key)
                if value is not None and (type(value) not in (int, float) or not 0 <= value <= 100):
                    raise ValueError("Invalid long-term drawdown")
                row[key] = value
        for key in ("close", "dd", "pe", "percentile", "yield_pct", "target", "peak"):
            val = item[key]
            if val is not None and (type(val) not in (float, int) or not math.isfinite(val)):
                raise ValueError("Expected finite number")
            row[key] = val
            if val is not None and key != "yield_pct" and val < 0:
                raise ValueError("Negative public metric")
        if row["target"] is None or any((row[k] or 0) > 100 for k in ("target", "dd", "percentile")):
            raise ValueError("Expected percentage points")
        rows.append(row)
    result = {"date": day.isoformat(), "version": version, "rows": rows}
    if "policy_feed" in data:
        stamp = _day(data["policy_date"])
        if data["policy_feed"] not in ("rrr", "equity", "lpr", "backup") or not 1 <= (day-stamp).days <= 30:
            raise ValueError("Invalid policy observation")
        result.update(policy_feed=data["policy_feed"], policy_date=stamp.isoformat())
    return result


def _path(day, pending=False):
    folder = "observations" if pending else "snapshots"
    return f"/contents/{folder}/{day:%Y/%m/%d}.json"


def _read(day, pending=False):
    entry = _api(_path(day, pending) + "?ref=" + BRANCH)
    if entry is None:
        return None
    if entry["type"] != "file" or entry["encoding"] != "base64":
        raise ValueError("Invalid history file")
    data = public(json.loads(base64.b64decode(entry["content"])))
    if data["date"] != day.isoformat():
        raise ValueError("Wrong date")
    return data


def previous(today=None):
    today = today or datetime.now(ZoneInfo("Asia/Shanghai")).date()
    try:
        return _read(today) or _read(today - timedelta(days=1)) or {}
    except Exception as exc:
        print(f"::warning::读取日报历史失败（{type(exc).__name__}），无法对比历史信号")
        return {}


def publish(data, pending=False):
    """Write daily public signals. Older observations remain readable for review."""
    snapshot = public(data)
    day = _day(snapshot["date"])
    sha = os.environ.get("GITHUB_SHA", "")
    if os.environ.get("GITHUB_REF") != "refs/heads/main" or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("Expected main and a commit hash")
    branch = _api("/git/ref/heads/" + BRANCH)
    if branch is None:
        branch = _api("/git/refs", "POST", {"ref": REF, "sha": sha})
    if branch["ref"] != REF:
        raise ValueError("Unexpected history ref")
    if _read(day, pending):
        return
    payload = json.dumps(snapshot, separators=(",", ":"), allow_nan=False) + "\n"
    # No existing file SHA: a racing writer cannot silently overwrite history.
    _api(_path(day, pending), "PUT", {
        "branch": BRANCH, "message": "Market snapshot " + day.isoformat(),
        "content": base64.b64encode(payload.encode()).decode(),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("previous", "publish", "observe"))
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "previous":
            args.file.write_text(json.dumps(previous()), encoding="utf-8")
        else:
            publish(json.loads(args.file.read_text(encoding="utf-8")), pending=args.operation == "observe")
    except Exception as exc:
        print(f"::error::日报历史操作失败（{type(exc).__name__}）")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
