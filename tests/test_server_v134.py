#!/usr/bin/env python3
"""Tests for my2d-server v1.3.4 (3D back to GLO-primary) + regressions.

Run:  python3 tests/test_server_v134.py
Stdlib only. Imports server/server.py by file path; network functions
are monkeypatched, so no real HTTP is ever made (the live portal check
was done by hand on Dec 1: kapook returned 272375, sanook's GET fails
from this VM, thairath's page shape changed to an embedded JSON blob
— the parser fix below covers the new shape).

Dec 1 evidence (pm2 log, grep "3D:"): SetLive /threed-result-latest
NEVER delivered — polls 15:36-15:57 all answered "2026-11-16 already
stored (phase ?)" (old draw, no phase field), while GLO won at
16:00:08 ("fast portal first prize 272375", last2 pending) and the
GLO POST confirmed it at 16:15:20. v1.3's SetLive-primary flip is
what made 3D ~40 min late; GLO-primary (fast-poll from 14:30) would
have caught it ~15:17-15:18.
"""

import importlib.util
import os
import tempfile
import time
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v134", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


# --- Canned fast-portal pages (Dec 1 2026 draw, first prize 272375) ---

THAIRATH_JSON_HTML = """<html><head><title>lottery</title></head><body>
<p>งวดประจำวันที่ 1 ธันวาคม 2569</p>
<script>window.__DATA__={"prizes":{"1":{"info":[1,6000000],"data":["272375"]},
"2":{"info":[5,200000],"data":["937302"]}}};</script>
</body></html>"""

THAIRATH_OLD_HTML = """<html><body>
<p>งวดประจำวันที่ 1 ธันวาคม 2569</p>
<div>รางวัลที่ 1 รางวัลละ 6,000,000 บาท 272375</div>
</body></html>"""

KAPOOK_HTML = """<html><body>
<p>วันที่ 1 ธันวาคม 2569</p>
<h4>รางวัลที่ 1</h4><strong>272375</strong>
</body></html>"""

SANOOK_HTML = """<html><body>
<span class="lotto__number--first">272375</span>
</body></html>"""


class FastPortalParsingTests(unittest.TestCase):
    def setUp(self):
        self._orig_get = srv.http_get_text

    def tearDown(self):
        srv.http_get_text = self._orig_get

    def _serve(self, html_by_host):
        def _fake(url, timeout=10):
            for host, html in html_by_host.items():
                if host in url:
                    return html
            return None
        srv.http_get_text = _fake

    def test_thairath_new_json_blob_shape(self):
        self._serve({"thairath.co.th": THAIRATH_JSON_HTML})
        self.assertEqual(srv.fetch_from_thairath("01", "12", "2026"),
                         "272375")

    def test_thairath_old_text_shape_still_works(self):
        self._serve({"thairath.co.th": THAIRATH_OLD_HTML})
        self.assertEqual(srv.fetch_from_thairath("01", "12", "2026"),
                         "272375")

    def test_thairath_wrong_date_returns_none(self):
        self._serve({"thairath.co.th": THAIRATH_JSON_HTML})
        self.assertIsNone(srv.fetch_from_thairath("16", "12", "2026"))

    def test_kapook_shape(self):
        self._serve({"lottery.kapook.com": KAPOOK_HTML})
        self.assertEqual(srv.fetch_from_kapook("01", "12", "2026"),
                         "272375")

    def test_sanook_shape(self):
        self._serve({"sanook.com": SANOOK_HTML})
        self.assertEqual(srv.fetch_from_sanook("01", "12", "2026"),
                         "272375")


def _glo_post_result(first="272375", last2="75"):
    return ({"drawDateKey": "2026-12-01", "displayDate": "01/12/2026",
             "firstPrize": first, "last3": first[-3:], "last2": last2},
            "raw")


class GloPrimarySchedulerTests(unittest.TestCase):
    """The v1.3.4 scheduler: GLO fast-polls from 14:30, SetLive only
    from 16:00 while GLO has nothing. fetch_and_freeze runs for real
    against mocked portal/POST functions."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_path = os.path.join(self.tmp, "state.json")
        self._orig = {}
        for name in ("now_yangon", "fetch_live_set_index",
                     "fetch_set_or_th_direct", "fetch_setlive",
                     "fetch_setlive_3d", "fetch_setlive_prices",
                     "fetch_setlive_history", "fetch_fast_first_prize",
                     "fetch_glo_post_for_period"):
            self._orig[name] = getattr(srv, name)
        srv.fetch_set_or_th_direct = lambda url: None
        srv.fetch_live_set_index = lambda: ((1470.80, 4109.24), "settrade")
        srv.fetch_setlive = lambda key, timeout=10: ({"data": {}}, None, 200)
        srv.fetch_setlive_history = lambda key, timeout=10: (
            {"data": []}, None, 200)
        srv.fetch_setlive_prices = lambda key, timeout=10: (
            {"data": {"myanmar_gold": [{"code": "16peye", "buy": 7650000,
                                        "sell": 7700000}],
                      "currencies": [{"code": "USD", "buy": 5420,
                                      "sell": 5460}]}}, None, 200)
        # Default: drawing, no result yet (the Dec 1 SetLive answer).
        self.three_d_payload = {
            "result": 1, "data": {"draw_date": "2026-12-01",
                                  "first_prize_number": None,
                                  "threed_number": None,
                                  "schedule": {"phase": "drawing"}}}
        self.three_d_calls = []
        srv.fetch_setlive_3d = self._fake_3d
        # Default: portals empty, POST empty (nothing published yet).
        self.fast_calls = []
        self.fast_value = None
        self.post_calls = []
        self.post_value = (None, "first-prize field not found")
        srv.fetch_fast_first_prize = self._fake_fast
        srv.fetch_glo_post_for_period = self._fake_post

    def _fake_3d(self, key, timeout=10):
        self.three_d_calls.append(key)
        return (self.three_d_payload, None, 200)

    def _fake_fast(self, day, month, year):
        self.fast_calls.append((day, month, year))
        return self.fast_value

    def _fake_post(self, day, month, year, period_key):
        self.post_calls.append(period_key)
        return self.post_value

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        sched = srv.Scheduler(self.state_path, poll_seconds=30,
                              setlive_key=key)
        # Close the 15-min backfill cadence so only the draw-day arms
        # under test can call the portals.
        sched.last_glo_check = time.time()
        return sched

    def test_glo_arms_at_1430_not_before(self):
        sched = self._sched(dt(2026, 12, 1, 14, 29))
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 0)
        self.assertEqual(len(self.three_d_calls), 0)
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 30)
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 1)
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 31)
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 2)
        self.assertEqual(len(self.three_d_calls), 0)

    def test_fast_portal_result_stored(self):
        self.fast_value = "272375"
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.cycle()
        cached = sched.state["glo_cached"]
        self.assertEqual(cached["firstPrize"], "272375")
        self.assertEqual(cached["last3"], "375")
        self.assertIsNone(cached["last2"])  # pending POST confirmation
        self.assertEqual(sched.state["history3d"][0]["firstPrize"],
                         "272375")
        # Next cycle: stored — no more portal polls, no SetLive.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 36)
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 1)
        self.assertEqual(len(self.three_d_calls), 0)

    def test_fast_portal_absent_keeps_polling(self):
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.cycle()
        self.assertIsNone(sched.state["glo_cached"])
        self.assertEqual(len(self.fast_calls), 1)
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 36)
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 2)
        self.assertIsNone(sched.state["glo_cached"])

    def test_glo_confirmation_fills_last2(self):
        self.fast_value = "272375"
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.cycle()
        self.assertIsNone(sched.state["glo_cached"]["last2"])
        # 15 min later the POST confirms (Dec 1: 16:15:20).
        self.post_value = _glo_post_result()
        sched.last_glo_check = time.time() - 901
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 50)
        sched.cycle()
        self.assertEqual(sched.state["glo_cached"]["last2"], "75")
        self.assertEqual(sched.state["glo_cached"]["firstPrize"], "272375")

    def test_setlive_fallback_stores_when_glo_empty(self):
        self.three_d_payload = {
            "result": 1, "data": {"draw_date": "2026-12-01",
                                  "first_prize_number": "272375",
                                  "threed_number": "375",
                                  "schedule": {"phase": "done"}}}
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertGreaterEqual(len(self.fast_calls), 1)
        cached = sched.state["glo_cached"]
        self.assertEqual(cached["firstPrize"], "272375")
        self.assertEqual(cached["last3"], "375")
        self.assertEqual(cached.get("source"), "setlive")

    def test_already_stored_no_duplicate(self):
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.state["glo_cached"] = {
            "drawDateKey": "2026-12-01", "displayDate": "01/12/2026",
            "firstPrize": "272375", "last3": "375", "last2": "75"}
        sched.state["history3d"] = [
            {"date": "2026-12-01", "firstPrize": "272375", "last3": "375"}]
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 0)
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertEqual(len(sched.state["history3d"]), 1)

    def test_non_draw_day_no_polling_when_result_present(self):
        sched = self._sched(dt(2026, 12, 2, 9, 0))
        sched.state["glo_cached"] = {
            "drawDateKey": "2026-12-01", "displayDate": "01/12/2026",
            "firstPrize": "272375", "last3": "375", "last2": "75"}
        sched.cycle()
        self.assertEqual(len(self.fast_calls), 0)
        self.assertEqual(len(self.three_d_calls), 0)

    def test_exhausted_flag_resets_each_draw_day(self):
        # Simulate Dec 1's leftover flag, then a fresh draw day.
        sched = self._sched(dt(2026, 12, 16, 10, 0))
        sched.setlive_3d_exhausted = True
        sched.cycle()
        self.assertFalse(sched.setlive_3d_exhausted)
        # 16:00 on Dec 16 with GLO still empty: the fallback line's
        # flag is set again and SetLive is polled.
        srv.now_yangon = lambda: dt(2026, 12, 16, 16, 5)
        sched.cycle()
        self.assertTrue(sched.setlive_3d_exhausted)
        self.assertEqual(len(self.three_d_calls), 1)

    def test_cap_bounds_fallback_not_glo(self):
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.setlive_3d_polls["2026-12-01"] = 20
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertGreaterEqual(len(self.fast_calls), 1)


if __name__ == "__main__":
    unittest.main()
