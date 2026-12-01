#!/usr/bin/env python3
"""
my2d-server — server-side fetcher for the Myanmar 2D app (v1.4.4+).

The phone app used to fetch the Thai SET index and the GLO lottery result
directly from the phone. That meant: a background service + notification on
the phone, exact alarms that MIUI can kill, slots missed whenever the app
wasn't running, and no opening the app at all without VPN.

This service runs on Outline-1 (behind 2dapi.23ledger.com) and does the
fetching instead, on a fixed schedule, storing everything on disk:
  - live SET index / trading Value (polled every ~30 s)
  - the four daily 2D slot captures (09:30 / 12:01 / 14:00 / 16:30 Yangon)
  - the Thai GLO 3D history (1st/16th draws, backfilled to ~6 entries)

The app reads from it when opened — no background service, no notification,
nothing missed, and it opens on plain mobile data (no VPN).

Python standard library ONLY (http.server + urllib + json). No pip packages.

API (all GET, JSON):
  /api/health              {"ok": true, "version": "1.0.0", "time": "..."}
  /api/live                {"set": 1467.12, "value": 54916.64,
                            "updatedAt": "2026-11-30 14:19:30", "date": "2026-11-30"}
  /api/slots?date=YYYY-MM-DD
                           {"date": "...", "slots": {
                               "0930": {"set":..,"value":..,"2d":"26","capturedAt":"09:30:41"} | null,
                               "1201": {...} | null,
                               "1400": {...} | null,
                               "1630": {...} | null}}
  /api/3d                  {"history": [{"date": "2026-11-16",
                            "firstPrize": "645654", "last3": "654"}]}  (newest first)

Fetch rules mirror the Android app exactly (SettradeRepository /
GloRepository, v1.4.2):
  - 2D formula: digit1 = last digit of SET's 2-decimal part,
    digit2 = last digit of Value's integer part.
  - Opening slots (09:30 / 14:00) accept ONLY a fresh-stamped set.or.th
    print ("Last Update" within 2 min of network time) AND only once the
    numbers are provably the new session's (trading Value changed vs the
    previous session's finals). First capture wins for the day.
  - v1.2: the opening slots' displayed 2d is then OVERRIDDEN by the
    SetLive feed (internet_* value, the same number every Myanmar 2D
    app shows) when it arrives, a few minutes after the slot. The
    tick-captured set/value stay in the record. No SetLive key ->
    tick-only, exactly like v1.1.
  - Closing slots (12:01 / 16:30) take the normal live fetch.
  - 3D: fast portals (Sanook / Kapook / Thairath, raced) first, official
    GLO POST as confirmation; backfill of past draws via GLO POST.

Run:  python3 server.py --port 8091 --state /root/my2d-server/state.json
Logs go to stdout (pm2 captures them).
"""

import argparse
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VERSION = "1.2.0"

# ---------------------------------------------------------------------------
# Time. Yangon (UTC+6:30) and Bangkok (UTC+7) have no DST, so fixed offsets
# are exact and need no tzdata on the server.
# ---------------------------------------------------------------------------
YANGON = timezone(timedelta(hours=6, minutes=30))
BANGKOK = timezone(timedelta(hours=7))


def now_yangon():
    return datetime.now(timezone.utc).astimezone(YANGON)


def now_bangkok():
    return datetime.now(timezone.utc).astimezone(BANGKOK)


def fmt_dt(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def fmt_date(dt):
    return dt.strftime("%Y-%m-%d")


def fmt_time(dt):
    return dt.strftime("%H:%M:%S")


def log(msg):
    print(f"[{fmt_dt(now_yangon())}] {msg}", flush=True)


# ---------------------------------------------------------------------------
# 2D formula (Models.kt calculate2D, mirrored exactly).
# ---------------------------------------------------------------------------
def calculate_2d(set_value, value):
    set_decimal = ("%.2f" % set_value).split(".")[1]
    digit1 = set_decimal[-1]
    value_int = ("%.2f" % value).split(".")[0]
    digit2 = value_int[-1]
    return digit1 + digit2


# ---------------------------------------------------------------------------
# SET index fetching (SettradeRepository.kt, mirrored).
# ---------------------------------------------------------------------------
SET_OR_TH_URL = "https://www.set.or.th/en/market/index/set/overview"
SETTRADE_URL = "https://www.settrade.com/th/equities/market-summary/overview"

MOBILE_UA = (
    "Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36"
)
WIN_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
PROXY_ALLORIGINS = "https://api.allorigins.win/raw?url="
PROXY_CODETABS = "https://api.codetabs.com/v1/proxy?quest="
PROXY_CORSPROXY = "https://corsproxy.io/?url="


def fetch_html(url, ua=MOBILE_UA, timeout=10):
    """Returns (http_code, body_text_or_None, date_header_or_None)."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", ua)
    req.add_header("Accept", "text/html,application/xhtml+xml")
    req.add_header("Accept-Language", "th-TH,th;q=0.9,en;q=0.8")
    req.add_header("Cache-Control", "no-cache, no-store, max-age=0")
    req.add_header("Pragma", "no-cache")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, body, resp.headers.get("Date")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = None
        return e.code, body, None
    except Exception:
        return None, None, None


def strip_tags(html):
    no_scripts = re.sub(r"(?is)<script.*?</script>", " ", html)
    no_styles = re.sub(r"(?is)<style.*?</style>", " ", no_scripts)
    no_tags = re.sub(r"<[^>]*>", " ", no_styles)
    no_tags = re.sub(r"&nbsp;", " ", no_tags, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", no_tags)


def parse_set_or_th(html):
    """Returns (set, value) or None."""
    text = strip_tags(html)
    m = re.search(r"\bSET\b", text)
    if not m:
        return None
    window = text[m.end():m.end() + 300]
    num_re = r"-?[0-9][0-9,]*\.[0-9]+"
    first = re.search(num_re, window)
    if not first:
        return None
    try:
        index = float(first.group(0).replace(",", ""))
    except ValueError:
        return None
    if index < 500 or index > 5000:
        return None
    vm = re.search(r"Value\s*\([^)]*Baht\)\D{0,10}([0-9][0-9,]*\.[0-9]+)", text)
    if not vm:
        return None
    try:
        value = float(vm.group(1).replace(",", ""))
    except ValueError:
        return None
    return (index, value)


def parse_settrade(html):
    """Returns (set, value) or None."""
    text = strip_tags(html)
    num_re = r"-?[0-9][0-9,]*\.[0-9]+"
    for m in re.finditer(r"\bSET\b", text):
        start = m.end()
        window = text[start:start + 700]
        numbers = []
        for nm in re.finditer(num_re, window):
            try:
                numbers.append(float(nm.group(0).replace(",", "")))
            except ValueError:
                pass
        if len(numbers) < 2:
            continue
        candidate = numbers[0]
        if candidate < 500 or candidate > 5000:
            continue
        return (candidate, max(numbers))
    return None


def is_fresh_print(html, now=None):
    """set.or.th prints its own 'Last Update' (Bangkok time). Fresh when the
    stamp is within 2 minutes of now; unknown stamp counts as fresh."""
    m = re.search(r"Last Update\s*([0-9]{1,2} [A-Za-z]{3} [0-9]{4} [0-9:]{8})", html)
    if not m:
        return True
    try:
        stamp = datetime.strptime(m.group(1), "%d %b %Y %H:%M:%S")
        stamp = stamp.replace(tzinfo=BANGKOK)
        ref = now or now_bangkok()
        return (ref - stamp).total_seconds() <= 120
    except Exception:
        return True


def fetch_set_or_th_direct(url):
    """Returns (data, fresh) or None. Two attempts, 1.2 s apart."""
    for attempt in range(2):
        try:
            code, html, _ = fetch_html(url, WIN_UA, timeout=10)
            if code and 200 <= code <= 299 and html and len(html) >= 5000:
                data = parse_set_or_th(html)
                if data is not None:
                    return (data, is_fresh_print(html))
        except Exception:
            pass
        if attempt == 0:
            time.sleep(1.2)
    return None


def try_fetch(url, parser):
    """Returns (data, error_str)."""
    try:
        code, html, _ = fetch_html(url, timeout=10)
        if code is None:
            return (None, "no response from %s" % url)
        if not 200 <= code <= 299:
            return (None, "HTTP %s from %s" % (code, url))
        if not html:
            return (None, "empty response from %s" % url)
        data = parser(html)
        if data is None:
            return (None, "could not parse SET data from %s (%d chars)" % (url, len(html)))
        return (data, None)
    except Exception as e:
        return (None, "%s: %s" % (type(e).__name__, e))


def fetch_live_set_index():
    """Mirror of SettradeRepository.fetchLiveSetIndex().
    Returns (data, source) or (None, reason)."""
    bust = int(time.time() * 1000)
    set_or_th_url = "%s?_cb=%d" % (SET_OR_TH_URL, bust)
    settrade_url = "%s?_cb=%d" % (SETTRADE_URL, bust)
    enc_orth = urllib.parse.quote(set_or_th_url, safe="")
    enc_trade = urllib.parse.quote(settrade_url, safe="")

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_orth = pool.submit(fetch_set_or_th_direct, set_or_th_url)
        f_trade = pool.submit(try_fetch, settrade_url, parse_settrade)
        orth = f_orth.result()
        trade, _trade_err = f_trade.result()

    if orth is not None and orth[1]:
        return (orth[0], "set.or.th (fresh)")
    if trade is not None:
        return (trade, "settrade")
    if orth is not None:
        return (orth[0], "set.or.th (stale)")

    attempts = [
        (set_or_th_url, parse_set_or_th, "set.or.th direct"),
        (settrade_url, parse_settrade, "settrade direct"),
        (PROXY_ALLORIGINS + enc_orth, parse_set_or_th, "allorigins/set.or.th"),
        (PROXY_ALLORIGINS + enc_trade, parse_settrade, "allorigins/settrade"),
        (PROXY_CODETABS + enc_orth, parse_set_or_th, "codetabs/set.or.th"),
        (PROXY_CODETABS + enc_trade, parse_settrade, "codetabs/settrade"),
        (PROXY_CORSPROXY + enc_orth, parse_set_or_th, "corsproxy/set.or.th"),
        (PROXY_CORSPROXY + enc_trade, parse_settrade, "corsproxy/settrade"),
    ]
    first_error = None
    for url, parser, label in attempts:
        data, err = try_fetch(url, parser)
        if data is not None:
            return (data, label)
        if first_error is None:
            first_error = err
    return (None, first_error or "all sources failed")


def fetch_live_set_index_fresh(live_data=None, live_source=None):
    """Mirror of SettradeRepository.fetchLiveSetIndexFresh() (v1.4.2).
    set.or.th direct first, and only when its own stamp is fresh.
    v1.1: set.or.th 403-blocks Vultr IPs, so when its direct fetch fails
    or its print is stale, fall back to this cycle's settrade live data,
    which was fetched seconds ago and is therefore current by
    construction. The new-session check in cycle() still guards the
    capture. Returns (data, source) or (None, reason)."""
    bust = int(time.time() * 1000)
    orth = fetch_set_or_th_direct("%s?_cb=%d" % (SET_OR_TH_URL, bust))
    if orth is None:
        if live_data is not None and live_source == "settrade":
            return (live_data, "settrade fallback (set.or.th blocked)")
        return (None, "set.or.th direct fetch failed")
    if not orth[1]:
        if live_data is not None and live_source == "settrade":
            return (live_data, "settrade fallback (set.or.th stale)")
        return (None, "stale set.or.th print (Last Update older than 2 min)")
    return (orth[0], "set.or.th (fresh)")


# ---------------------------------------------------------------------------
# SetLive (v1.2) — the shared feed every Myanmar 2D app reads.
#
# Dec 1 09:30 kalock showed Modern 96 / Internet 79 while the live SET
# ticks gave 04 (09:30) / 09 (09:36) — and every other 2D app showed the
# same 96/79. The numbers come from SetLive (setlive.myanmarnode.com):
# its API docs state verbatim that the modern_* and internet_* fields
# "are manually updated by an external source. They may arrive a few
# minutes after the official draw time." A person types them in from an
# external source — they are NOT computed from the live ticks, which is
# why no tick-based capture can ever reproduce them.
#
# So for the two OPENING slots (09:30 / 14:00) the server now polls
# GET /twod-result-live and lets the SetLive internet_* value override
# the slot's displayed 2d. The tick-captured set/value stay in the
# record; only the 2d changes (plus setlive_2d / modern_2d / source
# fields for transparency). Closing slots (12:01 / 16:30) and 3D stay
# tick/GLO based, exactly as v1.1.
#
# Free plan: 500 credits/month, 3 req/min. One fetched page = 1 credit.
# We poll ONLY inside [slot, slot+12min], once a minute, only for the
# two opening slots: worst case 2 x 12 = 24 calls/day (~528/month if
# every day maxed — just over the allowance, but confirmation usually
# lands in 3-6 min, so ~4-6 polls/slot is typical). A warning is logged
# at 400 calls in the month. Never poll outside slot windows; never use
# the SSE live stream (1 credit per active minute).
#
# OPEN RISK (Free plan): "Live 2D 15 minutes delayed". It is not known
# whether the delay also applies to the STORED modern/internet slot
# results. If it does, our 14:00 number may appear ~15 min after the
# slot (later than kalock's ~6 min) but still matching — and the 12-min
# poll cap would miss it entirely. Watch the 14:00 test: if the value
# arrives late, raise SETLIVE_POLL_CAP_MINUTES (and consider Starter,
# $5/mo, realtime, 10,000 credits).
# ---------------------------------------------------------------------------
SETLIVE_URL = "https://setlive.myanmarnode.com/api/v1/twod-result-live"
SETLIVE_KEY_FILE = "/root/my2d-server/.setlive-key"
SETLIVE_POLL_INTERVAL_SECONDS = 60
SETLIVE_POLL_CAP_MINUTES = 12
SETLIVE_CREDIT_WARN_AT = 400
SETLIVE_ACCEPT_STATUSES = ("confirmed", "corrected")

# Slot ids SetLive uses for the modern/internet slots (from its webhook
# docs: modern/internet slots are 9:30 and 2:00). Extra spellings are
# tried because the exact response shape is not public.
SETLIVE_SLOT_IDS = {"0930": ("930", "0930", "9:30", "09:30"),
                    "1400": ("200", "1400", "2:00", "14:00")}


def load_setlive_key(key_file=SETLIVE_KEY_FILE):
    """Returns the SetLive API key or None. Key file first line wins,
    else the SETLIVE_API_KEY environment variable. The key is NEVER
    logged or stored anywhere else."""
    try:
        with open(key_file, "r", encoding="utf-8") as f:
            key = f.readline().strip()
        if key:
            return key
    except Exception:
        pass
    return os.environ.get("SETLIVE_API_KEY") or None


def fetch_setlive(key, timeout=10):
    """GET /twod-result-live. Returns (parsed_json_or_None, error_or_None,
    http_code). Never raises; never logs the key. A 401/403 means the key
    is wrong or the request was blocked."""
    req = urllib.request.Request(SETLIVE_URL, method="GET")
    req.add_header("X-API-Key", key)
    req.add_header("Accept", "application/json")
    req.add_header("User-Agent", MOBILE_UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = resp.status
    except urllib.error.HTTPError as e:
        return (None, "HTTP %s" % e.code, e.code)
    except Exception as e:
        return (None, "%s: %s" % (type(e).__name__, e), None)
    if code not in range(200, 300):
        return (None, "HTTP %s" % code, code)
    try:
        return (json.loads(raw), None, code)
    except Exception:
        return (None, "unparseable SetLive response", code)


def _setlive_two_digit(value):
    """Normalise a SetLive 2D field to a two-digit string, or None.
    Accepts "96", 96, "09". Rejects "--", "", None, non-numeric."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            n = int(value)
        except Exception:
            return None
        return "%02d" % n if 0 <= n <= 99 else None
    if isinstance(value, str):
        v = value.strip()
        if re.fullmatch(r"\d{1,2}", v):
            return "%02d" % int(v)
        return None
    return None


def _slot_id_matches(sid, slot_ids):
    """True when a response slot id names one of our slot ids
    (tolerates "930" vs "0930", int vs str)."""
    try:
        s = str(sid).strip()
    except Exception:
        return False
    if s in slot_ids:
        return True
    stripped = s.lstrip("0") or "0"
    return any(stripped == x.lstrip("0") for x in slot_ids)


def extract_setlive_slot(root, slot_key):
    """Pull the modern/internet values for one opening slot out of a
    /twod-result-live response. Returns {"internet", "modern", "status",
    "delay"} with missing pieces as None. The exact response shape is
    not public, so several layouts are tried (flat keys, per-variant
    dicts, per-slot containers, lists of round objects); unknown
    structure is ignored and this function never raises."""
    result = {"internet": None, "modern": None, "status": None, "delay": None}
    try:
        data = root.get("data") if isinstance(root, dict) else None
        if not isinstance(data, dict):
            data = root if isinstance(root, dict) else {}
        slot_ids = SETLIVE_SLOT_IDS.get(slot_key, (slot_key,))

        # 1. Flat keys: internet_930 / modern_930 / internet930 ...
        for fname in ("internet", "modern"):
            for sid in slot_ids:
                for key in ("%s_%s" % (fname, sid), "%s%s" % (fname, sid)):
                    v = _setlive_two_digit(data.get(key))
                    if v is not None:
                        result[fname] = v
                        break
                if result[fname] is not None:
                    break

        # 2. Per-variant dicts: data["internet"] = {"930": "79"}.
        for fname in ("internet", "modern"):
            if result[fname] is not None:
                continue
            sub = data.get(fname)
            if isinstance(sub, dict):
                for sid in slot_ids:
                    v = _setlive_two_digit(sub.get(sid))
                    if v is not None:
                        result[fname] = v
                        break

        # 3. Per-slot containers: data["rounds"/"slots"/"results"] keyed
        #    by slot id, or a list of {slot, modern, internet} objects.
        containers = []
        for ckey in ("rounds", "slots", "results", "board", "today"):
            c = data.get(ckey)
            if isinstance(c, dict):
                containers.append(c)
            elif isinstance(c, list):
                for item in c:
                    if isinstance(item, dict):
                        containers.append(item)
        for c in containers:
            if "slot" in c or "round" in c:
                if not _slot_id_matches(c.get("slot") if "slot" in c else c.get("round"), slot_ids):
                    continue
                for fname in ("internet", "modern"):
                    if result[fname] is None:
                        v = _setlive_two_digit(c.get(fname) or c.get(fname + "_2d") or c.get(fname + "2d"))
                        if v is not None:
                            result[fname] = v
            else:
                for sid in slot_ids:
                    sub = c.get(sid)
                    if isinstance(sub, dict):
                        for fname in ("internet", "modern"):
                            if result[fname] is None:
                                v = _setlive_two_digit(sub.get(fname) or sub.get(fname + "_2d"))
                                if v is not None:
                                    result[fname] = v

        # 4. round_status for this slot, when the answer carries one
        #    (SET rounds only — modern/internet slots usually have no
        #    entry, which is fine: the manual update IS the publication).
        rs = data.get("round_status")
        if isinstance(rs, dict):
            for sid in slot_ids:
                if sid in rs and isinstance(rs[sid], str):
                    result["status"] = rs[sid].strip().lower()
                    break

        # 5. Any delay indicator the answer states (Free plan: 15 min).
        for container in (root, data):
            if isinstance(container, dict):
                for dkey in ("delay_minutes", "delay", "live_delay_minutes"):
                    if container.get(dkey) is not None:
                        result["delay"] = container.get(dkey)
                        break
            if result["delay"] is not None:
                break
        meta = root.get("meta") if isinstance(root, dict) else None
        if isinstance(meta, dict) and result["delay"] is None:
            for dkey in ("delay_minutes", "delay", "live_delay_minutes"):
                if meta.get(dkey) is not None:
                    result["delay"] = meta[dkey]
                    break
    except Exception:
        pass
    return result


def setlive_value_acceptable(extracted):
    """True when the internet value may override the tick 2d: present,
    and (no round_status for this slot, or status confirmed/corrected).
    A status of pending/confirming/unconfirmed is NOT accepted."""
    if extracted.get("internet") is None:
        return False
    status = extracted.get("status")
    if status is None:
        return True
    return status in SETLIVE_ACCEPT_STATUSES


def apply_setlive_override(state, date, key, internet, modern, now):
    """Override a slot's displayed 2d with the SetLive internet value.
    Keeps the tick-captured set/value; records tick_2d, setlive_2d,
    modern_2d and source. When the tick capture has not recorded the
    slot yet, creates the record from the latest live data. Returns
    True when the stored record changed."""
    day_slots = state.setdefault("slots", {}).setdefault(date, {})
    rec = day_slots.get(key)
    if rec is None:
        live = state.get("live") or {}
        if live.get("set") is None or live.get("value") is None:
            return False
        rec = {
            "set": live["set"],
            "value": live["value"],
            "2d": calculate_2d(live["set"], live["value"]),
            "capturedAt": fmt_time(now),
        }
        day_slots[key] = rec
    if rec.get("setlive_2d") == internet and rec.get("modern_2d") == modern:
        return False
    if "tick_2d" not in rec:
        rec["tick_2d"] = rec.get("2d")
    rec["2d"] = internet
    rec["setlive_2d"] = internet
    rec["modern_2d"] = modern
    rec["source"] = "setlive"
    rec["setliveAt"] = fmt_time(now)
    return True


def note_setlive_call(state, now):
    """Count one charged SetLive call for this month (resets on month
    rollover). Logs a warning once past SETLIVE_CREDIT_WARN_AT.
    Returns the month's call count."""
    bucket = state.setdefault("setlive", {"month": None, "calls": 0, "warned": False})
    month = now.strftime("%Y-%m")
    if bucket.get("month") != month:
        bucket["month"] = month
        bucket["calls"] = 0
        bucket["warned"] = False
    bucket["calls"] = bucket.get("calls", 0) + 1
    if bucket["calls"] >= SETLIVE_CREDIT_WARN_AT and not bucket.get("warned"):
        bucket["warned"] = True
        log("SetLive credit warning: %d calls this month (free allowance 500)" % bucket["calls"])
    return bucket["calls"]


# ---------------------------------------------------------------------------
# GLO lottery (GloRepository.kt, mirrored).
# ---------------------------------------------------------------------------
GLO_ENDPOINT = "https://www.glo.or.th/api/checking/getLotteryResult"
FAST_UA = (
    "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)
THAI_MONTHS = [
    "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
    "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม",
]

BACKFILL_TARGET_ENTRIES = 6
BACKFILL_PREVIOUS_PERIODS = 5


def http_get_text(url, timeout=10):
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", FAST_UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if 200 <= resp.status <= 299:
                return resp.read().decode("utf-8", errors="replace")
    except Exception:
        pass
    return None


def fetch_from_sanook(day, month, year_ce):
    try:
        be_year = int(year_ce) + 543
    except ValueError:
        return None
    html = http_get_text("https://news.sanook.com/lotto/check/%s%s%d/" % (day, month, be_year))
    if not html:
        return None
    m = re.search(r"lotto__number--first[^>]*>\s*(\d{6})", html)
    if m:
        return m.group(1)
    idx = html.find("รางวัลที่ 1")
    if idx < 0:
        return None
    m = re.search(r"\d{6}", html[idx:idx + 200])
    return m.group(0) if m else None


def fetch_from_kapook(day, month, year_ce):
    try:
        be_year = int(year_ce) + 543
        month_idx = int(month) - 1
    except ValueError:
        return None
    if month_idx not in range(12):
        return None
    html = http_get_text("https://lottery.kapook.com/check")
    if not html:
        return None
    expected = "วันที่ %d %s %d" % (int(day), THAI_MONTHS[month_idx], be_year)
    if expected not in html:
        return None
    m = re.search(r"<h4>รางวัลที่ 1</h4>\s*<strong>(\d{6})</strong>", html)
    return m.group(1) if m else None


def fetch_from_thairath(day, month, year_ce):
    try:
        be_year = int(year_ce) + 543
        month_idx = int(month) - 1
    except ValueError:
        return None
    if month_idx not in range(12):
        return None
    html = http_get_text("https://www.thairath.co.th/lottery")
    if not html:
        return None
    expected = "งวดประจำวันที่ %d %s %d" % (int(day.lstrip("0") or "0"), THAI_MONTHS[month_idx], be_year)
    if expected not in html:
        return None
    text = re.sub(r"<[^>]*>", " ", html)
    pos = 0
    while True:
        idx = text.find("รางวัลที่ 1", pos)
        if idx < 0:
            return None
        window = text[idx:idx + 600]
        prize_idx = window.find("6,000,000")
        if prize_idx >= 0:
            sl = window[prize_idx:prize_idx + 300]
            m = re.search(r"(\d(?:\s*,\s*\d){5})", sl)
            if m:
                digits = "".join(c for c in m.group(1) if c.isdigit())
                if len(digits) == 6:
                    return digits
            m = re.search(r"(\d(?:\s+\d){5})", sl)
            if m:
                digits = "".join(c for c in m.group(1) if c.isdigit())
                if len(digits) == 6:
                    return digits
            m = re.search(r"\d{6}", sl)
            if m:
                return m.group(0)
            return None
        pos = idx + 1


def fetch_fast_first_prize(day, month, year_ce):
    """Race the three fast portals; first valid result wins."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = {
            pool.submit(fetch_from_sanook, day, month, year_ce): "sanook",
            pool.submit(fetch_from_kapook, day, month, year_ce): "kapook",
            pool.submit(fetch_from_thairath, day, month, year_ce): "thairath",
        }
        for fut in as_completed(futs):
            try:
                v = fut.result()
            except Exception:
                v = None
            if v:
                for f in futs:
                    f.cancel()
                return v
    return None


def _glo_number(data, key):
    """Extract response.result.data.<key>.number[0].value (confirmed shape)."""
    try:
        prize = data["response"]["result"]["data"][key]
        arr = prize.get("number")
        if isinstance(arr, list) and arr:
            first = arr[0]
            if isinstance(first, dict):
                v = first.get("value")
                if v:
                    return v
            elif isinstance(first, str) and first:
                return first
        v = prize.get("value")
        if v:
            return v
    except Exception:
        pass
    return None


def fetch_glo_post_for_period(day, month, year, period_key):
    """One GLO POST for one explicit draw period. Returns
    (result_dict, raw) on success or (None, raw_or_reason) on failure.
    Never touches the state — the caller decides what to store."""
    body = json.dumps({"date": day, "month": month, "year": year}).encode("utf-8")
    req = urllib.request.Request(GLO_ENDPOINT, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            code = resp.status
    except urllib.error.HTTPError as e:
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except Exception:
            raw = ""
        return (None, "HTTP %s" % e.code)
    except Exception as e:
        return (None, "%s: %s" % (type(e).__name__, e))
    if code not in range(200, 300):
        return (None, "HTTP %s" % code)
    try:
        root = json.loads(raw)
    except Exception:
        return (None, "unparseable GLO response")
    first = _glo_number(root, "first")
    if not first:
        return (None, "first-prize field not found for %s" % period_key)
    last2 = _glo_number(root, "last2")
    display = None
    try:
        display = root["response"]["result"].get("date")
    except Exception:
        display = None
    display = display or "%s/%s/%s" % (day, month, year)
    return ({
        "drawDateKey": period_key,
        "displayDate": display,
        "firstPrize": first,
        "last3": first[-3:],
        "last2": last2,
    }, raw)


def current_period(dt):
    """Most recent draw date (1st or 16th) on/before dt (Yangon date)."""
    day = 1 if dt.day < 16 else 16
    return dt.replace(day=day, hour=0, minute=0, second=0, microsecond=0)


def previous_period(dt):
    """One draw period back: 16th -> 1st same month, 1st -> 16th prev month."""
    if dt.day == 16:
        return dt.replace(day=1)
    prev_month = dt.replace(day=1) - timedelta(days=1)
    return prev_month.replace(day=16)


def is_draw_pending(now):
    return now.day in (1, 16) and (now.hour * 60 + now.minute) >= 14 * 60 + 30


def has_current_period_result(state, now):
    cached = state.get("glo_cached")
    return cached is not None and cached.get("drawDateKey") == fmt_date(current_period(now))


def append_history(state, entry):
    """Append-only history (newest first, dedupe by date, cap 60)."""
    hist = state.setdefault("history3d", [])
    hist = [h for h in hist if h.get("date") != entry["drawDateKey"]]
    hist.append({
        "date": entry["drawDateKey"],
        "firstPrize": entry["firstPrize"],
        "last3": entry["firstPrize"][-3:],
    })
    hist.sort(key=lambda h: h["date"], reverse=True)
    state["history3d"] = hist[:60]


def backfill_history_if_needed(state):
    """v1.4.2 rule: when the history holds fewer than 6 entries, fetch the
    previous draw periods explicitly via GLO POST (it accepts any past
    date; the fast portals only show the latest draw)."""
    if len(state.get("history3d", [])) >= BACKFILL_TARGET_ENTRIES:
        return
    cal = current_period(now_yangon())
    for _ in range(BACKFILL_PREVIOUS_PERIODS):
        cal = previous_period(cal)
        period_key = fmt_date(cal)
        if any(h.get("date") == period_key for h in state.get("history3d", [])):
            continue
        day = "%02d" % cal.day
        month = "%02d" % cal.month
        year = "%04d" % cal.year
        result, _ = fetch_glo_post_for_period(day, month, year, period_key)
        if result is not None:
            append_history(state, result)
            log("3D backfill: %s first prize %s" % (period_key, result["firstPrize"]))
        if len(state.get("history3d", [])) >= BACKFILL_TARGET_ENTRIES:
            return


def fetch_and_freeze(state, now):
    """Mirror of GloRepository.fetchAndFreeze(): current period only, fast
    portals first, GLO POST as confirmation, backfill behind it."""
    period = current_period(now)
    period_key = fmt_date(period)
    cached = state.get("glo_cached")
    if cached is not None and cached.get("drawDateKey") == period_key and cached.get("last2"):
        backfill_history_if_needed(state)
        return cached

    day = "%02d" % period.day
    month = "%02d" % period.month
    year = "%04d" % period.year

    if not (cached and cached.get("drawDateKey") == period_key):
        fast = fetch_fast_first_prize(day, month, year)
        if fast:
            fresh = {
                "drawDateKey": period_key,
                "displayDate": "%s/%s/%s" % (day, month, year),
                "firstPrize": fast,
                "last3": fast[-3:],
                "last2": None,
            }
            state["glo_cached"] = fresh
            append_history(state, fresh)
            backfill_history_if_needed(state)
            log("3D: fast portal first prize %s for %s (last2 pending)" % (fast, period_key))
            return fresh

    result, reason = fetch_glo_post_for_period(day, month, year, period_key)
    if result is not None:
        state["glo_cached"] = result
        append_history(state, result)
        backfill_history_if_needed(state)
        log("3D: GLO confirmed first prize %s for %s" % (result["firstPrize"], period_key))
        return result
    log("3D: GLO fetch failed for %s (%s)" % (period_key, reason))
    # Still try the backfill — the current-period GLO call being flaky
    # must not block older periods (they use separate POSTs).
    backfill_history_if_needed(state)
    return cached


# ---------------------------------------------------------------------------
# State (JSON file on disk, atomic writes, 7 days of slots kept).
# ---------------------------------------------------------------------------
SLOT_KEYS = ("0930", "1201", "1400", "1630")
# Slot targets (Yangon), seconds since midnight. Opening slots 09:30:02 /
# 14:00:02, closing slots 12:01:05 / 16:30:05 (MarketSchedule.kt).
SLOT_TARGETS = {"0930": 9 * 3600 + 30 * 60 + 2,
                "1201": 12 * 3600 + 1 * 60 + 5,
                "1400": 14 * 3600 + 0 * 60 + 2,
                "1630": 16 * 3600 + 30 * 60 + 5}
OPEN_SLOTS = ("0930", "1400")
CAPTURE_GRACE_SECONDS = 1800
KEEP_DAYS = 7

_state_lock = threading.Lock()


def empty_state():
    return {"version": 1,
            "live": {"set": None, "value": None, "updatedAt": None, "date": None},
            "slots": {},
            "history3d": [],
            "glo_cached": None,
            "setlive": {"month": None, "calls": 0, "warned": False}}


def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict) or state.get("version") != 1:
            return empty_state()
        state.setdefault("live", empty_state()["live"])
        state.setdefault("slots", {})
        state.setdefault("history3d", [])
        state.setdefault("glo_cached", None)
        state.setdefault("setlive", {"month": None, "calls": 0, "warned": False})
        return state
    except Exception:
        return empty_state()


def save_state(path, state):
    # Prune slots older than KEEP_DAYS (keeps the file small; the app only
    # ever asks for today, and the 0930 baseline needs yesterday only).
    try:
        cutoff = fmt_date(now_yangon() - timedelta(days=KEEP_DAYS))
        state["slots"] = {d: s for d, s in state.get("slots", {}).items() if d >= cutoff}
    except Exception:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def get_slot(state, date, key):
    return state.get("slots", {}).get(date, {}).get(key)


def record_slot(state, date, key, set_value, value, captured_at):
    """First capture wins for the day (HistoryStore.recordSlotIfAbsent)."""
    day_slots = state.setdefault("slots", {}).setdefault(date, {})
    if day_slots.get(key) is not None:
        return False
    day_slots[key] = {
        "set": set_value,
        "value": value,
        "2d": calculate_2d(set_value, value),
        "capturedAt": captured_at,
    }
    return True


def previous_session_final(state, date, key):
    """The recorded finals of the session immediately before [key] opens:
    for 14:00 that is today's 12:01 record; for 09:30 it is yesterday's
    16:30 record. None when no earlier record exists."""
    if key == "1400":
        return get_slot(state, date, "1201")
    if key == "0930":
        try:
            d = datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)
            return get_slot(state, fmt_date(d), "1630")
        except Exception:
            return None
    return None


def is_new_session_data(set_value, value, baseline):
    """True when the pair can only be new-session data: the trading Value
    restarts from near zero every session, so once the page starts
    publishing the new session the pair cannot equal the previous finals."""
    if baseline is None:
        return True
    return set_value != baseline.get("set") or value != baseline.get("value")


# ---------------------------------------------------------------------------
# Scheduler: one poll cycle every POLL_SECONDS.
# ---------------------------------------------------------------------------
class Scheduler:
    def __init__(self, state_path, poll_seconds=30, setlive_key=None):
        self.state_path = state_path
        self.poll_seconds = poll_seconds
        self.state = load_state(state_path)
        self.last_glo_check = 0.0
        # SetLive (v1.2): explicit key wins (tests), else key file / env.
        # No key -> the server runs exactly like v1.1 (tick-only).
        self.setlive_key = setlive_key if setlive_key is not None else load_setlive_key()
        self.setlive_auth_failed = False
        self.setlive_last_poll = {}  # "YYYY-MM-DD/key" -> epoch seconds
        self.setlive_done = {}       # "YYYY-MM-DD/key" -> True once applied
        if self.setlive_key:
            log("SetLive enabled (key configured)")
        else:
            log("SetLive disabled (no key in %s or SETLIVE_API_KEY)" % SETLIVE_KEY_FILE)

    def _poll_setlive(self, key, today, now):
        """One SetLive poll for one opening slot. Returns True when the
        stored state changed (charged call counted, or the slot's 2d
        overridden). A bad key disables SetLive for the process."""
        payload, err, code = fetch_setlive(self.setlive_key)
        if err is not None:
            if code in (401, 403):
                self.setlive_auth_failed = True
                log("SetLive disabled: %s (check the key, then restart)" % err)
            else:
                log("SetLive poll failed for slot %s: %s" % (key, err))
            return False
        note_setlive_call(self.state, now)
        ext = extract_setlive_slot(payload, key)
        if ext.get("delay") is not None:
            log("SetLive: answer states delay %r" % (ext.get("delay"),))
        if not setlive_value_acceptable(ext):
            if ext.get("internet") is None:
                log("SetLive slot %s: no internet value yet, retry next poll" % key)
            else:
                log("SetLive slot %s: internet %s not confirmed yet (status %s), retry next poll"
                    % (key, ext.get("internet"), ext.get("status")))
            return True  # a charged call happened; persist the count
        internet = ext["internet"]
        modern = ext.get("modern")
        rec = get_slot(self.state, today, key)
        if (rec is not None and rec.get("setlive_2d") == internet
                and rec.get("modern_2d") == modern):
            self.setlive_done["%s/%s" % (today, key)] = True
            return True
        tick_2d = (rec or {}).get("2d")
        if apply_setlive_override(self.state, today, key, internet, modern, now):
            log("SetLive slot %s: 2D %s (internet; modern %s) overrides tick %s"
                % (key, internet, modern if modern is not None else "--",
                   tick_2d if tick_2d is not None else "?"))
            self.setlive_done["%s/%s" % (today, key)] = True
            return True
        return True  # charged call happened even if nothing was recorded

    def cycle(self):
        now = now_yangon()
        today = fmt_date(now)
        now_seconds = now.hour * 3600 + now.minute * 60 + now.second
        changed = False

        # 1. Live SET / Value.
        live_data, source = fetch_live_set_index()
        if live_data is not None:
            set_value, value = live_data
            self.state["live"] = {
                "set": set_value,
                "value": value,
                "updatedAt": fmt_dt(now),
                "date": today,
            }
            changed = True
            log("live SET %.2f Value %s via %s" % (set_value, format(value, ",.2f"), source))
        else:
            log("live fetch failed: %s" % source)

        # 2. Slot captures for today.
        for key in SLOT_KEYS:
            target = SLOT_TARGETS[key]
            if not (target <= now_seconds <= target + CAPTURE_GRACE_SECONDS):
                continue
            if get_slot(self.state, today, key) is not None:
                continue
            if key in OPEN_SLOTS:
                data, reason = fetch_live_set_index_fresh(live_data, source)
                if data is None:
                    log("slot %s: fresh fetch failed (%s), retry next poll" % (key, reason))
                    continue
                if "fallback" in reason:
                    log("slot %s: fresh capture via %s" % (key, reason))
                set_value, value = data
                baseline = previous_session_final(self.state, today, key)
                if not is_new_session_data(set_value, value, baseline):
                    log("slot %s: still previous session's finals, retry next poll" % key)
                    continue
            else:
                # Closing slot: reuse this cycle's live fetch (frozen finals).
                if live_data is None:
                    continue
                set_value, value = live_data
            if record_slot(self.state, today, key, set_value, value, fmt_time(now)):
                changed = True
                log("slot %s captured: SET %.2f Value %s -> 2D %s"
                    % (key, set_value, format(value, ",.2f"), calculate_2d(set_value, value)))

        # 2b. SetLive override for today's opening slots (v1.2). Poll ONLY
        # inside [slot, slot+12min], at most once a minute per slot, and
        # stop once the confirmed internet value is applied. Tick capture
        # above keeps running; if SetLive yields nothing by slot+12min
        # the tick capture stands. No key -> this whole step is skipped.
        if self.setlive_key and not self.setlive_auth_failed:
            for key in OPEN_SLOTS:
                target = SLOT_TARGETS[key]
                if not (target <= now_seconds <= target + SETLIVE_POLL_CAP_MINUTES * 60):
                    continue
                stamp = "%s/%s" % (today, key)
                if self.setlive_done.get(stamp):
                    continue
                last = self.setlive_last_poll.get(stamp, 0.0)
                if time.time() - last < SETLIVE_POLL_INTERVAL_SECONDS:
                    continue
                self.setlive_last_poll[stamp] = time.time()
                changed = self._poll_setlive(key, today, now) or changed

        # 3. GLO 3D: on draw days after 14:30 poll every cycle until frozen;
        # otherwise check every 15 minutes (fetch_and_freeze no-ops when cached).
        if is_draw_pending(now) and not has_current_period_result(self.state, now):
            fetch_and_freeze(self.state, now)
            changed = True
            self.last_glo_check = time.time()
        elif time.time() - self.last_glo_check >= 900:
            fetch_and_freeze(self.state, now)
            changed = True
            self.last_glo_check = time.time()

        if changed:
            with _state_lock:
                save_state(self.state_path, self.state)

    def run_forever(self):
        log("my2d-server %s starting (poll every %ds)" % (VERSION, self.poll_seconds))
        while True:
            try:
                self.cycle()
            except Exception as e:
                log("cycle error: %s: %s" % (type(e).__name__, e))
            time.sleep(self.poll_seconds)


# ---------------------------------------------------------------------------
# HTTP API.
# ---------------------------------------------------------------------------
def make_handler(scheduler):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass  # keep pm2 logs clean; fetch/capture events log explicitly

        def _send_json(self, code, obj):
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            path = parsed.path
            with _state_lock:
                state = json.loads(json.dumps(scheduler.state))  # snapshot copy
            if path == "/api/health":
                self._send_json(200, {"ok": True, "version": VERSION,
                                      "time": fmt_dt(now_yangon())})
            elif path == "/api/live":
                self._send_json(200, state["live"])
            elif path == "/api/slots":
                date = (query.get("date") or [fmt_date(now_yangon())])[0]
                day_slots = state.get("slots", {}).get(date, {})
                self._send_json(200, {
                    "date": date,
                    "slots": {k: day_slots.get(k) for k in SLOT_KEYS},
                })
            elif path == "/api/3d":
                self._send_json(200, {"history": state.get("history3d", [])})
            else:
                self._send_json(404, {"error": "not found"})

    return Handler


def main():
    ap = argparse.ArgumentParser(description="my2d-server — Myanmar 2D server fetcher")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--state", default="/root/my2d-server/state.json")
    ap.add_argument("--poll-seconds", type=int, default=30)
    ap.add_argument("--once", action="store_true",
                    help="run one poll cycle (live + captures + GLO) then exit")
    args = ap.parse_args()

    scheduler = Scheduler(args.state, args.poll_seconds)
    if args.once:
        scheduler.cycle()
        return

    thread = threading.Thread(target=scheduler.run_forever, daemon=True)
    thread.start()

    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(scheduler))
    log("listening on 127.0.0.1:%d (state: %s)" % (args.port, args.state))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
