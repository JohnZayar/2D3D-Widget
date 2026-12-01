#!/usr/bin/env python3
"""Tests for my2d-server v1.2 (SetLive opening-slot override) + v1.1 regressions.

Run:  python3 tests/test_server_v12.py
Stdlib only. Imports server/server.py by file path; network functions are
monkeypatched, so no real HTTP is ever made.
"""

import importlib.util
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


class SetliveParsingTests(unittest.TestCase):
    def test_flat_keys_0930(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79", "modern_930": "96"}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")
        self.assertIsNone(ext["status"])

    def test_flat_keys_1400(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_200": "42", "modern_200": "18"}}, "1400")
        self.assertEqual(ext["internet"], "42")
        self.assertEqual(ext["modern"], "18")

    def test_flat_keys_no_underscore(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet930": "79", "modern930": "96"}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")

    def test_nested_per_variant_dicts(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet": {"930": "79"}, "modern": {"930": "96"}}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")

    def test_list_of_round_objects(self):
        ext = srv.extract_setlive_slot(
            {"data": {"results": [{"slot": "930", "internet": "79", "modern": "96"},
                                  {"slot": "200", "internet": "11", "modern": "22"}]}},
            "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")

    def test_per_slot_dict_container(self):
        ext = srv.extract_setlive_slot(
            {"data": {"rounds": {"930": {"internet": "79", "modern": "96"}}}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "96")

    def test_held_dashes_ignored(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "--", "modern_930": "--"}}, "0930")
        self.assertIsNone(ext["internet"])
        self.assertIsNone(ext["modern"])
        self.assertFalse(srv.setlive_value_acceptable(ext))

    def test_int_and_single_digit_values(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": 79, "modern_930": "9"}}, "0930")
        self.assertEqual(ext["internet"], "79")
        self.assertEqual(ext["modern"], "09")

    def test_status_confirming_not_accepted(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79", "modern_930": "96",
                      "round_status": {"930": "confirming"}}}, "0930")
        self.assertEqual(ext["status"], "confirming")
        self.assertFalse(srv.setlive_value_acceptable(ext))

    def test_status_pending_not_accepted(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79",
                      "round_status": {"930": "pending"}}}, "0930")
        self.assertFalse(srv.setlive_value_acceptable(ext))

    def test_status_confirmed_accepted(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79",
                      "round_status": {"930": "confirmed"}}}, "0930")
        self.assertTrue(srv.setlive_value_acceptable(ext))

    def test_status_corrected_accepted(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79",
                      "round_status": {"930": "corrected"}}}, "0930")
        self.assertTrue(srv.setlive_value_acceptable(ext))

    def test_no_status_means_manual_update_accepted(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79", "modern_930": "96"}}, "0930")
        self.assertTrue(srv.setlive_value_acceptable(ext))

    def test_garbage_shapes_never_crash(self):
        for root in (None, {}, {"data": None}, {"data": "weird"},
                     {"data": {"internet_930": ["x"]}},
                     {"data": {"rounds": [{"slot": None}]}},
                     {"data": {"internet_930": {"nested": True}}},
                     {"meta": {"delay_minutes": 15}}):
            ext = srv.extract_setlive_slot(root, "0930")
            self.assertIsNone(ext["internet"])
            self.assertFalse(srv.setlive_value_acceptable(ext))

    def test_delay_indicator(self):
        ext = srv.extract_setlive_slot(
            {"meta": {"delay_minutes": 15}, "data": {"internet_930": "79"}}, "0930")
        self.assertEqual(ext["delay"], 15)

    def test_wrong_slot_not_matched(self):
        ext = srv.extract_setlive_slot(
            {"data": {"internet_200": "42", "modern_200": "18"}}, "0930")
        self.assertIsNone(ext["internet"])
        self.assertIsNone(ext["modern"])


class OverrideTests(unittest.TestCase):
    def test_override_keeps_tick_set_value(self):
        state = srv.empty_state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24, "09:30:02")
        self.assertEqual(state["slots"]["2026-12-01"]["0930"]["2d"], "09")
        changed = srv.apply_setlive_override(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 36))
        self.assertTrue(changed)
        rec = state["slots"]["2026-12-01"]["0930"]
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["set"], 1470.80)
        self.assertEqual(rec["value"], 4109.24)
        self.assertEqual(rec["tick_2d"], "09")
        self.assertEqual(rec["setlive_2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertEqual(rec["source"], "setlive")
        # Identical re-apply is a no-op.
        self.assertFalse(srv.apply_setlive_override(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 37)))
        # A corrected value updates the record.
        self.assertTrue(srv.apply_setlive_override(
            state, "2026-12-01", "0930", "80", "96", dt(2026, 12, 1, 9, 38)))
        self.assertEqual(rec["2d"], "80")
        self.assertEqual(rec["tick_2d"], "09")

    def test_override_creates_record_from_live_when_tick_missing(self):
        state = srv.empty_state()
        state["live"] = {"set": 1470.80, "value": 4109.24,
                         "updatedAt": "2026-12-01 09:35:00", "date": "2026-12-01"}
        changed = srv.apply_setlive_override(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 36))
        self.assertTrue(changed)
        rec = state["slots"]["2026-12-01"]["0930"]
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["set"], 1470.80)

    def test_override_without_record_or_live_does_nothing(self):
        state = srv.empty_state()
        self.assertFalse(srv.apply_setlive_override(
            state, "2026-12-01", "0930", "79", "96", dt(2026, 12, 1, 9, 36)))
        self.assertIsNone(srv.get_slot(state, "2026-12-01", "0930"))


class CreditTests(unittest.TestCase):
    def test_monthly_count_and_rollover(self):
        state = srv.empty_state()
        self.assertEqual(srv.note_setlive_call(state, dt(2026, 12, 1, 9, 30)), 1)
        self.assertEqual(srv.note_setlive_call(state, dt(2026, 12, 1, 9, 31)), 2)
        self.assertEqual(state["setlive"]["month"], "2026-12")
        # January resets the counter.
        self.assertEqual(srv.note_setlive_call(state, dt(2027, 1, 1, 9, 30)), 1)
        self.assertEqual(state["setlive"]["month"], "2027-01")

    def test_warning_at_400(self):
        import io
        from contextlib import redirect_stdout
        state = srv.empty_state()
        state["setlive"] = {"month": "2026-12", "calls": 399, "warned": False}
        buf = io.StringIO()
        with redirect_stdout(buf):
            srv.note_setlive_call(state, dt(2026, 12, 1, 9, 30))
        self.assertIn("credit warning", buf.getvalue())
        self.assertTrue(state["setlive"]["warned"])
        # Warning fires only once.
        buf = io.StringIO()
        with redirect_stdout(buf):
            srv.note_setlive_call(state, dt(2026, 12, 1, 9, 31))
        self.assertNotIn("credit warning", buf.getvalue())


class SchedulerSetliveTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_path = os.path.join(self.tmp, "state.json")
        # Save originals.
        self._orig = {}
        for name in ("now_yangon", "fetch_live_set_index",
                     "fetch_set_or_th_direct", "fetch_and_freeze",
                     "fetch_setlive", "fetch_setlive_3d",
                     "fetch_setlive_prices", "fetch_setlive_history"):
            self._orig[name] = getattr(srv, name)
        srv.fetch_and_freeze = lambda state, now: None  # no GLO network
        srv.fetch_set_or_th_direct = lambda url: None    # set.or.th blocked
        # v1.3 endpoints must not hit the network either (a real 401 here
        # would otherwise disable SetLive mid-test via the shared flag).
        srv.fetch_setlive_3d = lambda key, timeout=10: ({"data": {}}, None, 200)
        srv.fetch_setlive_prices = lambda key, timeout=10: ({"data": {}}, None, 200)
        # v1.3.1: the history backfill must not hit the network either.
        self.history_calls = []
        srv.fetch_setlive_history = self._fake_history
        self.setlive_calls = []
        self.setlive_payload = {"data": {"internet_930": "79", "modern_930": "96",
                                         "internet_200": "42", "modern_200": "18"}}
        srv.fetch_setlive = self._fake_setlive
        srv.fetch_live_set_index = lambda: ((1470.80, 4109.24), "settrade")

    def _fake_history(self, key, timeout=10):
        self.history_calls.append(key)
        return ({"data": []}, None, 200)

    def _fake_setlive(self, key, timeout=10):
        self.setlive_calls.append(key)
        return (self.setlive_payload, None, 200)

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        return srv.Scheduler(self.state_path, poll_seconds=30, setlive_key=key)

    def test_no_key_mode_is_v11_tick_only(self):
        sched = self._sched(dt(2026, 12, 1, 9, 30, 30), key=None)
        self.assertIsNone(sched.setlive_key)
        sched.cycle()
        rec = srv.get_slot(sched.state, "2026-12-01", "0930")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["2d"], "09")  # tick 2d stands
        self.assertNotIn("source", rec)
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(sched.state["setlive"]["calls"], 0)

    def test_setlive_overrides_tick_2d_in_window(self):
        # v1.3.2: the live poll window is [slot+15min, slot+20min]
        # (the Free answer is a 15-min-delayed snapshot).
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        rec = srv.get_slot(sched.state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "79")
        self.assertEqual(rec["tick_2d"], "09")
        self.assertEqual(rec["setlive_2d"], "79")
        self.assertEqual(rec["modern_2d"], "96")
        self.assertEqual(rec["source"], "setlive")
        self.assertEqual(len(self.setlive_calls), 1)
        # v1.3: the same cycle also fetches the 08:00 prices slot, so the
        # shared counter is 2 (1 x 2D poll + 1 x prices).
        self.assertEqual(sched.state["setlive"]["calls"], 2)

    def test_no_polling_outside_slot_windows(self):
        # v1.3.2: the window is [slot+15min, slot+20min]. Before the
        # slot (09:29), just after it but before the poll starts
        # (09:35, 14:05), and after slot+20min (10:30, 14:21) must not
        # poll. 12:05 is between slots.
        for when in (dt(2026, 12, 1, 9, 29, 0), dt(2026, 12, 1, 9, 35, 0),
                     dt(2026, 12, 1, 10, 30, 0), dt(2026, 12, 1, 12, 5, 0),
                     dt(2026, 12, 1, 13, 59, 0), dt(2026, 12, 1, 14, 5, 0),
                     dt(2026, 12, 1, 14, 21, 0)):
            sched = self._sched(when)
            sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)

    def test_poll_interval_gate_60s(self):
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        # Simulate a cycle 30s later: last poll was <60s ago -> skip.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 46, 0)
        # The slot is already done, so force the gate check instead: clear done.
        sched.setlive_done.clear()
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        # 61s after the first poll -> poll again.
        import time as _time
        stamp = "2026-12-01/0930"
        sched.setlive_last_poll[stamp] = _time.time() - 61
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 2)

    def test_tick_fallback_when_setlive_has_nothing(self):
        self.setlive_payload = {"data": {"internet_930": "--", "modern_930": "--"}}
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        rec = srv.get_slot(sched.state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "09")  # tick stands
        self.assertNotIn("source", rec)
        # v1.3: +1 for the 08:00 prices slot fetched in the same cycle.
        self.assertEqual(sched.state["setlive"]["calls"], 2)

    def test_auth_failure_disables_setlive(self):
        srv.fetch_setlive = lambda key, timeout=10: (None, "HTTP 401", 401)
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        self.assertTrue(sched.setlive_auth_failed)
        rec = srv.get_slot(sched.state, "2026-12-01", "0930")
        self.assertEqual(rec["2d"], "09")
        # A second cycle makes no further SetLive attempts.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 46, 0)
        calls = []

        def _count(key, timeout=10):
            calls.append(key)
            return (None, "HTTP 401", 401)

        srv.fetch_setlive = _count
        sched.cycle()
        self.assertEqual(len(calls), 0)

    def test_closing_slots_untouched_by_setlive(self):
        sched = self._sched(dt(2026, 12, 1, 12, 1, 10))
        sched.cycle()
        rec = srv.get_slot(sched.state, "2026-12-01", "1201")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["2d"], "09")
        self.assertNotIn("source", rec)
        self.assertEqual(len(self.setlive_calls), 0)


class V11RegressionTests(unittest.TestCase):
    def test_calculate_2d(self):
        self.assertEqual(srv.calculate_2d(1470.80, 4109.24), "09")
        self.assertEqual(srv.calculate_2d(1470.62, 14799.93), "29")
        self.assertEqual(srv.calculate_2d(1471.29, 100.0), "90")
        self.assertEqual(srv.calculate_2d(1500.00, 5.0), "05")

    def test_fresh_fallback_when_set_or_th_blocked(self):
        orig = srv.fetch_set_or_th_direct
        try:
            srv.fetch_set_or_th_direct = lambda url: None
            data, reason = srv.fetch_live_set_index_fresh(
                (1470.62, 14799.93), "settrade")
            self.assertEqual(data, (1470.62, 14799.93))
            self.assertIn("fallback", reason)
            # Blocked + no live data -> None.
            data, reason = srv.fetch_live_set_index_fresh(None, None)
            self.assertIsNone(data)
        finally:
            srv.fetch_set_or_th_direct = orig

    def test_fresh_fallback_when_set_or_th_stale(self):
        orig = srv.fetch_set_or_th_direct
        try:
            srv.fetch_set_or_th_direct = lambda url: ((1470.80, 4109.24), False)
            data, reason = srv.fetch_live_set_index_fresh(
                (1470.62, 14799.93), "settrade")
            self.assertEqual(data, (1470.62, 14799.93))
            self.assertIn("stale", reason)
        finally:
            srv.fetch_set_or_th_direct = orig

    def test_fresh_set_or_th_wins_when_fresh(self):
        orig = srv.fetch_set_or_th_direct
        try:
            srv.fetch_set_or_th_direct = lambda url: ((1470.80, 4109.24), True)
            data, reason = srv.fetch_live_set_index_fresh(
                (1470.62, 14799.93), "settrade")
            self.assertEqual(data, (1470.80, 4109.24))
            self.assertIn("set.or.th (fresh)", reason)
        finally:
            srv.fetch_set_or_th_direct = orig

    def test_is_new_session_data(self):
        self.assertTrue(srv.is_new_session_data(1.0, 2.0, None))
        self.assertFalse(srv.is_new_session_data(
            1470.67, 91925.09, {"set": 1470.67, "value": 91925.09}))
        self.assertTrue(srv.is_new_session_data(
            1470.80, 4109.24, {"set": 1470.67, "value": 91925.09}))

    def test_record_slot_first_wins(self):
        state = srv.empty_state()
        self.assertTrue(srv.record_slot(state, "2026-12-01", "0930",
                                        1470.80, 4109.24, "09:30:02"))
        self.assertFalse(srv.record_slot(state, "2026-12-01", "0930",
                                         1471.00, 9999.0, "09:31:00"))
        self.assertEqual(state["slots"]["2026-12-01"]["0930"]["set"], 1470.80)

    def test_previous_session_final(self):
        state = srv.empty_state()
        srv.record_slot(state, "2026-12-01", "1201", 1470.90, 50000.0, "12:01:05")
        srv.record_slot(state, "2026-11-30", "1630", 1470.67, 91925.09, "16:30:05")
        self.assertEqual(srv.previous_session_final(state, "2026-12-01", "1400")["set"], 1470.90)
        self.assertEqual(srv.previous_session_final(state, "2026-12-01", "0930")["set"], 1470.67)

    def test_cycle_records_0930_from_settrade_fallback(self):
        # v1.1 end-to-end: set.or.th blocked, settrade live -> slot captured.
        orig_now = srv.now_yangon
        orig_live = srv.fetch_live_set_index
        orig_orth = srv.fetch_set_or_th_direct
        orig_glo = srv.fetch_and_freeze
        try:
            srv.now_yangon = lambda: dt(2026, 12, 1, 9, 30, 30)
            srv.fetch_live_set_index = lambda: ((1470.62, 14799.93), "settrade")
            srv.fetch_set_or_th_direct = lambda url: None
            srv.fetch_and_freeze = lambda state, now: None
            with tempfile.TemporaryDirectory() as tmp:
                sched = srv.Scheduler(os.path.join(tmp, "state.json"),
                                      poll_seconds=30, setlive_key=None)
                sched.cycle()
                rec = srv.get_slot(sched.state, "2026-12-01", "0930")
                self.assertIsNotNone(rec)
                self.assertEqual(rec["2d"], "29")
        finally:
            srv.now_yangon = orig_now
            srv.fetch_live_set_index = orig_live
            srv.fetch_set_or_th_direct = orig_orth
            srv.fetch_and_freeze = orig_glo


if __name__ == "__main__":
    unittest.main(verbosity=2)
