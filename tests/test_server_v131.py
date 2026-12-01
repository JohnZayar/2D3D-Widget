#!/usr/bin/env python3
"""Tests for my2d-server v1.3.1 (live poll cap 20 min + SetLive history
backfill for missed opening slots) + v1.2/v1.3 regressions.

Run:  python3 tests/test_server_v131.py
Stdlib only. Imports server/server.py by file path; network functions are
monkeypatched, so no real HTTP is ever made.
"""

import importlib.util
import os
import tempfile
import time
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v131", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


# The /twod-results payload verified live from Outline-1 on Dec 1 13:25
# (Free plan, per_page=1): 09:30 has its numbers (internet 79, modern
# 96), 14:00 not yet ("--"), 12:01 = 88 (matches our tick capture).
REAL_HISTORY_PAYLOAD = {
    "result": 1, "message": "success",
    "data": [{
        "result_set_1100": "1,465.14", "result_val_1100": "24,608.53",
        "result_set_1200": "1,465.18", "result_val_1200": "29,998.63",
        "result_set_300": "-", "result_val_300": "-",
        "result_set_430": "-", "result_val_430": "-",
        "result_1100": "48", "result_1200": "88",
        "result_300": "--", "result_430": "--",
        "internet_930": "79", "modern_930": "96",
        "internet_200": "--", "modern_200": "--",
        "is_close_day": False, "date": "2026-12-01",
    }],
    "meta": {"total": 42, "history_window_days": 60,
             "history_from": "2026-10-03"},
}

# Same shape, but the 09:30 numbers are still "--" (the Free 15-min
# delay — verified live Dec 1 14:08, internet_200/modern_200 still "--").
DELAYED_HISTORY_PAYLOAD = {
    "result": 1, "message": "success",
    "data": [{
        "internet_930": "--", "modern_930": "--",
        "internet_200": "--", "modern_200": "--",
        "result_1200": "88", "date": "2026-12-01",
    }],
    "meta": {"total": 42, "history_window_days": 60},
}


class HistoryParsingTests(unittest.TestCase):
    def test_verified_real_payload(self):
        out = srv.extract_setlive_history(REAL_HISTORY_PAYLOAD, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": "79", "modern": "96"})
        self.assertEqual(out["1400"], {"internet": None, "modern": None})

    def test_delayed_payload_all_dashes(self):
        out = srv.extract_setlive_history(DELAYED_HISTORY_PAYLOAD, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": None, "modern": None})
        self.assertEqual(out["1400"], {"internet": None, "modern": None})

    def test_multi_row_list_picks_today(self):
        payload = {"data": [
            {"internet_930": "11", "modern_930": "22",
             "internet_200": "33", "modern_200": "44",
             "date": "2026-11-30"},
            {"internet_930": "79", "modern_930": "96",
             "internet_200": "91", "modern_200": "00",
             "date": "2026-12-01"},
        ]}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": "79", "modern": "96"})
        self.assertEqual(out["1400"], {"internet": "91", "modern": "00"})

    def test_other_day_row_never_used(self):
        payload = {"data": [
            {"internet_930": "11", "modern_930": "22",
             "internet_200": "33", "modern_200": "44",
             "date": "2026-11-30"},
        ]}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": None, "modern": None})
        self.assertEqual(out["1400"], {"internet": None, "modern": None})

    def test_data_as_dict_shape(self):
        payload = {"data": {"internet_930": "79", "modern_930": "96",
                            "internet_200": "91", "modern_200": "00",
                            "date": "2026-12-01"}}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": "79", "modern": "96"})
        self.assertEqual(out["1400"], {"internet": "91", "modern": "00"})

    def test_data_dict_wrong_date_ignored(self):
        payload = {"data": {"internet_930": "11", "modern_930": "22",
                            "date": "2026-11-30"}}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": None, "modern": None})

    def test_missing_fields(self):
        out = srv.extract_setlive_history(
            {"data": [{"date": "2026-12-01"}]}, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": None, "modern": None})
        self.assertEqual(out["1400"], {"internet": None, "modern": None})

    def test_garbage_never_crashes(self):
        for bad in (None, {}, {"data": None}, {"data": "weird"},
                    {"data": [None, 42, "x"]},
                    {"result": 0, "message": "error"}):
            out = srv.extract_setlive_history(bad, "2026-12-01")
            self.assertEqual(out["0930"], {"internet": None, "modern": None})
            self.assertEqual(out["1400"], {"internet": None, "modern": None})

    def test_numeric_values_normalize(self):
        # The shared two-digit parser accepts ints; a list is not a
        # value.
        out = srv.extract_setlive_history(
            {"data": [{"internet_930": 79, "modern_930": ["96"],
                      "date": "2026-12-01"}]}, "2026-12-01")
        self.assertEqual(out["0930"], {"internet": "79", "modern": None})


class HistoryFillTests(unittest.TestCase):
    def _state(self):
        return srv.empty_state()

    def test_fills_null_slot_with_exact_fields(self):
        state = self._state()
        now = dt(2026, 12, 1, 9, 42, 30)
        self.assertTrue(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", now))
        rec = srv.get_slot(state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["setlive_2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertIsNone(rec["tick_2d"])
        self.assertIsNone(rec["set"])
        self.assertIsNone(rec["value"])
        self.assertEqual(rec["source"], "setlive-history")
        self.assertTrue(rec["backfilled"])
        self.assertEqual(rec["capturedAt"], "09:42:30")

    def test_upgrades_tick_only_record(self):
        # v1.3.2: a tick-only record is UPGRADED by the history value
        # (late override) — tick set/value/tick_2d/capturedAt kept,
        # displayed 2d + setlive_2d + modern_2d + source from SetLive.
        # This is what fixes Dec 1 14:00 (tick 00 -> internet 91).
        state = self._state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        self.assertTrue(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 50, 30)))
        rec = srv.get_slot(state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["setlive_2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertEqual(rec["tick_2d"], "09")
        self.assertEqual(rec["set"], 1470.80)
        self.assertEqual(rec["value"], 4109.24)
        self.assertEqual(rec["capturedAt"], "09:30:02")
        self.assertEqual(rec["source"], "setlive-history")
        self.assertTrue(rec["backfilled"])

    def test_upgrade_is_idempotent(self):
        # A second upgrade with the same values is a noop.
        state = self._state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        now = dt(2026, 12, 1, 9, 50, 30)
        self.assertTrue(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", now))
        self.assertFalse(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 10, 15, 30)))
        rec = srv.get_slot(state, "2026-12-01", "0930")
        self.assertEqual(rec["setliveAt"], "09:50:30")

    def test_never_overwrites_live_override(self):
        state = self._state()
        srv.record_slot(state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        srv.apply_setlive_override(state, "2026-12-01", "1400", "91", "00",
                                   dt(2026, 12, 1, 14, 5))
        self.assertFalse(srv.apply_setlive_history_fill(
            state, "2026-12-01", "1400", "91", "00", dt(2026, 12, 1, 14, 20)))
        rec = srv.get_slot(state, "2026-12-01", "1400")
        self.assertEqual(rec["source"], "setlive")

    def test_no_fill_without_internet_value(self):
        state = self._state()
        self.assertFalse(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", None, "96", dt(2026, 12, 1, 9, 42, 30)))
        self.assertIsNone(srv.get_slot(state, "2026-12-01", "0930"))

    def test_second_fill_is_a_noop(self):
        state = self._state()
        now = dt(2026, 12, 1, 9, 42, 30)
        self.assertTrue(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", now))
        self.assertFalse(srv.apply_setlive_history_fill(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 50, 30)))
        rec = srv.get_slot(state, "2026-12-01", "0930")
        self.assertEqual(rec["capturedAt"], "09:42:30")


class HistoryBackfillSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_path = os.path.join(self.tmp, "state.json")
        self._orig = {}
        for name in ("now_yangon", "fetch_live_set_index",
                     "fetch_live_set_index_fresh",
                     "fetch_set_or_th_direct", "fetch_and_freeze",
                     "fetch_setlive", "fetch_setlive_3d",
                     "fetch_setlive_prices", "fetch_setlive_history"):
            self._orig[name] = getattr(srv, name)
        srv.fetch_set_or_th_direct = lambda url: None  # set.or.th blocked
        srv.fetch_live_set_index = lambda: ((1470.80, 4109.24), "settrade")
        # The fresh fetch always fails here, so opening slots never get a
        # tick capture — the backfill is the only way they fill.
        srv.fetch_live_set_index_fresh = lambda live_data=None, live_source=None: (None, "blocked")
        srv.fetch_and_freeze = lambda state, now: None  # no GLO network
        srv.fetch_setlive = lambda key, timeout=10: ({"data": {}}, None, 200)
        srv.fetch_setlive_3d = lambda key, timeout=10: ({"data": {}}, None, 200)
        srv.fetch_setlive_prices = lambda key, timeout=10: ({"data": {}}, None, 200)
        self.history_calls = []
        self.history_payload = {"data": []}
        srv.fetch_setlive_history = self._fake_history

    def _fake_history(self, key, timeout=10):
        self.history_calls.append(key)
        return (self.history_payload, None, 200)

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        return srv.Scheduler(self.state_path, poll_seconds=30, setlive_key=key)

    def _slot(self, sched, key):
        return srv.get_slot(sched.state, "2026-12-01", key)

    def test_no_history_call_inside_live_window(self):
        # 09:35 is before the live poll starts (slot+15min, v1.3.2)
        # and before slot+12min: the backfill must not run yet.
        sched = self._sched(dt(2026, 12, 1, 9, 35))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 0)
        self.assertIsNone(self._slot(sched, "0930"))

    def test_retry_at_slot_plus_12_fills(self):
        self.history_payload = REAL_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        rec = self._slot(sched, "0930")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertEqual(rec["source"], "setlive-history")
        self.assertTrue(rec["backfilled"])
        self.assertIsNone(rec["set"])
        self.assertIsNone(rec["value"])
        # 1400 is not fillable yet (its window has not closed).
        self.assertIsNone(self._slot(sched, "1400"))
        # Shared counter: v1.3.2 polls only from slot+15min, so at
        # 09:42 no live poll has run yet — 1 x prices (0800 slot due)
        # + 1 x history retry.
        self.assertEqual(sched.state["setlive"]["calls"], 2)

    def test_retry_at_slot_plus_20_catches_delayed_history(self):
        # Free delay: at slot+12min the history still says "--"; the
        # slot+20min retry is the one that catches the values.
        self.history_payload = DELAYED_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        self.assertIsNone(self._slot(sched, "0930"))
        # Pin the live poll's 60s gate closed so cycle 2 is purely the
        # backfill retry.
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        self.history_payload = REAL_HISTORY_PAYLOAD
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 50, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 2)
        rec = self._slot(sched, "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertEqual(rec["source"], "setlive-history")

    def test_full_retry_sequence_12_20_45(self):
        self.history_payload = DELAYED_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 50, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 2)
        self.assertIsNone(self._slot(sched, "0930"))
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        self.history_payload = REAL_HISTORY_PAYLOAD
        srv.now_yangon = lambda: dt(2026, 12, 1, 10, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 3)
        rec = self._slot(sched, "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["source"], "setlive-history")

    def test_all_due_retries_fire_once_at_restart(self):
        # Server (re)starts at 10:15 with 0930 still null: @12, @20 and
        # @45 are all due in the same cycle — one fetch, all stamps
        # consumed, slot filled.
        self.history_payload = REAL_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 10, 15, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        self.assertEqual(self._slot(sched, "0930")["2d"], "79")
        self.assertEqual(len(sched.setlive_history_checked), 3)

    def test_no_second_fetch_for_same_stamp(self):
        self.history_payload = REAL_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 43)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)

    def test_hourly_sweep_after_retries_consumed(self):
        self.history_payload = DELAYED_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 50, 30)
        sched.cycle()
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        srv.now_yangon = lambda: dt(2026, 12, 1, 10, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 3)
        self.assertIsNone(self._slot(sched, "0930"))
        # All three retry stamps are consumed; an hour later the hourly
        # sweep is the only trigger left.
        sched.setlive_history_last = time.time() - 3601
        self.history_payload = REAL_HISTORY_PAYLOAD
        srv.now_yangon = lambda: dt(2026, 12, 1, 10, 30, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 4)
        self.assertEqual(self._slot(sched, "0930")["2d"], "79")

    def test_hourly_sweep_gated_within_one_hour(self):
        self.history_payload = DELAYED_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 50, 30)
        sched.cycle()
        sched.setlive_last_poll["2026-12-01/0930"] = time.time()
        srv.now_yangon = lambda: dt(2026, 12, 1, 10, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 3)
        # Last fetch was just now (real clock): the hourly sweep must
        # not fire at 10:30.
        srv.now_yangon = lambda: dt(2026, 12, 1, 10, 30, 30)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 3)
        self.assertIsNone(self._slot(sched, "0930"))

    def test_hourly_sweep_skipped_when_nothing_fillable(self):
        # No fillable slot (both slots already have SetLive numbers) ->
        # no history call at all, even with last fetch never.
        # (v1.3.2: a tick-only slot IS fillable past slot+20min, so the
        # records here carry the live override, not just the tick.)
        sched = self._sched(dt(2026, 12, 1, 10, 30, 30))
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        srv.apply_setlive_override(sched.state, "2026-12-01", "0930",
                                   "79", "96", dt(2026, 12, 1, 9, 48))
        srv.record_slot(sched.state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        srv.apply_setlive_override(sched.state, "2026-12-01", "1400",
                                   "91", "00", dt(2026, 12, 1, 14, 18))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 0)

    def test_history_backfill_due_predicate(self):
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        # Startup, fillable slot, never fetched -> due.
        self.assertTrue(sched._history_backfill_due(
            dt(2026, 12, 1, 9, 42, 30), 9 * 3600 + 42 * 60 + 30, "2026-12-01"))
        # Fetched just now -> not due.
        sched.setlive_history_last = time.time()
        self.assertFalse(sched._history_backfill_due(
            dt(2026, 12, 1, 9, 42, 30), 9 * 3600 + 42 * 60 + 30, "2026-12-01"))
        # An hour later -> due again.
        sched.setlive_history_last = time.time() - 3601
        self.assertTrue(sched._history_backfill_due(
            dt(2026, 12, 1, 10, 42), 10 * 3600 + 42 * 60, "2026-12-01"))
        # A tick-only slot is NOT due before slot+20min (the live poll
        # is still running and history is still "--" under the Free
        # delay) ...
        sched.setlive_history_last = 0.0
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        self.assertFalse(sched._history_backfill_due(
            dt(2026, 12, 1, 9, 45), 9 * 3600 + 45 * 60, "2026-12-01"))
        # ... but IS due once the live window has closed (v1.3.2
        # upgrade path).
        self.assertTrue(sched._history_backfill_due(
            dt(2026, 12, 1, 10, 42), 10 * 3600 + 42 * 60, "2026-12-01"))
        # Slot upgraded to the SetLive numbers -> not due.
        srv.apply_setlive_override(sched.state, "2026-12-01", "0930",
                                   "79", "96", dt(2026, 12, 1, 10, 42))
        self.assertFalse(sched._history_backfill_due(
            dt(2026, 12, 1, 10, 42), 10 * 3600 + 42 * 60, "2026-12-01"))
        # Auth failures -> not due.
        sched.setlive_history_auth_failed = True
        self.assertFalse(sched._history_backfill_due(
            dt(2026, 12, 1, 10, 42), 10 * 3600 + 42 * 60, "2026-12-01"))
        sched.setlive_history_auth_failed = False
        sched.setlive_auth_failed = True
        self.assertFalse(sched._history_backfill_due(
            dt(2026, 12, 1, 10, 42), 10 * 3600 + 42 * 60, "2026-12-01"))

    def test_no_key_mode(self):
        self.history_payload = REAL_HISTORY_PAYLOAD
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30), key=None)
        sched.cycle()
        self.assertEqual(len(self.history_calls), 0)
        self.assertIsNone(self._slot(sched, "0930"))

    def test_history_401_disables_only_history(self):
        srv.fetch_setlive_history = lambda key, timeout=10: (
            None, "HTTP 401", 401)
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertTrue(sched.setlive_history_auth_failed)
        self.assertFalse(sched.setlive_auth_failed)
        # A second cycle makes no further history attempts.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 43)
        calls = []

        def _count(key, timeout=10):
            calls.append(key)
            return (None, "HTTP 401", 401)

        srv.fetch_setlive_history = _count
        sched.cycle()
        self.assertEqual(len(calls), 0)
        # The live 2D override still works at 14:15 (v1.3.2 window
        # [slot+15min, slot+20min]) despite the history auth failure.
        srv.fetch_setlive = lambda key, timeout=10: (
            {"data": {"internet_200": "91", "modern_200": "00"}},
            None, 200)
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 15, 30)
        sched.cycle()
        rec = self._slot(sched, "1400")
        self.assertEqual(rec["2d"], "91")
        self.assertEqual(rec["source"], "setlive")
        self.assertEqual(rec["modern_2d"], "00")

    def test_live_poll_cap_20(self):
        # With cap 20 the poll still runs at slot+19min (under the old
        # cap 12 it would not) and stops after slot+20min.
        srv.fetch_setlive = lambda key, timeout=10: (
            {"data": {"internet_930": "79", "modern_930": "96"}},
            None, 200)
        sched = self._sched(dt(2026, 12, 1, 9, 49, 30))
        sched.cycle()
        rec = self._slot(sched, "0930")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["source"], "setlive")
        # 1 x live poll + 1 x prices (0800 slot due).
        self.assertEqual(sched.state["setlive"]["calls"], 2)
        # 09:51 is past slot+20min: no further poll even with the gate
        # forced open.
        sched.setlive_done.clear()
        sched.setlive_last_poll["2026-12-01/0930"] = time.time() - 61
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 51, 0)
        sched.cycle()
        self.assertEqual(sched.state["setlive"]["calls"], 2)


class AppDisplayMirrorTests(unittest.TestCase):
    """Python mirror of the Kotlin derivation for the v1.4.7 app change
    (ServerApi.fetchSlots inclusion + CapturedSlot texts). The mirror
    must stay in sync with ServerApi.kt / MainActivity.kt; if either
    side changes, update the other."""

    @staticmethod
    def fetch_slots_include(rec):
        # Mirrors ServerApi.fetchSlots: a slot is included when it has a
        # tick (set+value) OR carries SetLive numbers.
        set_v = rec.get("set")
        val_v = rec.get("value")
        modern = rec.get("modern_2d") or None
        setlive = rec.get("setlive_2d") or None
        if (set_v is None or val_v is None) and setlive is None and modern is None:
            return None
        return {"set": set_v, "value": val_v, "modern2d": modern,
                "setlive2d": setlive, "source": rec.get("source"),
                "twoD": rec.get("2d")}

    @staticmethod
    def slot_texts(slot):
        # Mirrors CapturedSlot.twoD / modernText / internetText.
        two_d = slot.get("twoD")
        if two_d is None:
            if slot.get("set") is not None and slot.get("value") is not None:
                two_d = srv.calculate_2d(slot["set"], slot["value"])
            else:
                two_d = "--"
        internet2d = (slot.get("setlive2d")
                      if slot.get("source") in ("setlive", "setlive-history")
                      else None)
        return {"modern": slot.get("modern2d") or "--",
                "internet": internet2d or two_d,
                "twoD": two_d}

    def _texts(self, rec):
        slot = self.fetch_slots_include(rec)
        self.assertIsNotNone(slot)
        return self.slot_texts(slot)

    def test_backfilled_record_displays_modern_and_internet(self):
        rec = {"set": None, "value": None, "2d": "79",
               "setlive_2d": "79", "modern_2d": "96",
               "source": "setlive-history", "backfilled": True}
        self.assertEqual(self._texts(rec),
                         {"modern": "96", "internet": "79", "twoD": "79"})

    def test_tick_record_shows_own_2d(self):
        rec = {"set": 1470.80, "value": 4109.24, "2d": "09",
               "setlive_2d": None, "modern_2d": None}
        self.assertEqual(self._texts(rec),
                         {"modern": "--", "internet": "09", "twoD": "09"})

    def test_live_override_record(self):
        rec = {"set": 1470.80, "value": 4109.24, "2d": "79",
               "setlive_2d": "79", "modern_2d": "96", "source": "setlive"}
        self.assertEqual(self._texts(rec),
                         {"modern": "96", "internet": "79", "twoD": "79"})

    def test_tickless_record_without_setlive_fields_is_skipped(self):
        rec = {"set": None, "value": None, "2d": None,
               "setlive_2d": None, "modern_2d": None}
        self.assertIsNone(self.fetch_slots_include(rec))

    def test_unknown_source_ignores_setlive2d_for_internet(self):
        rec = {"set": 1470.80, "value": 4109.24, "2d": "09",
               "setlive_2d": "79", "modern_2d": "96", "source": "tick"}
        # The Modern column still shows the stored value, but Internet
        # falls back to the slot's own 2d unless the source is
        # setlive-family.
        self.assertEqual(self._texts(rec),
                         {"modern": "96", "internet": "09", "twoD": "09"})

    def test_closing_slot_unchanged(self):
        rec = {"set": 1465.18, "value": 29998.63, "2d": "88"}
        self.assertEqual(self._texts(rec),
                         {"modern": "--", "internet": "88", "twoD": "88"})


class PricesUsdParsingTests(unittest.TestCase):
    """v1.3.1: the live Dec 1 14:18 fetch parsed gold (buy 10170000.0 /
    sell 10270000.0) but usd_mmk came back null and grade null — the
    /market-prices currencies layout differs from every shape v1.3
    tried. These mock layouts cover the plausible variants; the debug
    log line (test_debug_log_line) reveals the exact shape on the next
    deploy if USD still misses."""

    def _usd(self, payload):
        return srv.extract_prices(payload)["usd_mmk"]

    def test_dict_keyed_bare_number(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"USD": 5420}}}), 5420)

    def test_dict_keyed_rate_dict(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"USD": {"rate": 5420}}}}), 5420)

    def test_dict_keyed_buy_sell_prefers_sell(self):
        # v1.3.3: usd_mmk is the SELL price (was buy 5400).
        self.assertEqual(self._usd(
            {"data": {"currencies": {"USD": {"buy": 5400, "sell": 5440}}}}),
            5440)

    def test_list_code_rate(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"code": "USD", "rate": 5420},
                                     {"code": "THB", "rate": 150}]}}), 5420)

    def test_list_code_buy_sell(self):
        # v1.3.3: sell preferred (was buy 5400).
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"code": "USD", "buy": 5400,
                                      "sell": 5440}]}}), 5440)

    def test_list_currency_code_key(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"currency_code": "USD",
                                      "buy": 5400}]}}), 5400)

    def test_list_us_dollar_name(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"name": "US Dollar",
                                      "rate": 5420}]}}), 5420)

    def test_list_usdmmk_code(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"code": "USDMMK",
                                      "rate": 5420}]}}), 5420)

    def test_string_with_commas(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"USD": "5,420"}}}), 5420.0)

    def test_flat_dict_value(self):
        # v1.3.3: sell preferred (was buy 5400).
        self.assertEqual(self._usd(
            {"data": {"USD": {"buy": 5400, "sell": 5440}}}), 5440)

    def test_flat_number(self):
        self.assertEqual(self._usd({"data": {"usd": 5420}}), 5420)

    def test_currencies_items_key(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"items": [{"code": "USD",
                                                "rate": 5420}]}}}), 5420)

    def test_missing_usd_stays_null(self):
        self.assertIsNone(self._usd(
            {"data": {"currencies": [{"code": "EUR", "rate": 6000},
                                     {"code": "THB", "rate": 150}]}}))

    def test_fx_container_key(self):
        self.assertEqual(self._usd({"data": {"fx": {"USD": 5420}}}), 5420)

    def test_single_item_dict_container(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"code": "USD", "buy": 5400}}}), 5400)

    def test_mmk_rate_key(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": {"USD": {"mmk": 5420}}}}), 5420)

    def test_exchange_rates_key(self):
        self.assertEqual(self._usd(
            {"data": {"exchange_rates": {"USD": 5420}}}), 5420)

    def test_root_level_currencies(self):
        self.assertEqual(self._usd(
            {"currencies": [{"code": "USD", "rate": 5420}]}), 5420)

    def test_exact_code_beats_substring(self):
        self.assertEqual(self._usd(
            {"data": {"currencies": [{"code": "USDX", "rate": 9999},
                                     {"code": "USD", "rate": 5420}]}}), 5420)

    def test_grade_from_purity(self):
        out = srv.extract_prices({"data": {"gold": {
            "buy": 10170000, "sell": 10270000, "purity": "16 Pe Ye"}}})
        self.assertEqual(out["gold"]["grade"], "16 Pe Ye")
        self.assertEqual(out["gold"]["buy"], 10170000)

    def test_grade_burmese_label(self):
        out = srv.extract_prices({"data": {"gold": {
            "buy": 10170000, "sell": 10270000, "label": "16ပဲရည်"}}})
        self.assertEqual(out["gold"]["grade"], "16ပဲရည်")

    def test_grade_numeric(self):
        out = srv.extract_prices({"data": {"gold": {
            "buy": 10170000, "sell": 10270000, "grade": 16}}})
        self.assertEqual(out["gold"]["grade"], "16 Pe Ye")

    def test_grade_sibling_field(self):
        out = srv.extract_prices({"data": {
            "gold": {"buy": 10170000, "sell": 10270000},
            "gold_grade": "16 Pe Ye"}})
        self.assertEqual(out["gold"]["grade"], "16 Pe Ye")

    def test_grade_missing_keeps_values_live_shape(self):
        # The live Dec 1 14:18 shape: values parse, grade null.
        out = srv.extract_prices({"data": {"gold": {
            "buy": 10170000, "sell": 10270000}}})
        self.assertIsNone(out["gold"]["grade"])
        self.assertEqual(out["gold"]["buy"], 10170000.0)
        self.assertEqual(out["gold"]["sell"], 10270000.0)
        self.assertIsNone(out["usd_mmk"])

    def test_gold_flat_dict_container(self):
        out = srv.extract_prices({"data": {"gold": {
            "buy": 10170000, "sell": 10270000}}})
        self.assertIsNotNone(out["gold"])
        self.assertEqual(out["gold"]["buy"], 10170000.0)

    def test_gold_comma_strings(self):
        out = srv.extract_prices({"data": {"gold": {
            "buy": "10,170,000", "sell": "10,270,000"}}})
        self.assertEqual(out["gold"]["buy"], 10170000.0)
        self.assertEqual(out["gold"]["sell"], 10270000.0)

    def test_debug_log_line(self):
        import io
        from contextlib import redirect_stdout
        payload = {"result": 1, "data": {
            "myanmar_gold": [{"code": "16peye", "buy": 7650000}],
            "currencies": [{"code": "USD", "buy": 5420}]}}
        buf = io.StringIO()
        with redirect_stdout(buf):
            srv._log_prices_shape(payload, "0800")
        line = buf.getvalue()
        self.assertIn("SetLive prices slot 0800", line)
        self.assertIn("currencies", line)
        self.assertIn("USD", line)
        self.assertIn("myanmar_gold", line)
        # A payload with no data dict must not crash.
        buf = io.StringIO()
        with redirect_stdout(buf):
            srv._log_prices_shape({"result": 1}, "0800")
        self.assertIn("no data dict", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
