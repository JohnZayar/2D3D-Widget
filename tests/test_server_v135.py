#!/usr/bin/env python3
"""Tests for my2d-server v1.3.5 (7 s live poll cycle) + regressions.

Run:  python3 tests/test_server_v135.py
Stdlib only. Imports server/server.py by file path; network functions
are monkeypatched, so no real HTTP is ever made.

Po (Dec 2 16:26-16:29): "Live seconds change very late, ~10 s behind"
-> first asked for a 5 s cycle, then corrected to 7 s ("7 seconds").
The live poll default is therefore 7 s in BOTH places (Scheduler
__init__ and argparse --poll-seconds). The app already fetches every
5 s, so no APK rebuild is needed. The draw-day GLO fast portals stay
at most every 30 s (gated on last_glo_fast_check) — a 7 s cycle must
not ~4x the Thai portal load. The 900 s non-draw-day GLO cadence is
unchanged.
"""

import importlib.util
import os
import re
import tempfile
import time
import unittest
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
SERVER_PATH = os.path.join(HERE, "..", "server", "server.py")

_spec = importlib.util.spec_from_file_location("my2d_server_v135", SERVER_PATH)
srv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(srv)

YANGON = srv.YANGON


def dt(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=YANGON)


class PollDefaultsTests(unittest.TestCase):
    def test_version(self):
        self.assertEqual(srv.VERSION, "1.3.5")

    def test_scheduler_default_poll_is_7s(self):
        with tempfile.TemporaryDirectory() as tmp:
            sched = srv.Scheduler(os.path.join(tmp, "state.json"))
            self.assertEqual(sched.poll_seconds, 7)

    def test_argparse_default_poll_is_7s(self):
        # main() is not importable-testable without starting the
        # server, so guard the default at the source: the
        # --poll-seconds line must say default=7.
        with open(SERVER_PATH, encoding="utf-8") as fh:
            src = fh.read()
        m = re.search(r'add_argument\("--poll-seconds", type=int, '
                      r'default=(\d+)\)', src)
        self.assertIsNotNone(m, "--poll-seconds argument not found")
        self.assertEqual(int(m.group(1)), 7)


class GloFastGateTests(unittest.TestCase):
    """The draw-day GLO fast branch: at most one portal hit per 30 s
    even though the live cycle is 7 s now."""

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
        srv.fetch_and_freeze = self._fake_glo
        srv.fetch_setlive_3d = lambda key, timeout=10: (
            {"data": {}}, None, 200)
        srv.fetch_setlive_prices = lambda key, timeout=10: (
            {"data": {}}, None, 200)
        srv.fetch_setlive_history = lambda key, timeout=10: (
            {"data": []}, None, 200)

    def _fake_glo(self, state, now):
        self.glo_calls.append(srv.fmt_dt(now))
        return None

    def tearDown(self):
        for name, fn in self._orig.items():
            setattr(srv, name, fn)

    def _sched(self, when, key="test-key"):
        srv.now_yangon = lambda: when
        # No poll_seconds arg: exercises the new 7 s default.
        return srv.Scheduler(self.state_path, setlive_key=key)

    def test_fast_portals_gated_to_30s_on_7s_cycle(self):
        # Dec 1 draw day, 14:35:00 — first cycle arms the fast branch.
        sched = self._sched(dt(2026, 12, 1, 14, 35, 0))
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)
        # One live cycle later (7 s): the gate must block — no 4x load.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 35, 7)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)
        # 29 s after the first hit: still blocked.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 35, 29)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)
        # 30 s after the first hit: the gate opens again.
        srv.now_yangon = lambda: dt(2026, 12, 1, 14, 35, 30)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 2)

    def test_non_draw_day_900s_gate_unchanged(self):
        # Dec 2 is not a draw day: the 15-min GLO cadence still
        # applies, one check per 900 s, unaffected by the 7 s cycle.
        sched = self._sched(dt(2026, 12, 2, 10, 0, 0))
        sched.last_glo_check = time.time() - 901
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)
        # Next 7 s cycle: still inside the 900 s window, no re-check.
        srv.now_yangon = lambda: dt(2026, 12, 2, 10, 0, 7)
        sched.cycle()
        self.assertEqual(len(self.glo_calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
