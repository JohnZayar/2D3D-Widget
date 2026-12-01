#!/usr/bin/env python3
"""Tests for my2d-server v1.3.2 (Free-credit patch: live poll starts at
slot+15min, Sat/Sun skipped, closed-day stop, history upgrades
tick-only opening slots) + v1.2/v1.3/v1.3.1 regressions (run the full
suite — the window change moved several v1.2/v1.3.1 expectations).

Run:  python3 tests/test_server_v132.py
Stdlib only. Imports server/server.py by file path; network functions
are monkeypatched, so no real HTTP is ever made.
"""

import importlib.util
import os
import tempfile
import time
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v132", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


# Dec 1 2026 is a Tuesday; Dec 5 a Saturday, Dec 6 a Sunday,
# Dec 7 a Monday (verified with datetime.weekday()).
assert dt(2026, 12, 1, 0, 0).weekday() == 1
assert dt(2026, 12, 5, 0, 0).weekday() == 5
assert dt(2026, 12, 6, 0, 0).weekday() == 6
assert dt(2026, 12, 7, 0, 0).weekday() == 0


class V132SchedulerMixin:
    """Scheduler harness shared by the v1.3.2 tests (mirrors the v1.3.1
    setUp: no real network anywhere)."""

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
        # tick capture unless the test pre-records one.
        srv.fetch_live_set_index_fresh = lambda live_data=None, live_source=None: (None, "blocked")
        srv.fetch_and_freeze = lambda state, now: None  # no GLO network
        srv.fetch_setlive_3d = lambda key, timeout=10: ({"data": {}}, None, 200)
        srv.fetch_setlive_prices = lambda key, timeout=10: ({"data": {}}, None, 200)
        self.history_calls = []
        self.history_payload = {"data": []}
        srv.fetch_setlive_history = self._fake_history
        self.setlive_calls = []
        self.setlive_payload = {"data": {"internet_930": "79", "modern_930": "96",
                                         "internet_200": "91", "modern_200": "00"}}
        srv.fetch_setlive = self._fake_setlive

    def _fake_history(self, key, timeout=10):
        self.history_calls.append(key)
        return (self.history_payload, None, 200)

    def _fake_setlive(self, key, timeout=10):
        self.setlive_calls.append(key)
        return (self.setlive_payload, None, 200)

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        return srv.Scheduler(self.state_path, poll_seconds=30, setlive_key=key)

    def _slot(self, sched, key, date="2026-12-01"):
        return srv.get_slot(sched.state, date, key)

    def _force_poll_gate_open(self, sched, date, key):
        sched.setlive_last_poll["%s/%s" % (date, key)] = time.time() - 61


class PollWindowTests(V132SchedulerMixin, unittest.TestCase):
    def test_no_poll_before_slot_plus_15(self):
        # 09:30 (slot), 09:35 and 09:44 are all before the poll starts
        # (slot+15min, v1.3.2) — the Free answer is still "--" there
        # and polling would only burn credits.
        for when in (dt(2026, 12, 1, 9, 30, 30), dt(2026, 12, 1, 9, 35),
                     dt(2026, 12, 1, 9, 44, 30), dt(2026, 12, 1, 14, 0, 30),
                     dt(2026, 12, 1, 14, 10)):
            sched = self._sched(when)
            sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)

    def test_poll_runs_at_plus_15_to_plus_20(self):
        # "--" payload so the poll never lands: one call per cycle
        # inside [slot+15min, slot+20min], none at slot+20min+30s.
        self.setlive_payload = {"data": {"internet_930": "--",
                                         "modern_930": "--"}}
        for when in (dt(2026, 12, 1, 9, 45, 30), dt(2026, 12, 1, 9, 49, 30),
                     dt(2026, 12, 1, 9, 50, 0)):
            sched = self._sched(when)
            sched.cycle()
        self.assertEqual(len(self.setlive_calls), 3)
        sched = self._sched(dt(2026, 12, 1, 9, 50, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 3)

    def test_poll_stops_after_override_lands(self):
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        self.assertEqual(self._slot(sched, "0930")["2d"], "79")
        # 09:46:30 — the slot is done, so no second poll even with the
        # 60s gate forced open.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 46, 30)
        self._force_poll_gate_open(sched, "2026-12-01", "0930")
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        # 09:49:30 — still done, still silent.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 49, 30)
        self._force_poll_gate_open(sched, "2026-12-01", "0930")
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)

    def test_window_call_budget(self):
        # Minute-by-minute simulation of the 09:30 window: the Free
        # answer says "--" until 09:48 (delay), values from 09:48.
        # Expect exactly 4 live polls (09:45, 09:46, 09:47, 09:48) —
        # the v1.3.1 window [slot, slot+20min] needed ~19.
        def _fake(key, timeout=10):
            self.setlive_calls.append(key)
            if srv.now_yangon() >= dt(2026, 12, 1, 9, 48):
                return ({"data": {"internet_930": "79",
                                  "modern_930": "96"}}, None, 200)
            return ({"data": {"internet_930": "--",
                              "modern_930": "--"}}, None, 200)

        srv.fetch_setlive = _fake
        sched = self._sched(dt(2026, 12, 1, 9, 44))
        # Tick capture succeeded (pre-recorded): the backfill must stay
        # silent while the live poll is still running.
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        for minute in range(44, 52):
            srv.now_yangon = lambda m=minute: dt(2026, 12, 1, 9, m, 30)
            self._force_poll_gate_open(sched, "2026-12-01", "0930")
            sched.cycle()
        self.assertEqual(len(self.setlive_calls), 4)
        self.assertEqual(len(self.history_calls), 0)
        self.assertEqual(self._slot(sched, "0930")["2d"], "79")
        self.assertEqual(self._slot(sched, "0930")["source"], "setlive")
        # Shared counter: 4 live + 1 prices (0800 slot, first cycle).
        self.assertEqual(sched.state["setlive"]["calls"], 5)


class WeekendSkipTests(V132SchedulerMixin, unittest.TestCase):
    def test_saturday_no_2d_polls(self):
        self.assertEqual(dt(2026, 12, 5, 0, 0).weekday(), 5)
        sched = self._sched(dt(2026, 12, 5, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(len(self.history_calls), 0)
        srv.now_yangon = lambda: dt(2026, 12, 5, 14, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(len(self.history_calls), 0)

    def test_sunday_no_2d_polls(self):
        self.assertEqual(dt(2026, 12, 6, 0, 0).weekday(), 6)
        sched = self._sched(dt(2026, 12, 6, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(len(self.history_calls), 0)
        srv.now_yangon = lambda: dt(2026, 12, 6, 14, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(len(self.history_calls), 0)

    def test_monday_polls_again(self):
        self.assertEqual(dt(2026, 12, 7, 0, 0).weekday(), 0)
        sched = self._sched(dt(2026, 12, 7, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        self.assertEqual(self._slot(sched, "0930", "2026-12-07")["2d"], "79")


class ClosedDayTests(V132SchedulerMixin, unittest.TestCase):
    def test_extract_closed_flag(self):
        ext = srv.extract_setlive_slot(
            {"data": {"is_close_day": True, "internet_930": "--"}}, "0930")
        self.assertTrue(ext["closed"])
        ext = srv.extract_setlive_slot(
            {"data": {"is_holiday": "true", "internet_930": "--"}}, "0930")
        self.assertTrue(ext["closed"])
        ext = srv.extract_setlive_slot(
            {"data": {"is_holiday": 1, "internet_930": "--"}}, "0930")
        self.assertTrue(ext["closed"])
        ext = srv.extract_setlive_slot(
            {"data": {"is_close_day": False, "is_holiday": False,
                      "internet_930": "79"}}, "0930")
        self.assertFalse(ext["closed"])
        self.assertEqual(ext["internet"], "79")
        ext = srv.extract_setlive_slot(
            {"data": {"internet_930": "79"}}, "0930")
        self.assertFalse(ext["closed"])

    def test_extract_history_closed_flag(self):
        payload = {"data": [{"internet_930": "--", "modern_930": "--",
                             "is_close_day": True, "date": "2026-12-01"}]}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertTrue(out["closed"])
        # A wrong-day row with the flag set must not mark today closed.
        payload = {"data": [{"internet_930": "--", "modern_930": "--",
                             "is_close_day": True, "date": "2026-11-30"}]}
        out = srv.extract_setlive_history(payload, "2026-12-01")
        self.assertFalse(out["closed"])

    def test_live_answer_closed_stops_the_day(self):
        self.setlive_payload = {"data": {"is_close_day": True,
                                         "internet_930": "--",
                                         "modern_930": "--"}}
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        self.assertEqual(sched.setlive_closed_day, "2026-12-01")
        # 14:15 — the second window never runs.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 1)
        self.assertEqual(len(self.history_calls), 0)
        self.assertIsNone(self._slot(sched, "0930"))

    def test_history_answer_closed_stops_the_day(self):
        # A closed day's history row carries "--" values (no draw).
        self.history_payload = {"data": [{
            "internet_930": "--", "modern_930": "--",
            "internet_200": "--", "modern_200": "--",
            "is_close_day": True, "date": "2026-12-01"}]}
        sched = self._sched(dt(2026, 12, 1, 9, 42, 30))
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        self.assertEqual(sched.setlive_closed_day, "2026-12-01")
        self.assertIsNone(self._slot(sched, "0930"))
        # 09:45 and 14:15 — no live poll, no further history calls.
        srv.now_yangon = lambda: dt(2026, 12, 1, 9, 45, 30)
        sched.cycle()
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 15, 30)
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 0)
        self.assertEqual(len(self.history_calls), 1)

    def test_closed_flag_is_per_day(self):
        self.setlive_payload = {"data": {"is_close_day": True,
                                         "internet_930": "--"}}
        sched = self._sched(dt(2026, 12, 1, 9, 45, 30))
        sched.cycle()
        self.assertEqual(sched.setlive_closed_day, "2026-12-01")
        # Next day, normal answer: the poll runs again.
        self.setlive_payload = {"data": {"internet_930": "79",
                                         "modern_930": "96"}}
        srv.now_yangon = lambda: dt(2026, 12, 2, 9, 45, 30)
        sched.cycle()
        self.assertEqual(len(self.setlive_calls), 2)
        self.assertEqual(self._slot(sched, "0930", "2026-12-02")["2d"], "79")


class SlotNeedsHistoryTests(unittest.TestCase):
    def _state(self):
        return srv.empty_state()

    def _needs(self, state, key, when):
        return srv._slot_needs_history(
            state, "2026-12-01", key,
            when.hour * 3600 + when.minute * 60 + when.second)

    def test_null_slot_needs_history_from_plus_12(self):
        state = self._state()
        self.assertFalse(self._needs(state, "0930", dt(2026, 12, 1, 9, 41, 59)))
        self.assertTrue(self._needs(state, "0930", dt(2026, 12, 1, 9, 42, 2)))
        self.assertTrue(self._needs(state, "0930", dt(2026, 12, 1, 10, 15, 30)))

    def test_tick_only_needs_history_from_plus_20(self):
        state = self._state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        self.assertFalse(self._needs(state, "0930", dt(2026, 12, 1, 9, 45)))
        self.assertFalse(self._needs(state, "0930", dt(2026, 12, 1, 9, 49, 59)))
        self.assertTrue(self._needs(state, "0930", dt(2026, 12, 1, 9, 50, 2)))
        self.assertTrue(self._needs(state, "0930", dt(2026, 12, 1, 10, 15, 30)))

    def test_overridden_slot_never_needs_history(self):
        state = self._state()
        srv.record_slot(state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        srv.apply_setlive_override(state, "2026-12-01", "0930", "79", "96",
                                   dt(2026, 12, 1, 9, 48))
        self.assertFalse(self._needs(state, "0930", dt(2026, 12, 1, 9, 50, 30)))
        self.assertFalse(self._needs(state, "0930", dt(2026, 12, 1, 12, 0)))


class TickUpgradeSchedulerTests(V132SchedulerMixin, unittest.TestCase):
    def test_dec1_1400_upgrades_after_deploy(self):
        # The exact Dec 1 14:00 case: tick captured 00 at 14:00:02,
        # history has the SetLive numbers (91/00) — the startup sweep
        # (or the @20 retry) upgrades the record in place.
        sched = self._sched(dt(2026, 12, 1, 14, 20, 30))
        srv.record_slot(sched.state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        self.history_payload = {"data": [{
            "internet_930": "79", "modern_930": "96",
            "internet_200": "91", "modern_200": "00",
            "date": "2026-12-01"}]}
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        rec = self._slot(sched, "1400")
        self.assertEqual(rec["2d"], "91")
        self.assertEqual(rec["setlive_2d"], "91")
        self.assertEqual(rec["modern_2d"], "00")
        self.assertEqual(rec["tick_2d"], "00")
        self.assertEqual(rec["set"], 1465.20)
        self.assertEqual(rec["value"], 34940.94)
        self.assertEqual(rec["capturedAt"], "14:00:02")
        self.assertEqual(rec["source"], "setlive-history")
        self.assertTrue(rec["backfilled"])

    def test_no_upgrade_before_slot_plus_20(self):
        # The LIVE payload must be "--" here: at 14:15:30 the live poll
        # is in its window and WOULD legitimately override a tick with
        # real values. The question is only whether the BACKFILL
        # upgrades before slot+20min — it must not.
        self.setlive_payload = {"data": {"internet_200": "--",
                                         "modern_200": "--"}}
        sched = self._sched(dt(2026, 12, 1, 14, 15, 30))
        # 0930 already has its SetLive numbers, so it cannot trigger a
        # backfill call — the only question is whether 1400 (tick-only,
        # before slot+20min) triggers one.
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        srv.apply_setlive_override(sched.state, "2026-12-01", "0930", "79",
                                   "96", dt(2026, 12, 1, 9, 48))
        srv.record_slot(sched.state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        self.history_payload = {"data": [{
            "internet_200": "91", "modern_200": "00",
            "date": "2026-12-01"}]}
        sched.cycle()
        # The live poll is in its window (mocked empty answer), but the
        # backfill must not run before slot+20min.
        self.assertEqual(len(self.setlive_calls), 1)
        self.assertEqual(len(self.history_calls), 0)
        rec = self._slot(sched, "1400")
        self.assertEqual(rec["2d"], "00")
        self.assertNotIn("setlive_2d", rec)

    def test_upgrade_via_startup_sweep(self):
        # Server (re)starts at 15:30 with 14:00 still tick-only: the
        # startup sweep upgrades it in one history call.
        sched = self._sched(dt(2026, 12, 1, 15, 30))
        srv.record_slot(sched.state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        self.history_payload = {"data": [{
            "internet_200": "91", "modern_200": "00",
            "date": "2026-12-01"}]}
        sched.cycle()
        self.assertEqual(len(self.history_calls), 1)
        rec = self._slot(sched, "1400")
        self.assertEqual(rec["2d"], "91")
        self.assertEqual(rec["source"], "setlive-history")

    def test_closing_slot_never_upgraded(self):
        sched = self._sched(dt(2026, 12, 1, 12, 20, 30))
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        srv.record_slot(sched.state, "2026-12-01", "1201", 1465.18, 29998.63,
                        "12:01:09")
        self.history_payload = {"data": [{
            "internet_930": "79", "modern_930": "96",
            "date": "2026-12-01"}]}
        sched.cycle()
        # 0930 is upgraded; 1201 (closing slot) is untouched by the
        # backfill even though it is tick-only.
        self.assertEqual(self._slot(sched, "0930")["2d"], "79")
        rec1201 = self._slot(sched, "1201")
        self.assertEqual(rec1201["2d"], "88")
        self.assertNotIn("setlive_2d", rec1201)
        self.assertNotIn("source", rec1201)

    def test_already_overridden_never_upgraded(self):
        sched = self._sched(dt(2026, 12, 1, 14, 20, 30))
        # Both opening slots already have their SetLive numbers, so no
        # backfill call may fire at all.
        srv.record_slot(sched.state, "2026-12-01", "0930", 1470.80, 4109.24,
                        "09:30:02")
        srv.apply_setlive_override(sched.state, "2026-12-01", "0930", "79",
                                   "96", dt(2026, 12, 1, 9, 48))
        srv.record_slot(sched.state, "2026-12-01", "1400", 1465.20, 34940.94,
                        "14:00:02")
        srv.apply_setlive_override(sched.state, "2026-12-01", "1400",
                                   "91", "00", dt(2026, 12, 1, 14, 18))
        # History now claims a DIFFERENT value — it must not win.
        self.history_payload = {"data": [{
            "internet_200": "42", "modern_200": "18",
            "date": "2026-12-01"}]}
        sched.cycle()
        self.assertEqual(len(self.history_calls), 0)
        rec = self._slot(sched, "1400")
        self.assertEqual(rec["2d"], "91")
        self.assertEqual(rec["source"], "setlive")


class AppDisplayMirrorTests(unittest.TestCase):
    """Python mirror of the Kotlin derivation for the v1.4.7 app
    (ServerApi.fetchSlots inclusion + CapturedSlot texts) — the
    v1.3.2 upgraded tick record must display exactly like a live
    override. Mirrors the v1.3.1 mirror tests; if either side changes,
    update the other."""

    @staticmethod
    def fetch_slots_include(rec):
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

    def test_upgraded_tick_record_displays_like_live_override(self):
        rec = {"set": 1465.20, "value": 34940.94, "2d": "91",
               "tick_2d": "00", "setlive_2d": "91", "modern_2d": "00",
               "source": "setlive-history", "backfilled": True,
               "capturedAt": "14:00:02"}
        slot = self.fetch_slots_include(rec)
        self.assertIsNotNone(slot)
        self.assertEqual(self.slot_texts(slot),
                         {"modern": "00", "internet": "91", "twoD": "91"})

    def test_tick_only_record_shows_tick_numbers(self):
        rec = {"set": 1465.20, "value": 34940.94, "2d": "00",
               "capturedAt": "14:00:02"}
        slot = self.fetch_slots_include(rec)
        self.assertIsNotNone(slot)
        self.assertEqual(self.slot_texts(slot),
                         {"modern": "--", "internet": "00", "twoD": "00"})


class PollConstantsTests(unittest.TestCase):
    def test_window_constants(self):
        self.assertEqual(srv.SETLIVE_POLL_START_MINUTES, 15)
        self.assertEqual(srv.SETLIVE_POLL_CAP_MINUTES, 20)
        self.assertEqual(srv.SETLIVE_POLL_INTERVAL_SECONDS, 60)
        # Six polls per slot at most: +15, +16, +17, +18, +19, +20.
        self.assertEqual(srv.SETLIVE_POLL_CAP_MINUTES
                         - srv.SETLIVE_POLL_START_MINUTES + 1, 6)

    def test_version(self):
        self.assertEqual(srv.VERSION, "1.3.3")


if __name__ == "__main__":
    unittest.main()
