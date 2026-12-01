#!/usr/bin/env python3
"""Tests for my2d-server v1.3 (SetLive 3D primary + market prices) + v1.2 regressions.

Run:  python3 tests/test_server_v13.py
Stdlib only. Imports server/server.py by file path; network functions are
monkeypatched, so no real HTTP is ever made.
"""

import importlib.util
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v13", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


# The /threed-result-latest payload verified live from Outline-1 on
# Dec 1 13:30 (Free plan): latest stored draw 2026-11-16.
REAL_3D_PAYLOAD = {
    "result": 1, "message": "success",
    "data": {
        "draw_date": "2026-11-16",
        "first_prize_number": "645654",
        "threed_number": "654",
        "source": "glo",
        "has_full_prize_data": True,
        "pdf_url": "https://setlive-storage.myanmarnode.com/results/threed/pdf/2026/2026-11-16.pdf",
        "pdf_source_url": "https://api.glo.or.th/utility/file/download/efe8c80a",
        "pdf_archived_at": "2026-11-16T15:49:14+06:30",
        "youtube_url": "https://www.youtube.com/watch?v=IxqF2feWr64",
        "period": [43, 44],
        "schedule": {"next_draw_date": "2026-12-01", "phase": "done",
                     "result_by": "15:20"},
    },
}


def drawing_payload(draw_date="2026-12-01", phase="drawing"):
    return {"result": 1, "message": "success",
            "data": {"draw_date": draw_date,
                     "first_prize_number": None, "threed_number": None,
                     "schedule": {"next_draw_date": draw_date, "phase": phase}}}


class Setlive3DParsingTests(unittest.TestCase):
    def test_verified_real_shape(self):
        ext = srv.extract_setlive_3d(REAL_3D_PAYLOAD)
        self.assertEqual(ext["draw_date"], "2026-11-16")
        self.assertEqual(ext["first_prize"], "645654")
        self.assertEqual(ext["last3"], "654")
        self.assertEqual(ext["phase"], "done")
        self.assertEqual(ext["next_draw_date"], "2026-12-01")

    def test_phase_variants(self):
        for phase in ("upcoming", "drawing", "delayed", "done"):
            ext = srv.extract_setlive_3d(
                {"data": {"draw_date": "2026-12-01",
                          "first_prize_number": "123456",
                          "schedule": {"phase": phase}}})
            self.assertEqual(ext["phase"], phase)

    def test_unknown_phase_ignored(self):
        ext = srv.extract_setlive_3d(
            {"data": {"draw_date": "2026-12-01",
                      "first_prize_number": "123456",
                      "schedule": {"phase": "weird"}}})
        self.assertIsNone(ext["phase"])

    def test_missing_schedule(self):
        ext = srv.extract_setlive_3d(
            {"data": {"draw_date": "2026-12-01",
                      "first_prize_number": "123456",
                      "threed_number": "456"}})
        self.assertEqual(ext["draw_date"], "2026-12-01")
        self.assertEqual(ext["first_prize"], "123456")
        self.assertEqual(ext["last3"], "456")
        self.assertIsNone(ext["phase"])

    def test_last3_derived_from_first_prize(self):
        ext = srv.extract_setlive_3d(
            {"data": {"draw_date": "2026-12-01",
                      "first_prize_number": "123456"}})
        self.assertEqual(ext["last3"], "456")

    def test_flat_layout_no_data_wrapper(self):
        ext = srv.extract_setlive_3d(
            {"draw_date": "2026-12-01", "first_prize_number": "123456",
             "threed_number": "456", "phase": "done"})
        self.assertEqual(ext["draw_date"], "2026-12-01")
        self.assertEqual(ext["first_prize"], "123456")
        self.assertEqual(ext["last3"], "456")
        self.assertEqual(ext["phase"], "done")

    def test_nested_latest_container(self):
        ext = srv.extract_setlive_3d(
            {"data": {"latest": {"draw_date": "2026-12-01",
                                 "first_prize_number": "123456"},
                      "schedule": {"phase": "drawing"}}})
        self.assertEqual(ext["draw_date"], "2026-12-01")
        self.assertEqual(ext["first_prize"], "123456")
        self.assertEqual(ext["last3"], "456")

    def test_error_shape(self):
        ext = srv.extract_setlive_3d(
            {"result": 0, "message": "plan does not include 3D REST"})
        self.assertIsNone(ext["draw_date"])
        self.assertIsNone(ext["first_prize"])

    def test_first_prize_with_commas(self):
        ext = srv.extract_setlive_3d(
            {"data": {"draw_date": "2026-12-01",
                      "first_prize_number": "645,654"}})
        self.assertEqual(ext["first_prize"], "645654")
        self.assertEqual(ext["last3"], "654")

    def test_int_first_prize(self):
        ext = srv.extract_setlive_3d(
            {"data": {"draw_date": "2026-12-01",
                      "first_prize_number": 123456}})
        self.assertEqual(ext["first_prize"], "123456")

    def test_garbage_never_crashes(self):
        for root in (None, {}, {"data": None}, {"data": "weird"},
                     {"data": {"draw_date": "not-a-date",
                               "first_prize_number": "abc"}},
                     {"data": {"schedule": "drawing"}},
                     {"result": 1, "data": {"first_prize_number": ["x"]}}):
            ext = srv.extract_setlive_3d(root)
            self.assertIsNone(ext["first_prize"])
            self.assertIsNone(ext["last3"])


class Record3DTests(unittest.TestCase):
    def test_records_current_period_into_cache_and_history(self):
        state = srv.empty_state()
        now = dt(2026, 12, 1, 15, 20)
        ext = {"draw_date": "2026-12-01", "first_prize": "123456",
               "last3": "456", "phase": "done"}
        self.assertTrue(srv.record_3d_from_setlive(state, ext, now))
        self.assertEqual(state["glo_cached"]["drawDateKey"], "2026-12-01")
        self.assertEqual(state["glo_cached"]["firstPrize"], "123456")
        self.assertEqual(state["glo_cached"]["source"], "setlive")
        self.assertEqual(len(state["history3d"]), 1)
        self.assertEqual(state["history3d"][0]["date"], "2026-12-01")
        self.assertEqual(state["history3d"][0]["last3"], "456")
        # Idempotent re-record.
        self.assertFalse(srv.record_3d_from_setlive(state, ext, now))
        self.assertEqual(len(state["history3d"]), 1)
        # has_current_period_result now sees it: polling stops.
        self.assertTrue(srv.has_current_period_result(state, now))

    def test_older_draw_goes_to_history_only(self):
        state = srv.empty_state()
        now = dt(2026, 12, 1, 15, 20)
        ext = {"draw_date": "2026-11-16", "first_prize": "645654",
               "last3": "654", "phase": "done"}
        self.assertTrue(srv.record_3d_from_setlive(state, ext, now))
        self.assertIsNone(state["glo_cached"])
        self.assertEqual(len(state["history3d"]), 1)
        self.assertFalse(srv.has_current_period_result(state, now))

    def test_missing_fields_record_nothing(self):
        state = srv.empty_state()
        now = dt(2026, 12, 1, 15, 20)
        self.assertFalse(srv.record_3d_from_setlive(
            state, {"draw_date": None, "first_prize": "123456"}, now))
        self.assertFalse(srv.record_3d_from_setlive(
            state, {"draw_date": "2026-12-01", "first_prize": None}, now))
        self.assertEqual(state["history3d"], [])
        # last3 missing is fine: derived from the first prize.
        self.assertTrue(srv.record_3d_from_setlive(
            state, {"draw_date": "2026-12-01", "first_prize": "123456",
                    "last3": None}, now))
        self.assertEqual(state["history3d"][0]["last3"], "456")


class PricesParsingTests(unittest.TestCase):
    # Layout A: dict-of-lists (myanmar_gold + currencies).
    LAYOUT_A = {"result": 1, "data": {
        "myanmar_gold": [
            {"code": "16peye", "buy": 7650000, "sell": 7700000},
            {"code": "15peye", "buy": 7400000, "sell": 7450000}],
        "currencies": [
            {"code": "USD", "buy": 5420, "sell": 5460},
            {"code": "THB", "buy": 150, "sell": 155}],
        "world_gold": {"price": 2650.5}}}

    # Layout B: code-keyed dicts.
    LAYOUT_B = {"data": {
        "myanmar_gold": {"16peye": {"buy": "7,650,000", "sell": "7,700,000"},
                         "15peye": {"buy": 7400000, "sell": 7450000}},
        "currencies": {"USD": {"rate": 5420}, "THB": {"rate": 150}}}}

    # Layout C: generic items list with kind fields + nested quote.
    LAYOUT_C = {"data": {"items": [
        {"kind": "myanmar_gold", "code": "16peye",
         "quote": {"buy": 7650000, "sell": 7700000}},
        {"kind": "currency", "code": "USD", "buy": 5420, "sell": 5460}]}}

    def test_layout_a(self):
        out = srv.extract_prices(self.LAYOUT_A)
        self.assertEqual(out["gold"]["grade"], "16peye")
        self.assertEqual(out["gold"]["buy"], 7650000)
        self.assertEqual(out["gold"]["sell"], 7700000)
        # v1.3.3: usd_mmk is the SELL price (was buy 5420).
        self.assertEqual(out["usd_mmk"], 5460)

    def test_layout_b_string_prices(self):
        out = srv.extract_prices(self.LAYOUT_B)
        self.assertEqual(out["gold"]["buy"], 7650000)
        self.assertEqual(out["gold"]["sell"], 7700000)
        self.assertEqual(out["usd_mmk"], 5420)

    def test_layout_c_items_and_nested_quote(self):
        out = srv.extract_prices(self.LAYOUT_C)
        self.assertEqual(out["gold"]["buy"], 7650000)
        self.assertEqual(out["gold"]["sell"], 7700000)
        # v1.3.3: usd_mmk is the SELL price (was buy 5420).
        self.assertEqual(out["usd_mmk"], 5460)

    def test_16peye_preferred_over_15peye(self):
        payload = {"data": {"myanmar_gold": [
            {"code": "15peye", "buy": 7400000, "sell": 7450000},
            {"code": "16peye", "buy": 7650000, "sell": 7700000}]}}
        out = srv.extract_prices(payload)
        self.assertEqual(out["gold"]["grade"], "15peye".replace("15", "16"))
        self.assertEqual(out["gold"]["sell"], 7700000)

    def test_falls_back_to_whichever_grade_is_present(self):
        payload = {"data": {"myanmar_gold": [
            {"code": "15peye", "buy": 7400000, "sell": 7450000}]}}
        out = srv.extract_prices(payload)
        self.assertEqual(out["gold"]["grade"], "15peye")
        self.assertEqual(out["gold"]["sell"], 7450000)

    def test_missing_gold_keeps_usd(self):
        out = srv.extract_prices({"data": {"currencies": [
            {"code": "USD", "buy": 5420}]}})
        self.assertIsNone(out["gold"])
        self.assertEqual(out["usd_mmk"], 5420)

    def test_missing_usd_keeps_gold(self):
        out = srv.extract_prices({"data": {"myanmar_gold": [
            {"code": "16peye", "buy": 7650000, "sell": 7700000}]}})
        self.assertEqual(out["gold"]["sell"], 7700000)
        self.assertIsNone(out["usd_mmk"])

    def test_flat_usd_key(self):
        out = srv.extract_prices({"data": {"usd_mmk": "5,420"}})
        self.assertEqual(out["usd_mmk"], 5420)

    def test_error_shape_and_garbage_never_crash(self):
        for root in (None, {}, {"result": 0, "message": "nope"},
                     {"data": None}, {"data": "weird"},
                     {"data": {"myanmar_gold": "nope",
                               "currencies": [{"code": "USD", "buy": "abc"}]}},
                     {"data": {"myanmar_gold": [{"code": "16peye"}]}}):
            out = srv.extract_prices(root)
            self.assertIsNone(out["usd_mmk"])
            if out["gold"] is not None:
                self.assertIsNone(out["gold"]["buy"])
                self.assertIsNone(out["gold"]["sell"])


class PricesScheduleTests(unittest.TestCase):
    def test_slots_due_once_each(self):
        prices = {"date": "2026-12-01", "slots_done": []}
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 7, 59), prices), None)
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 8, 0), prices), "0800")
        prices["slots_done"] = ["0800"]
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 8, 30), prices), None)
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 12, 0), prices), "1200")
        prices["slots_done"] = ["0800", "1200"]
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 16, 0), prices), "1600")
        prices["slots_done"] = ["0800", "1200", "1600"]
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 20, 0), prices), None)

    def test_date_rollover_resets_done_slots(self):
        prices = {"date": "2026-11-30",
                  "slots_done": ["0800", "1200", "1600"]}
        self.assertEqual(srv.prices_slot_due(dt(2026, 12, 1, 8, 0), prices), "0800")

    def test_failure_backoff_one_hour(self):
        prices = {"date": "2026-12-01", "slots_done": ["0800"]}
        failed = time.time() - 30 * 60  # failed 30 min ago
        self.assertIsNone(srv.prices_slot_due(
            dt(2026, 12, 1, 12, 0), prices, failed))
        failed = time.time() - 61 * 60  # failed 61 min ago
        self.assertEqual(srv.prices_slot_due(
            dt(2026, 12, 1, 12, 0), prices, failed), "1200")


class PricesResponseTests(unittest.TestCase):
    def test_empty_state_gives_nulls(self):
        state = srv.empty_state()
        resp = srv.prices_response(state)
        self.assertEqual(resp["date"], srv.fmt_date(srv.now_yangon()))
        self.assertIsNone(resp["gold"]["grade"])
        self.assertIsNone(resp["gold"]["kyattha_mmk_buy"])
        self.assertIsNone(resp["gold"]["kyattha_mmk_sell"])
        self.assertIsNone(resp["usd_mmk"])
        self.assertIsNone(resp["updatedAt"])

    def test_cached_values_shape(self):
        state = srv.empty_state()
        state["prices"] = {"date": "2026-12-01", "slots_done": ["0800", "1200"],
                           "gold": {"grade": "16peye", "buy": 7650000,
                                    "sell": 7700000},
                           "usd_mmk": 5420,
                           "updatedAt": "2026-12-01 12:00:41"}
        resp = srv.prices_response(state)
        self.assertEqual(resp["date"], "2026-12-01")
        self.assertEqual(resp["gold"]["grade"], "16peye")
        self.assertEqual(resp["gold"]["kyattha_mmk_buy"], 7650000)
        self.assertEqual(resp["gold"]["kyattha_mmk_sell"], 7700000)
        self.assertEqual(resp["usd_mmk"], 5420)
        self.assertEqual(resp["updatedAt"], "2026-12-01 12:00:41")


class Scheduler3DTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_path = os.path.join(self.tmp, "state.json")
        self._orig = {}
        for name in ("now_yangon", "fetch_live_set_index",
                     "fetch_set_or_th_direct", "fetch_and_freeze",
                     "fetch_setlive", "fetch_setlive_3d",
                     "fetch_setlive_prices", "fetch_setlive_history"):
            self._orig[name] = getattr(srv, name)
        srv.fetch_set_or_th_direct = lambda url: None
        srv.fetch_live_set_index = lambda: ((1470.80, 4109.24), "settrade")
        srv.fetch_setlive = lambda key, timeout=10: ({"data": {}}, None, 200)
        self.glo_calls = []
        self.three_d_calls = []
        self.prices_calls = []
        self.three_d_payload = drawing_payload()
        self.prices_payload = PricesParsingTests.LAYOUT_A
        # v1.3.1: the history backfill must not hit the network either.
        self.history_calls = []
        srv.fetch_setlive_history = self._fake_history
        srv.fetch_and_freeze = self._fake_glo
        srv.fetch_setlive_3d = self._fake_3d
        srv.fetch_setlive_prices = self._fake_prices

    def _fake_glo(self, state, now):
        self.glo_calls.append(srv.fmt_dt(now))
        return None

    def _fake_3d(self, key, timeout=10):
        self.three_d_calls.append(key)
        return (self.three_d_payload, None, 200)

    def _fake_history(self, key, timeout=10):
        self.history_calls.append(key)
        return ({"data": []}, None, 200)

    def _fake_prices(self, key, timeout=10):
        self.prices_calls.append(key)
        return (self.prices_payload, None, 200)

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        return srv.Scheduler(self.state_path, poll_seconds=30, setlive_key=key)

    def test_no_3d_poll_before_1400_on_draw_day(self):
        sched = self._sched(dt(2026, 12, 1, 13, 59))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)

    def test_no_setlive_3d_poll_before_1600(self):
        # v1.3.4: SetLive is the fallback from 16:00 only — the old
        # 14:00-14:30 hourly phase check no longer runs (the phase is
        # irrelevant to the post-16:00 cadence). Nothing runs before
        # 14:30 either: the draw-day branch swallows the 15-min
        # cadence until a result is stored (same as v1.3-with-key).
        sched = self._sched(dt(2026, 12, 1, 14, 5))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertEqual(len(self.glo_calls), 0)
        # 20 min later: still no SetLive, still no GLO call.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 25)
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertEqual(len(self.glo_calls), 0)

    def test_glo_fast_polls_every_cycle_from_1430(self):
        # v1.3.4: GLO is primary — the fast portals are polled every
        # cycle (30 s) from 14:30 until the first prize is stored;
        # SetLive is not polled at all before 16:00.
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)
        self.assertEqual(len(self.three_d_calls), 0)
        # 2 min later: GLO again (30 s cadence, no 5-min gate).
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 37)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 2)
        self.assertEqual(len(self.three_d_calls), 0)
        # 6 min after the first poll: GLO again, still no SetLive.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 41)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 3)
        self.assertEqual(len(self.three_d_calls), 0)

    def test_setlive_fallback_result_recorded_stops_polling(self):
        # v1.3.4: the SetLive fallback (from 16:00) stores the result
        # when GLO has nothing — and a stored result ends all 3D
        # polling for the day.
        self.three_d_payload = {"result": 1, "data": {
            "draw_date": "2026-12-01", "first_prize_number": "123456",
            "threed_number": "456",
            "schedule": {"phase": "done"}}}
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertEqual(sched.state["glo_cached"]["firstPrize"], "123456")
        self.assertEqual(sched.state["history3d"][0]["last3"], "456")
        # Next cycle: result stored, no more SetLive 3D polls.
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 6)
        sched.setlive_3d_last_poll = time.time() - 301
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)

    def test_setlive_fallback_at_1600_cutoff(self):
        # v1.3.4: from 16:00, GLO keeps fast-polling AND SetLive is
        # polled as the fallback (5-min cadence) — first stored result
        # wins. The drawing payload carries no result, so nothing is
        # stored and both keep running.
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertTrue(sched.setlive_3d_exhausted)
        self.assertEqual(len(self.glo_calls), 1)
        # Second cycle after the cutoff: GLO again, SetLive 5-min gate
        # still closed.
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 6)
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertEqual(len(self.glo_calls), 2)

    def test_per_day_poll_cap(self):
        # v1.3.4: the 20/day cap still bounds the SetLive fallback
        # (checked at 16:05 now — before 16:00 SetLive is not polled
        # at all, so the cap is moot there). GLO is unaffected by it.
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.setlive_3d_polls["2026-12-01"] = 20
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertEqual(len(self.glo_calls), 1)

    def test_non_draw_day_one_check_only_when_missing(self):
        self.three_d_payload = REAL_3D_PAYLOAD  # Nov 16 draw now stored
        sched = self._sched(dt(2026, 12, 2, 8, 30))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        # Nov 16 is an OLDER draw: history only, not the current period.
        self.assertEqual(sched.state["history3d"][0]["firstPrize"], "645654")
        self.assertIsNone(sched.state["glo_cached"])
        # Same day again: no second check (result now stored anyway).
        srv.now_yangon = lambda: dt(2026, 12, 2, 9, 0)
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)

    def test_non_draw_day_no_check_when_result_present(self):
        sched = self._sched(dt(2026, 12, 2, 8, 30))
        sched.state["glo_cached"] = {
            "drawDateKey": "2026-12-01", "firstPrize": "123456",
            "last3": "456", "last2": None}
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)

    def test_no_key_mode_uses_glo_path(self):
        sched = self._sched(dt(2026, 12, 1, 14, 35), key=None)
        self.assertIsNone(sched.setlive_key)
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 0)
        self.assertEqual(len(self.prices_calls), 0)
        self.assertEqual(sched.state["setlive"]["calls"], 0)
        # v1.3.4: GLO is primary and needs no key — it runs.
        self.assertEqual(len(self.glo_calls), 1)

    def test_3d_auth_failure_disables_only_3d(self):
        # A 401 on the 3D endpoint disables 3D only (v1.3 isolation):
        # the shared flag stays clear so the 2D override keeps working.
        # v1.3.4: the 401 only surfaces at the 16:00 fallback poll —
        # before that SetLive 3D is never called. GLO keeps running.
        def _auth_fail(key, timeout=10):
            self.three_d_calls.append(key)
            return (None, "HTTP 401", 401)

        srv.fetch_setlive_3d = _auth_fail
        sched = self._sched(dt(2026, 12, 1, 16, 5))
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertTrue(sched.setlive_3d_auth_failed)
        self.assertFalse(sched.setlive_auth_failed)
        self.assertEqual(len(self.glo_calls), 1)
        # A second cycle makes no further SetLive 3D attempts.
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 6)
        sched.setlive_3d_last_poll = time.time() - 301
        sched.cycle()
        self.assertEqual(len(self.three_d_calls), 1)
        self.assertEqual(len(self.glo_calls), 2)

    def test_prices_fetched_once_per_slot(self):
        sched = self._sched(dt(2026, 12, 1, 12, 0))
        # The 08:00 slot already ran this morning.
        sched.state["prices"] = {"date": "2026-12-01", "slots_done": ["0800"],
                                 "gold": None, "usd_mmk": None, "updatedAt": None}
        sched.cycle()
        self.assertEqual(len(self.prices_calls), 1)
        prices = sched.state["prices"]
        self.assertEqual(prices["date"], "2026-12-01")
        self.assertEqual(prices["slots_done"], ["0800", "1200"])
        self.assertEqual(prices["gold"]["sell"], 7700000)
        # v1.3.3: LAYOUT_A USD buy 5420 / sell 5460 -> sell is stored.
        self.assertEqual(prices["usd_mmk"], 5460)
        self.assertIsNotNone(prices["updatedAt"])
        # Same slot again: no second fetch.
        srv.now_yangon = lambda: dt(2026, 12, 1, 12, 30)
        sched.cycle()
        self.assertEqual(len(self.prices_calls), 1)
        # 16:00 slot: fetched.
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 0)
        sched.cycle()
        self.assertEqual(len(self.prices_calls), 2)
        self.assertEqual(prices["slots_done"], ["0800", "1200", "1600"])

    def test_prices_failure_keeps_cache_and_backs_off(self):
        srv.fetch_setlive_prices = lambda key, timeout=10: (None, "timeout", None)
        sched = self._sched(dt(2026, 12, 1, 12, 0))
        sched.state["prices"] = {"date": "2026-12-01", "slots_done": ["0800"],
                                 "gold": {"grade": "16peye", "buy": 7600000,
                                          "sell": 7650000},
                                 "usd_mmk": 5400,
                                 "updatedAt": "2026-12-01 08:00:10"}
        sched.cycle()
        self.assertEqual(sched.state["prices"]["gold"]["sell"], 7650000)
        self.assertEqual(sched.state["prices"]["slots_done"], ["0800"])
        self.assertGreater(sched.prices_last_failed, 0)
        # 30 min later: retry blocked by the 1-hour gate.
        srv.now_yangon = lambda: dt(2026, 12, 1, 12, 30)
        calls_before = len(self.prices_calls)
        sched.cycle()
        self.assertEqual(len(self.prices_calls), calls_before)

    def test_shared_credit_counter_counts_3d_and_prices(self):
        sched = self._sched(dt(2026, 12, 1, 14, 35))
        sched.cycle()
        # v1.3.4: no 3D SetLive poll before 16:00 — 1 x prices (0800
        # slot due) + 1 x history backfill (both opening slots are
        # null at 14:35 — past the tick grace and the live window).
        self.assertEqual(sched.state["setlive"]["calls"], 2)
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 0)
        sched.setlive_3d_last_poll = time.time() - 301
        sched.cycle()
        # 16:00: 1 x SetLive 3D fallback + 1 x prices (1200 slot) + 1 x
        # history backfill @45 retry — same total as v1.3 (5), the 3D
        # call just moved from 14:35 to the 16:00 fallback window.
        self.assertEqual(sched.state["setlive"]["calls"], 5)


class LiveBarThaiTests(unittest.TestCase):
    def _state_with_history(self, entries):
        state = srv.empty_state()
        for date, first in entries:
            state["history3d"].append(
                {"date": date, "firstPrize": first, "last3": first[-3:]})
        state["history3d"].sort(key=lambda h: h["date"], reverse=True)
        return state

    def test_draw_day_morning_blank(self):
        # Dec 1 morning: only the Nov 16 draw stored -> blank.
        state = self._state_with_history([("2026-11-16", "645654")])
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 1, 9, 0)))
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 1, 14, 0)))
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 1, 15, 10)))

    def test_draw_day_after_result_shown(self):
        state = self._state_with_history([("2026-12-01", "123456"),
                                          ("2026-11-16", "645654")])
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 1, 15, 20)), "123456")
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 1, 20, 0)), "123456")

    def test_non_draw_day_latest_shown(self):
        state = self._state_with_history([("2026-12-01", "123456"),
                                          ("2026-11-16", "645654")])
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 2, 9, 0)), "123456")
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 15, 9, 0)), "123456")

    def test_non_draw_day_missed_draw_shows_latest(self):
        # Dec 2, Dec 1 draw missing (server was down): show Nov 16.
        state = self._state_with_history([("2026-11-16", "645654")])
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 2, 9, 0)), "645654")

    def test_empty_history_is_none(self):
        state = srv.empty_state()
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 1, 9, 0)))
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 2, 9, 0)))

    def test_second_draw_day_of_month(self):
        state = self._state_with_history([("2026-12-01", "123456")])
        self.assertIsNone(srv.live_bar_thai(state, dt(2026, 12, 16, 9, 0)))
        state = self._state_with_history([("2026-12-16", "789012"),
                                          ("2026-12-01", "123456")])
        self.assertEqual(
            srv.live_bar_thai(state, dt(2026, 12, 16, 16, 0)), "789012")


class AuthIsolationTests(unittest.TestCase):
    """A 401 on the 3D or prices endpoint disables ONLY that feature;
    the 2D override (and the other features) keep running."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_path = os.path.join(self.tmp, "state.json")
        self._orig = {}
        for name in ("now_yangon", "fetch_live_set_index",
                     "fetch_set_or_th_direct", "fetch_and_freeze",
                     "fetch_setlive", "fetch_setlive_3d",
                     "fetch_setlive_prices", "fetch_setlive_history"):
            self._orig[name] = getattr(srv, name)
        srv.fetch_set_or_th_direct = lambda url: None
        srv.fetch_live_set_index = lambda: ((1470.80, 4109.24), "settrade")
        srv.fetch_and_freeze = lambda state, now: None
        # v1.3.1: the history backfill must not hit the network either.
        srv.fetch_setlive_history = lambda key, timeout=10: ({"data": []}, None, 200)
        srv.fetch_setlive = lambda key, timeout=10: (
            {"data": {"internet_930": "79", "modern_930": "96"}}, None, 200)
        srv.fetch_setlive_3d = lambda key, timeout=10: (None, "HTTP 401", 401)
        srv.fetch_setlive_prices = lambda key, timeout=10: (None, "HTTP 401", 401)

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def test_3d_401_does_not_kill_2d_override(self):
        # v1.3.4: the 3D 401 surfaces at the 16:00 fallback poll.
        srv.now_yangon = lambda: dt(2026, 12, 1, 16, 5)
        sched = srv.Scheduler(self.state_path, poll_seconds=30, setlive_key="k")
        sched.cycle()
        self.assertTrue(sched.setlive_3d_auth_failed)
        self.assertFalse(sched.setlive_auth_failed)
        # 2D override still works at the next opening slot (v1.3.2: the
        # live poll starts at slot+15min, so the check runs at 09:45).
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 45, 30)
        sched2 = srv.Scheduler(self.state_path, poll_seconds=30, setlive_key="k")
        sched2.cycle()
        rec = srv.get_slot(sched2.state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["source"], "setlive")

    def test_prices_401_does_not_kill_2d_or_3d(self):
        srv.now_yangon = lambda: dt(2026, 12, 1, 12, 0)
        sched = srv.Scheduler(self.state_path, poll_seconds=30, setlive_key="k")
        sched.cycle()
        self.assertTrue(sched.prices_auth_failed)
        self.assertFalse(sched.setlive_auth_failed)
        self.assertFalse(sched.setlive_3d_auth_failed)


class V12RegressionTests(unittest.TestCase):
    def test_setlive_slot_flat_keys_still_work(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79", "modern_930": "96"}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")
        self.assertTrue(srv.setlive_value_acceptable(ext))

    def test_override_still_works(self):
        state = srv.empty_state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24, "09:30:02")
        self.assertTrue(srv.apply_setlive_override(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 36)))
        self.assertEqual(state["slots"]["2026-12-01"]["0930"]["2d"], "79")

    def test_note_setlive_call_purpose_param(self):
        state = srv.empty_state()
        self.assertEqual(srv.note_setlive_call(state, dt(2026, 12, 1, 9, 30)), 1)
        self.assertEqual(
            srv.note_setlive_call(state, dt(2026, 12, 1, 9, 31), "3D latest"), 2)

    def test_calculate_2d_unchanged(self):
        self.assertEqual(srv.calculate_2d(1470.80, 4109.24), "09")
        self.assertEqual(srv.calculate_2d(1470.62, 14799.93), "29")

    def test_empty_state_has_prices_key(self):
        state = srv.empty_state()
        self.assertIn("prices", state)
        self.assertEqual(state["prices"]["slots_done"], [])

    def test_load_state_backfills_prices_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write('{"version": 1, "live": {"set": null, "value": null,'
                        ' "updatedAt": null, "date": null}, "slots": {},'
                        ' "history3d": [], "glo_cached": null,'
                        ' "setlive": {"month": null, "calls": 0, "warned": false}}')
            state = srv.load_state(path)
            self.assertIn("prices", state)
            self.assertIsNone(state["prices"]["usd_mmk"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
