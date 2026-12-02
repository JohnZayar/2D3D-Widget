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
  /api/prices              {"date": "2026-12-01",
                            "gold": {"grade": "16peye",
                                     "kyattha_mmk_buy": 7650000,
                                     "kyattha_mmk_sell": 7700000},
                            "usd_mmk": 5420,
                            "updatedAt": "2026-12-01 12:00:41"}
                           (nulls until the first successful fetch)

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
  - 3D (v1.3.4): the GLO fast portals are PRIMARY again on draw days
    (1st/16th) — fast-polled every 30 s from 14:30 until the first
    prize is stored (v1.3's SetLive-primary flip made Dec 1 ~40 min
    late: /threed-result-latest never delivered, still serving the
    old Nov 16 draw at 15:57, while GLO had 272375 at 16:00:08).
    SetLive is the fallback from 16:00 only (existing 5-min cadence
    + 20/day cap), and the GLO POST confirms the result ~15 min
    after the fast store (fills last2). Backfill of past draws still
    uses the GLO POST path.
  - Prices (v1.3): SetLive /market-prices fetched 3x/day (08:00, 12:00,
    16:00 Yangon — prices move slowly), cached in state.json, served
    from /api/prices. A failed fetch keeps the last cached values.
  - v1.3.1: the Free plan delays the WHOLE /twod-result-live answer
    ~15 min (confirmed Dec 1 14:06 from the pm2 log: every poll says
    "answer states delay 15", then "no internet value yet" — kalock
    showed the 2:00 numbers at 14:03 but our polls at 14:04-14:06
    still saw nothing). The values were manually entered ~slot+3min,
    so on a 15-min-delayed snapshot they only become visible at
    ~slot+18min. The live poll cap is therefore 20 min, and a missed
    opening slot is recovered from /twod-results history (retries at
    slot+12/+20/+45min plus an hourly sweep; never overwrites; source
    "setlive-history"). /twod-results is delayed the same way (verified
    live Dec 1 14:08: internet_200/modern_200 still "--"), which is why
    the slot+20min retry is the one that usually catches the values.

    Prices (v1.3.1): the first live /market-prices fetch (Dec 1 14:18)
    parsed gold (buy 10,170,000 / sell 10,270,000) but usd_mmk and
    grade came back null — the currencies layout differs from the
    docs. The parser now tries every plausible layout (code-keyed
    dict, items list with code/currency_code/name, single-item dict,
    flat USD key, more container keys, comma-strings, "mmk" rate)
    and the grade from code/name/grade/purity/type/label/title/karat
    or a sibling gold_grade field. Every prices fetch logs one debug
    line with the response's top-level keys, the gold item's keys,
    and the first 400 chars of the currencies fragment.

  - v1.3.2 (Free-credit patch, Po's choice Dec 1 14:43): the live 2D
    poll now starts at slot+15min — the Free answer is a 15-min-delayed
    snapshot, so nothing exists before then and the first ~15 polls
    only ever saw "--". Window [slot+15min, slot+20min], ~6 polls/slot
    (~12/trading day, ~264/mo worst, ~176 typical). Sat/Sun are skipped
    entirely for the 2D live poll and the history backfill (no SET
    trading), and a SetLive answer that says is_close_day / is_holiday
    stops 2D polling for that day. The backfill also upgrades a
    tick-only opening slot to the SetLive numbers (late override —
    tick set/value/tick_2d/capturedAt kept, source "setlive-history");
    a record that already has setlive_2d is never touched.

  - v1.3.3 (USD fix, Po's choice Dec 1 18:14): the Dec 1 16:00 pm2 log
    revealed the exact /market-prices shape — currencies is a list of
    {series: {code}, quote: {buy, sell}} items, so the code lives in
    series.code and _price_item_code now reads it; usd_mmk stayed null
    before because every item looked anonymous. usd_mmk is now the
    SELL price (5310 on Dec 1, buy 5210), consistent with gold's sell
    display; mid/rate then buy remain as fallbacks. The same 16:00
    fetch proved the grade already resolves ("16peye" stored in
    /api/prices) — no grade change was needed, only a regression test
    pinning the verified shape.

Credit budget (Free plan, 500/month, 3 req/min): the live 2D polls
dominate — the Free answer is a 15-min-delayed snapshot, so the values
only appear at ~slot+18min and the 60s poll runs inside
[slot+15min, slot+20min]: ~6 polls per slot, ~12/trading day,
~264/mo worst (~176 typical, since the override usually lands at
slot+18min and stops the poll). 3D drawing polls ~48/mo worst, prices
~90/mo, history backfill ~0 on a normal day (a few per missed slot).
Total ~400/mo worst — inside the Free 500, with the shared monthly
counter warning at 400. The server never uses the SSE live stream.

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

VERSION = "1.3.5"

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
# We poll ONLY inside [slot+15min, slot+20min] (v1.3.2: the Free answer
# is a 15-min-delayed snapshot, so nothing exists before slot+15min —
# polling earlier only ever saw "--" and burned ~13 extra calls/slot).
# Only for the two opening slots, once a minute: worst case 2 x 6 = 12
# calls/trading day (~264/month; the override usually lands at
# slot+18min, so ~4 polls/slot is typical, ~176/month). Sat/Sun are
# skipped entirely (no SET trading), and a SetLive answer that says
# is_close_day / is_holiday stops 2D polling for that day. A warning is
# logged at 400 calls in the month. Never poll outside slot windows;
# never use the SSE live stream (1 credit per active minute).
#
# CONFIRMED (Dec 1 14:06, pm2 log): the Free plan's "Live 2D 15 minutes
# delayed" applies to the WHOLE /twod-result-live answer — every poll
# logs "answer states delay 15", then "no internet value yet". Kalock
# showed the 2:00 numbers at 14:03, but our polls at 14:04/14:05/14:06
# still saw nothing. The values are manually entered ~slot+3min, so on
# a 15-min-delayed snapshot they only become visible at ~slot+18min.
# The cap is therefore 20 min (v1.3.1) and the poll starts at +15min
# (v1.3.2): the poll keeps running when the values appear, and the
# history backfill (below) recovers any slot the poll still misses.
# Total Free budget with the v1.3.2 window is ~400/mo (2D ~264 + 3D
# ~48 + prices ~90) — inside the Free 500.
# ---------------------------------------------------------------------------
SETLIVE_URL = "https://setlive.myanmarnode.com/api/v1/twod-result-live"
SETLIVE_KEY_FILE = "/root/my2d-server/.setlive-key"
SETLIVE_POLL_INTERVAL_SECONDS = 60
SETLIVE_POLL_START_MINUTES = 15
SETLIVE_POLL_CAP_MINUTES = 20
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


def fetch_setlive_json(url, key, timeout=10):
    """GET any SetLive REST endpoint. Returns (parsed_json_or_None,
    error_or_None, http_code). Never raises; never logs the key. A
    401/403 means the key is wrong, the plan excludes the endpoint, or
    the request was blocked."""
    req = urllib.request.Request(url, method="GET")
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


def fetch_setlive(key, timeout=10):
    """GET /twod-result-live. Returns (parsed_json_or_None, error_or_None,
    http_code). Never raises; never logs the key. A 401/403 means the key
    is wrong or the request was blocked."""
    return fetch_setlive_json(SETLIVE_URL, key, timeout=timeout)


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


def _setlive_closed_flag(container):
    """True when a SetLive data dict says today is a closed/holiday day
    (is_close_day / is_holiday). Accepts a bool, 1, or a "true" string.
    Never raises."""
    if not isinstance(container, dict):
        return False
    for key in ("is_close_day", "is_holiday"):
        v = container.get(key)
        if v is True or v == 1 or (isinstance(v, str)
                                   and v.strip().lower() in ("true", "1", "yes")):
            return True
    return False


def extract_setlive_slot(root, slot_key):
    """Pull the modern/internet values for one opening slot out of a
    /twod-result-live response. Returns {"internet", "modern", "status",
    "delay", "closed"} with missing pieces as None/False. The exact response shape is
    not public, so several layouts are tried (flat keys, per-variant
    dicts, per-slot containers, lists of round objects); unknown
    structure is ignored and this function never raises."""
    result = {"internet": None, "modern": None, "status": None, "delay": None,
              "closed": False}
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

        # 6. Trading-day flags: the answer states them for today
        #    (is_close_day / is_holiday in the data dict). A closed day
        #    means no SET trading and no slot values — the scheduler
        #    stops 2D polling for that day once it sees this.
        if _setlive_closed_flag(data) or _setlive_closed_flag(root):
            result["closed"] = True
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


def note_setlive_call(state, now, purpose=None):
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
        log("SetLive credit warning: %d calls this month (free allowance 500)%s"
            % (bucket["calls"],
               " (latest: %s)" % purpose if purpose else ""))
    return bucket["calls"]


# ---------------------------------------------------------------------------
# SetLive history backfill (v1.3.1) — recover a missed opening slot from
# /twod-results (the history endpoint carries the same internet_*/
# modern_* fields per day).
#
# VERIFIED live (Dec 1 13:25, curl from Outline-1):
#   GET /twod-results?per_page=1 -> {"result": 1, "message": "success",
#     "data": [{"result_set_1100": "1,465.14", ...,
#               "result_1200": "88", "internet_930": "79",
#               "modern_930": "96", "internet_200": "--",
#               "modern_200": "--", "is_close_day": false,
#               "date": "2026-12-01"}],
#     "meta": {"total": 42, "history_window_days": 60, ...}}
# NOTE (Dec 1 14:08, verified live): /twod-results is delayed the same
# way — internet_200/modern_200 were still "--" at 14:08. The values
# become visible at ~slot+18min, which is why the retry at slot+20min
# is the one that usually catches them.
#
# Schedule: retry at slot+12min, slot+20min and slot+45min (one history
# call covers both opening slots), plus an hourly sweep while a slot is
# still fillable, plus once at startup (the first cycle after a restart
# is due when a slot needs filling). A run happens ONLY when a slot
# actually needs filling, so a normal day costs ZERO extra calls.
# Rules: NEVER touch a record that already has setlive_2d (live
# override or an earlier fill); fill ONLY a slot whose live window has
# closed (slot+12min for a null slot, slot+20min for a tick-only one —
# v1.3.2: before +20min the live poll is still running and the history
# value is still "--" under the Free delay) AND whose history value is
# a real two-digit number (not "--"). A 401/403 on the history endpoint
# disables ONLY the backfill (per-feature isolation, like 3D/prices).
# The slot+12min retry runs while the live poll (cap 20min) is still
# active, but it only fills null slots, so it cannot clobber the live
# override — and the live poll can still correct a backfilled record
# if its value differs. v1.3.2: a tick-only record is UPGRADED by the
# history value (late override — tick set/value/tick_2d/capturedAt
# kept, source "setlive-history"); this is what fixes a slot like Dec
# 1 14:00, whose tick record (Internet 00) stands until the history
# value (91) arrives.
# ---------------------------------------------------------------------------
SETLIVE_HISTORY_URL = "https://setlive.myanmarnode.com/api/v1/twod-results?per_page=7"
SETLIVE_HISTORY_RETRY_OFFSETS_MINUTES = (12, 20, 45)
SETLIVE_HISTORY_INTERVAL_SECONDS = 3600
SETLIVE_HISTORY_MIN_AGE_MINUTES = 12


def fetch_setlive_history(key, timeout=10):
    """GET /twod-results (history). Returns (parsed_json_or_None,
    error_or_None, http_code). Never raises; never logs the key."""
    return fetch_setlive_json(SETLIVE_HISTORY_URL, key, timeout=timeout)


def _history_row_date(row):
    """The date string of a /twod-results row, or None."""
    if not isinstance(row, dict):
        return None
    for key in ("date", "result_date", "day"):
        v = row.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def extract_setlive_history(root, date):
    """Pull the modern/internet values for both opening slots out of a
    /twod-results response, for the given date ONLY. Returns
    {"0930": {"internet", "modern"}, "1400": {...}, "closed": bool}
    with missing pieces as None. "closed" is True when today's row says
    is_close_day / is_holiday. A row whose date is not `date` is never
    used — a wrong-day row must not fill today's slots. Reuses
    extract_setlive_slot (same flat internet_*/modern_* keys) on the
    matched row. Never raises."""
    out = {"0930": {"internet": None, "modern": None},
           "1400": {"internet": None, "modern": None},
           "closed": False}
    try:
        data = root.get("data") if isinstance(root, dict) else None
        row = None
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict) and _history_row_date(item) == date:
                    row = item
                    break
        elif isinstance(data, dict):
            d = _history_row_date(data)
            if d is None or d == date:
                row = data
        elif isinstance(root, dict) and _history_row_date(root) == date:
            row = root
        if row is None:
            return out
        out["closed"] = _setlive_closed_flag(row)
        for key in ("0930", "1400"):
            ext = extract_setlive_slot({"data": row}, key)
            out[key]["internet"] = ext.get("internet")
            out[key]["modern"] = ext.get("modern")
    except Exception:
        pass
    return out


def _slot_needs_history(state, date, key, now_seconds):
    """True when an opening slot should trigger a /twod-results fetch
    right now (v1.3.2): a null slot past slot+12min (missed capture —
    fill it), or a tick-only slot (no setlive_2d yet) past slot+20min,
    when the live poll window has closed and history is the late
    override. A slot that already has setlive_2d never needs history.
    The tick-only threshold is slot+20min (not +12): before then the
    live poll is still running and the history value is still "--"
    under the Free delay, so an earlier fetch would only burn a call."""
    rec = get_slot(state, date, key)
    if rec is None:
        return now_seconds >= SLOT_TARGETS[key] + SETLIVE_HISTORY_MIN_AGE_MINUTES * 60
    if rec.get("setlive_2d") is not None:
        return False
    return now_seconds >= SLOT_TARGETS[key] + SETLIVE_POLL_CAP_MINUTES * 60


def apply_setlive_history_fill(state, date, key, internet, modern, now):
    """Fill a missed opening slot from the SetLive history, or upgrade a
    tick-only one (v1.3.2). Creates the record ONLY when the slot is
    still null — the record carries no tick (set/value null): the app
    shows the SetLive numbers via modern_2d / setlive_2d and falls back
    to the slot's own 2d for Internet. When the record EXISTS but is
    tick-only (no setlive_2d yet), this is the LATE override: add
    setlive_2d + modern_2d + source "setlive-history" + "backfilled"
    and set the displayed 2d to the internet value, but KEEP the tick
    set/value/tick_2d/capturedAt. A record that already has setlive_2d
    (live override or an earlier fill) is never touched. source is
    "setlive-history" (the app v1.4.7 accepts it for display) with a
    "backfilled" flag for debugging. Returns True when a record was
    created or upgraded."""
    if internet is None:
        return False
    day_slots = state.setdefault("slots", {}).setdefault(date, {})
    rec = day_slots.get(key)
    if rec is None:
        day_slots[key] = {
            "set": None,
            "value": None,
            "2d": internet,
            "capturedAt": fmt_time(now),
            "tick_2d": None,
            "setlive_2d": internet,
            "modern_2d": modern,
            "source": "setlive-history",
            "backfilled": True,
            "setliveAt": fmt_time(now),
        }
        return True
    if rec.get("setlive_2d") is not None:
        return False
    if "tick_2d" not in rec:
        rec["tick_2d"] = rec.get("2d")
    rec["2d"] = internet
    rec["setlive_2d"] = internet
    rec["modern_2d"] = modern
    rec["source"] = "setlive-history"
    rec["backfilled"] = True
    rec["setliveAt"] = fmt_time(now)
    return True


# ---------------------------------------------------------------------------
# SetLive 3D (v1.3) — official GLO-backed 3D. v1.3 made it the PRIMARY
# source on draw days; v1.3.4 flips it back to FALLBACK (see the Dec 1
# evidence below) — the GLO fast portals are primary again.
#
# VERIFIED on the Free plan (Dec 1 13:30, live curl from Outline-1):
#   GET /threed-result-latest -> {"result": 1, "message": "success",
#     "data": {"draw_date": "2026-11-16",
#              "first_prize_number": "645654", "threed_number": "654",
#              "source": "glo", "has_full_prize_data": true,
#              "pdf_url": "...", "pdf_source_url": "...",
#              "pdf_archived_at": "2026-11-16T15:49:14+06:30",
#              "youtube_url": "...", "period": [43, 44], ...}}
# plus a "schedule" object (per docs, since 1.13.0): next_draw_date and
# today's draw state in Myanmar time — phase is "upcoming" before the
# live draw, "drawing" from window_start until the result is stored,
# "delayed" if it is still missing after the last scheduled sync, "done"
# once it is, null on other days. Docs: poll at most every 5 minutes
# while "drawing".
#
# WHY THE FLIP (v1.3.4, Dec 1 pm2 log, grep "3D:"): SetLive NEVER
# delivered on Dec 1 — polls at 15:36, 15:42, 15:47, 15:52, 15:57 all
# answered "2026-11-16 already stored (phase ?)", i.e. the answer
# still served the OLD Nov 16 draw with no phase field, 40 min after
# the Dec 1 draw. GLO won: 16:00:07 "no SetLive result by 16:00,
# falling back to GLO scrape" -> 16:00:08 "fast portal first prize
# 272375 for 2026-12-01 (last2 pending)" -> 16:15:20 "GLO confirmed
# first prize 272375". The old GLO-primary code (fast-poll from 14:30)
# would have caught it ~15:17-15:18, inside Po's 15:20 deadline.
#
# Polling plan (v1.3.4, draw days, 1st/16th; v1.3.5: the live cycle
# is 7 s, so the fast portals are gated to at most every 30 s —
# see last_glo_fast_check in cycle step 3): GLO fast portals from
# 14:30 until the first prize is stored. SetLive is
# polled ONLY from 16:00, and only while GLO still has nothing — its
# existing gate (_setlive_3d_due: 5-min cadence once past 15:00 with
# unknown phase; the 14:00-14:30 hourly phase check no longer runs,
# because the phase is irrelevant to the post-16:00 cadence) and the
# 20/day cap still bound it. A stored result (either source) ends all
# 3D polling for the day; the 15-min GLO cadence still confirms the
# stored result via POST (fills last2). Non-draw days: at most ONE
# SetLive check per day, only when the current period's result is
# missing from history (covers a missed draw day, e.g. the server was
# down). A per-day cap of 20 polls bounds the worst case (~48/mo).
# ---------------------------------------------------------------------------
SETLIVE_3D_URL = "https://setlive.myanmarnode.com/api/v1/threed-result-latest"
SETLIVE_3D_DRAW_START_HOUR = 14          # start polling at 14:00 Yangon
SETLIVE_3D_DRAWING_INTERVAL_SECONDS = 300
SETLIVE_3D_IDLE_INTERVAL_SECONDS = 3600
SETLIVE_3D_FALLBACK_CUTOFF_MINUTES = 16 * 60   # 16:00 -> SetLive fallback
SETLIVE_3D_MAX_POLLS_PER_DAY = 20
SETLIVE_3D_PHASES = ("upcoming", "drawing", "delayed", "done")


def fetch_setlive_3d(key, timeout=10):
    """GET /threed-result-latest. Same (parsed, error, code) triple as
    fetch_setlive; never raises, never logs the key."""
    return fetch_setlive_json(SETLIVE_3D_URL, key, timeout=timeout)


def _setlive_3d_six_digit(value):
    """Normalise a first-prize field to a 6-digit string, or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            n = int(value)
        except Exception:
            return None
        return "%06d" % n if 0 <= n <= 999999 else None
    if isinstance(value, str):
        v = value.strip().replace(",", "").replace(" ", "")
        if re.fullmatch(r"\d{6}", v):
            return v
        return None
    return None


def _setlive_3d_three_digit(value):
    """Normalise a threed_number field to a 3-digit string, or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            n = int(value)
        except Exception:
            return None
        return "%03d" % n if 0 <= n <= 999 else None
    if isinstance(value, str):
        v = value.strip().replace(",", "").replace(" ", "")
        if re.fullmatch(r"\d{1,3}", v):
            return "%03d" % int(v)
        return None
    return None


def _setlive_3d_date(value):
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        return value.strip()
    return None


def extract_setlive_3d(root):
    """Pull the latest 3D draw out of a /threed-result-latest response.
    Returns {"draw_date", "first_prize", "last3", "phase",
    "next_draw_date", "result_by"} with missing pieces as None. The
    exact shape is mostly verified (see the header note) but several
    layouts are tried; unknown structure is ignored and this function
    never raises."""
    result = {"draw_date": None, "first_prize": None, "last3": None,
              "phase": None, "next_draw_date": None, "result_by": None}
    try:
        if not isinstance(root, dict):
            return result
        if root.get("result") == 0:
            return result  # error shape: {"result": 0, "message": ...}
        data = root.get("data")
        if not isinstance(data, dict):
            data = root

        # 1. Flat keys (verified shape).
        result["draw_date"] = _setlive_3d_date(data.get("draw_date"))
        result["first_prize"] = _setlive_3d_six_digit(
            data.get("first_prize_number") or data.get("first_prize")
            or data.get("firstPrize"))
        result["last3"] = _setlive_3d_three_digit(
            data.get("threed_number") or data.get("threed") or data.get("last3"))

        # 2. Nested containers: data["latest"/"result"/"draw"] dicts.
        if result["first_prize"] is None or result["draw_date"] is None:
            for ckey in ("latest", "result", "draw", "current"):
                sub = data.get(ckey)
                if not isinstance(sub, dict):
                    continue
                if result["draw_date"] is None:
                    result["draw_date"] = _setlive_3d_date(sub.get("draw_date"))
                if result["first_prize"] is None:
                    result["first_prize"] = _setlive_3d_six_digit(
                        sub.get("first_prize_number") or sub.get("first_prize")
                        or sub.get("firstPrize"))
                if result["last3"] is None:
                    result["last3"] = _setlive_3d_three_digit(
                        sub.get("threed_number") or sub.get("threed")
                        or sub.get("last3"))

        # 3. last3 derives from the first prize when not given outright.
        if result["last3"] is None and result["first_prize"] is not None:
            result["last3"] = result["first_prize"][-3:]

        # 4. Schedule / phase (verified via docs; field may be absent).
        sched = data.get("schedule")
        if isinstance(sched, dict):
            phase = sched.get("phase")
            if isinstance(phase, str):
                phase = phase.strip().lower()
                if phase in SETLIVE_3D_PHASES:
                    result["phase"] = phase
            result["next_draw_date"] = _setlive_3d_date(sched.get("next_draw_date"))
            rb = sched.get("result_by")
            if isinstance(rb, str) and rb.strip():
                result["result_by"] = rb.strip()
        # A top-level phase (some answers flatten it) is also accepted.
        if result["phase"] is None:
            phase = data.get("phase")
            if isinstance(phase, str):
                phase = phase.strip().lower()
                if phase in SETLIVE_3D_PHASES:
                    result["phase"] = phase
    except Exception:
        pass
    return result


def record_3d_from_setlive(state, extracted, now):
    """Store a SetLive 3D draw. The current period's draw goes into
    glo_cached (so has_current_period_result() sees it and polling
    stops) and into history; an older draw goes into history only.
    Returns True when anything was newly stored."""
    draw_date = extracted.get("draw_date")
    first = extracted.get("first_prize")
    if not draw_date or not first:
        return False
    last3 = extracted.get("last3") or first[-3:]
    entry = {
        "drawDateKey": draw_date,
        "displayDate": draw_date,
        "firstPrize": first,
        "last3": last3,
        "last2": None,
        "source": "setlive",
    }
    changed = False
    if not any(h.get("date") == draw_date
               and h.get("firstPrize") == first
               for h in state.get("history3d", [])):
        append_history(state, entry)
        changed = True
    period_key = fmt_date(current_period(now))
    if draw_date == period_key:
        cached = state.get("glo_cached")
        if not (cached and cached.get("drawDateKey") == period_key
                and cached.get("firstPrize") == first):
            state["glo_cached"] = entry
            changed = True
    return changed


def live_bar_thai(state, now):
    """The first prize the Live bar may show right now, or None when it
    must stay BLANK (Po, Dec 1): on a draw day (1st/16th) the previous
    draw's number must not be shown from the morning until TODAY's
    result is actually stored. Once today's entry exists it is shown;
    on non-draw days the newest stored draw is shown; None when the
    history is empty."""
    hist = state.get("history3d", [])
    today_key = fmt_date(current_period(now))
    for h in hist:
        if h.get("date") == today_key and h.get("firstPrize"):
            return h["firstPrize"]
    if now.day in (1, 16):
        return None
    return hist[0].get("firstPrize") if hist else None


# ---------------------------------------------------------------------------
# SetLive market prices (v1.3) — gold + dollar for the app's Live bar.
#
# Docs: "Myanmar gold, world gold, foreign currency and petrol prices.
# Every plan, Free included, gets the latest quotes with up/down deltas
# and the currency converter". GET /market-prices returns the latest
# Myanmar gold grades, world gold, every currency and the four fuels of
# one petrol region in a single call; each item carries the series
# descriptor, the newest quote with up/down deltas and a stale flag.
# GET /market-prices/gold is the Myanmar-gold-only call (MMK per
# kyattha, grades 16 Pe Ye / 15 Pe Ye / New 16 / New 15, buy/sell +
# deltas); GET /market-prices/currencies the currency-only call.
#
# The /market-prices response shape is VERIFIED from the live Dec 1
# 16:00 fetch (pm2 log): top-level keys as_of/currencies/gold/petrol/
# regions/world_gold; `currencies` is a LIST of items shaped
# {"series": {"id": 42, "kind": "currency", "code": "usd", "slug":
# "currency-usd", "name": {"en": "United States Dollar", "my": "..."},
# "unit": "unit", "quote_type": "two_way", "quote_currency": "MMK",
# "symbol": "$", "region": null}, "quote": {"recorded_at": ...,
# "date": "2026-12-01", "buy": "5210", "sell": "5310", ...}} — the
# code lives in series.code and the prices in quote (as STRINGS);
# `gold` is a list of grade items shaped {"series": {"code":
# "16peye", ...}, "quote": {"buy": "10170000", "sell": "10270000"},
# "stale": false}. The parser below still tries the older layouts
# too (v1.3/v1.3.1 guesses) and never crashes; a failed fetch keeps
# serving the last cached values; a failed slot retries at most once
# an hour so a broken endpoint cannot burn credits.
# (08:00, 12:00, 16:00 Yangon, ~90 calls/month). A failed fetch keeps
# serving the last cached values; a failed slot retries at most once an
# hour so a broken endpoint cannot burn credits.
# ---------------------------------------------------------------------------
SETLIVE_PRICES_URL = "https://setlive.myanmarnode.com/api/v1/market-prices"
PRICE_SLOTS = ("0800", "1200", "1600")   # Yangon HHMM
PRICE_FETCH_RETRY_SECONDS = 3600
GOLD_GRADE_PREFERENCE = ("16peye", "16_peye", "16-peye", "16", "new16",
                         "15peye", "15_peye", "15-peye", "15", "new15")


def fetch_setlive_prices(key, timeout=10):
    """GET /market-prices. Same (parsed, error, code) triple as
    fetch_setlive; never raises, never logs the key."""
    return fetch_setlive_json(SETLIVE_PRICES_URL, key, timeout=timeout)


def _price_number(value):
    """Parse a price that may arrive as a number or a string with
    commas/spaces ("5,420.00", "7,650,000"). Returns float or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            f = float(value)
        except Exception:
            return None
        return f if f > 0 else None
    if isinstance(value, str):
        v = value.strip().replace(",", "").replace(" ", "")
        if not v:
            return None
        try:
            f = float(v)
        except ValueError:
            return None
        return f if f > 0 else None
    return None


def _price_field(item, keys):
    """Read a numeric field from an item dict, also looking one level
    into nested quote dicts ("quote", "latest", "newest", "newest_quote")."""
    if not isinstance(item, dict):
        return None
    for key in keys:
        v = _price_number(item.get(key))
        if v is not None:
            return v
    for nest in ("quote", "latest", "newest", "newest_quote", "data"):
        sub = item.get(nest)
        if isinstance(sub, dict):
            for key in keys:
                v = _price_number(sub.get(key))
                if v is not None:
                    return v
    return None


def _norm_code(value):
    """Normalize an identifying code for comparison: lowercase, all
    non-alphanumerics stripped ("US Dollar" -> "usdollar",
    "USDMMK" -> "usdmmk", "16 Pe Ye" -> "16peye")."""
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value.strip().lower() if ch.isalnum())


def _looks_like_price_item(container):
    """True when a dict is itself one price item (has price fields at
    the top level), rather than a container of items keyed by code."""
    if not isinstance(container, dict):
        return False
    return any(k in container for k in (
        "buy", "sell", "rate", "mid", "price", "value", "bid", "ask",
        "buy_price", "sell_price", "buy_rate", "sell_rate"))


def _grade_label(value):
    """A gold grade label from a string ("16 Pe Ye", "16ပဲရည်"), a
    bare grade number (16 -> "16 Pe Ye"), or a nested label dict.
    Returns the label string or None."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if float(value) == int(value) and int(value) in (15, 16):
            return "%d Pe Ye" % int(value)
    if isinstance(value, dict):
        for k in ("name", "label", "code", "title"):
            v = value.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    return None


def _price_item_code(item):
    """The identifying code/name of a price item, lowercased, or ''."""
    if not isinstance(item, dict):
        return ""
    for key in ("code", "series_code", "series", "name", "grade", "currency",
                "currency_code", "currencyCode", "symbol", "ccy", "from",
                "key", "label", "title"):
        v = item.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip().lower()
    # v1.3.3: the verified /market-prices shape nests the descriptor in
    # item["series"] ({"code": "usd", "slug": "currency-usd", "name":
    # {"en": "United States Dollar", "my": "..."}}) — the item itself
    # has no top-level code/name, so without this every item looked
    # anonymous and the USD match always missed.
    series = item.get("series")
    if isinstance(series, dict):
        for key in ("code", "slug", "name"):
            v = series.get(key)
            if isinstance(v, str) and v.strip():
                return v.strip().lower()
    return ""


def _pick_gold_item(container):
    """Pick the headline Myanmar gold item: 16 Pe Ye preferred, then any
    other grade. container may be a list of items, a dict keyed by
    grade code, or a single flat item dict {"buy": ..., "sell": ...}.
    Returns the item dict or None."""
    if isinstance(container, dict) and _looks_like_price_item(container):
        return container
    items = []
    if isinstance(container, list):
        items = [i for i in container if isinstance(i, dict)]
    elif isinstance(container, dict):
        # {"16peye": {...}, "15peye": {...}} or {"items": [...]}
        nested = container.get("items")
        if isinstance(nested, list):
            items = [i for i in nested if isinstance(i, dict)]
        else:
            for code, sub in container.items():
                if isinstance(sub, dict):
                    merged = dict(sub)
                    merged.setdefault("code", code)
                    items.append(merged)
    if not items:
        return None
    for pref in GOLD_GRADE_PREFERENCE:
        needle = pref.replace("_", "").replace("-", "")
        for item in items:
            code = _price_item_code(item).replace("_", "").replace("-", "").replace(" ", "")
            if needle and needle in code:
                return item
    return items[0]


def _pick_currency_item(container, want="usd"):
    """Pick one currency item by code from a list, a code-keyed dict,
    or a single flat item dict. Matching is normalized ("US Dollar",
    "USDMMK" both match "usd"); exact matches win over substring
    matches so "USD" beats "USDX" when both exist."""
    items = []
    if isinstance(container, dict) and _looks_like_price_item(container):
        items = [container]
    elif isinstance(container, list):
        items = [i for i in container if isinstance(i, dict)]
    elif isinstance(container, dict):
        nested = container.get("items")
        if isinstance(nested, list):
            items = [i for i in nested if isinstance(i, dict)]
        else:
            for code, sub in container.items():
                if isinstance(sub, dict):
                    merged = dict(sub)
                    merged.setdefault("code", code)
                    items.append(merged)
                elif isinstance(sub, (int, float, str)):
                    items.append({"code": code, "rate": sub})
    want_n = _norm_code(want)
    for item in items:
        if _norm_code(_price_item_code(item)) == want_n:
            return item
    for item in items:
        code = _norm_code(_price_item_code(item))
        if code and want_n in code:
            return item
    return None


def _usd_from_item(item):
    """The single USD/MMK quote from a currency item dict: sell first
    (v1.3.3: the displayed dollar price is the sell price, consistent
    with gold's sell display — the 16:00 Dec 1 answer carries buy 5210
    / sell 5310 and the Live bar shows 5310), then mid / rate / value
    / price / mmk, then buy as a last resort. Returns float or None."""
    usd = _price_field(item, ("sell", "sell_price", "sell_rate", "ask",
                              "kyattha_sell", "kyattha_mmk_sell",
                              "mmk_sell"))
    if usd is None:
        usd = _price_field(item, ("mid", "rate", "value", "price", "mmk"))
    if usd is None:
        usd = _price_field(item, ("buy", "buy_price", "buy_rate", "bid",
                                  "kyattha_buy", "kyattha_mmk_buy", "mmk_buy"))
    return usd


def _log_prices_shape(payload, slot):
    """One debug line per prices fetch: the response's top-level keys,
    the gold item's keys, and the first 400 chars of the currencies
    fragment — so the next deploy reveals the exact /market-prices
    shape if USD or the grade still miss. Never logs key material
    (only structure + a short fragment). Never raises."""
    try:
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            log("SetLive prices slot %s: response has no data dict" % slot)
            return
        top_keys = sorted(str(k) for k in data.keys())
        gold_keys = None
        for k in ("myanmar_gold", "gold", "myanmarGold"):
            v = data.get(k)
            if isinstance(v, dict):
                gold_keys = sorted(str(x) for x in v.keys())
                break
            if isinstance(v, list) and v and isinstance(v[0], dict):
                gold_keys = sorted(str(x) for x in v[0].keys())
                break
        cur = None
        for k in ("currencies", "currency", "exchange_rates", "rates",
                  "exchange", "fx", "forex", "currency_rates"):
            if k in data:
                cur = data[k]
                break
        log("SetLive prices slot %s: keys %s; gold keys %s; currencies: %.400s"
            % (slot, top_keys, gold_keys, cur))
    except Exception:
        pass


def extract_prices(root):
    """Pull headline gold + USD/MMK out of a /market-prices response.
    Returns {"gold": {"grade", "buy", "sell"} | None,
             "usd_mmk": float | None}. Never raises; missing pieces are
    None (the caller serves cached values instead)."""
    out = {"gold": None, "usd_mmk": None}
    try:
        if not isinstance(root, dict):
            return out
        if root.get("result") == 0:
            return out  # error shape
        data = root.get("data")
        if not isinstance(data, dict):
            data = root

        # --- Gold: myanmar_gold, gold, or a generic items list. ---
        gold_item = None
        for key in ("myanmar_gold", "gold", "myanmarGold"):
            if key in data:
                gold_item = _pick_gold_item(data.get(key))
                if gold_item is not None:
                    break
        if gold_item is None:
            items = data.get("items")
            if isinstance(items, list):
                gold_items = [i for i in items if isinstance(i, dict)
                              and ("gold" in _price_item_code(i)
                                   or (i.get("kind") or i.get("type") or "")
                                   .lower().find("gold") >= 0)]
                if gold_items:
                    gold_item = _pick_gold_item(gold_items)
        if gold_item is not None:
            buy = _price_field(gold_item, ("buy", "buy_price", "buy_rate",
                                           "bid", "kyattha_buy",
                                           "kyattha_mmk_buy", "mmk_buy"))
            sell = _price_field(gold_item, ("sell", "sell_price", "sell_rate",
                                            "ask", "kyattha_sell",
                                            "kyattha_mmk_sell", "mmk_sell"))
            if sell is None:
                sell = _price_field(gold_item, ("price", "rate", "value", "mid"))
            if buy is None:
                buy = _price_field(gold_item, ("price", "rate", "value", "mid"))
            # Grade label (v1.3.1): the live Dec 1 fetch parsed the gold
            # values but grade came back null — the label lives under a
            # key we did not read. Try every plausible label key on the
            # item, then a sibling field on the parent dict.
            grade = None
            for gk in ("code", "name", "grade", "purity", "type", "label",
                       "title", "karat", "series", "series_code"):
                grade = _grade_label(gold_item.get(gk))
                if grade is not None:
                    break
            if grade is None:
                for gk in ("gold_grade", "grade", "purity", "gold_purity"):
                    grade = _grade_label(data.get(gk))
                    if grade is not None:
                        break
            if buy is not None or sell is not None:
                out["gold"] = {"grade": grade, "buy": buy, "sell": sell}

        # --- USD/MMK (v1.3.1): the live Dec 1 fetch parsed gold but
        # usd_mmk came back null, so the currencies layout differs from
        # every shape v1.3 tried. Search more container keys (also at
        # the root level, not only under data), match codes loosely
        # ("US Dollar", "USDMMK"), and accept a USD item/dict/list
        # under a USD-named flat key.
        # v1.3.3: the Dec 1 16:00 log settled it — currencies is a list
        # of {series: {code}, quote: {buy, sell}} items; _price_item_code
        # now reads series.code, so _pick_currency_item finds "usd" and
        # _usd_from_item returns the SELL price. The broad fallbacks
        # below stay for other layouts. ---
        usd_item = None
        for scope in (data, root):
            if not isinstance(scope, dict):
                continue
            for key in ("currencies", "currency", "exchange_rates", "rates",
                        "exchange", "fx", "forex", "currency_rates",
                        "currencies_mmk", "usd_rates", "money", "fx_rates"):
                if key in scope:
                    usd_item = _pick_currency_item(scope.get(key), "usd")
                    if usd_item is not None:
                        break
            if usd_item is not None:
                break
        if usd_item is None:
            items = data.get("items")
            if isinstance(items, list):
                usd_item = _pick_currency_item(items, "usd")
        if usd_item is not None:
            out["usd_mmk"] = _usd_from_item(usd_item)
        if out["usd_mmk"] is None:
            # Flat layout: a bare number, or an item dict/list, under a
            # USD-named key at the data (or root) level. Keys are
            # matched case-insensitively ("USD", "usd", "US Dollar",
            # "USDMMK").
            for scope in (data, root):
                if not isinstance(scope, dict):
                    continue
                for k, v in scope.items():
                    if not isinstance(k, str):
                        continue
                    if _norm_code(k) in ("usd", "usdmmk", "usdollar",
                                         "usdollarmmk", "dollar"):
                        num = _price_number(v)
                        if num is not None:
                            out["usd_mmk"] = num
                            break
                        if isinstance(v, dict):
                            usd = _usd_from_item(v)
                            if usd is not None:
                                out["usd_mmk"] = usd
                                break
                        if isinstance(v, list):
                            item = _pick_currency_item(v, "usd")
                            if item is not None:
                                usd = _usd_from_item(item)
                                if usd is not None:
                                    out["usd_mmk"] = usd
                                    break
                if out["usd_mmk"] is not None:
                    break
    except Exception:
        pass
    return out


def prices_slot_due(now, prices_state, last_failed_epoch=0.0):
    """Which price slot (HHMM) is due right now, or None. A slot is due
    once its time has passed today and it has not been fetched yet
    today. After a failed fetch, the same slot retries at most once an
    hour. prices_state is state["prices"] (date, slots_done, ...)."""
    today = fmt_date(now)
    if prices_state.get("date") != today:
        done = set()
    else:
        done = set(prices_state.get("slots_done") or [])
    now_hhmm = "%02d%02d" % (now.hour, now.minute)
    for slot in PRICE_SLOTS:
        if slot in done:
            continue
        if now_hhmm < slot:
            continue
        if last_failed_epoch and (time.time() - last_failed_epoch) < PRICE_FETCH_RETRY_SECONDS:
            return None
        return slot
    return None


def prices_response(state):
    """Build the /api/prices payload from state. Never crashes; missing
    values are null (the app shows '--')."""
    try:
        prices = state.get("prices") or {}
        gold = prices.get("gold") or {}
        return {
            "date": prices.get("date") or fmt_date(now_yangon()),
            "gold": {
                "grade": gold.get("grade"),
                "kyattha_mmk_buy": gold.get("buy"),
                "kyattha_mmk_sell": gold.get("sell"),
            },
            "usd_mmk": prices.get("usd_mmk"),
            "updatedAt": prices.get("updatedAt"),
        }
    except Exception:
        return {"date": fmt_date(now_yangon()),
                "gold": {"grade": None, "kyattha_mmk_buy": None,
                         "kyattha_mmk_sell": None},
                "usd_mmk": None, "updatedAt": None}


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
    # v1.3.4: the number now lives in an embedded JSON blob —
    # "prizes":{"1":{"info":[1,6000000],"data":["272375"]},...} — the
    # visible text after the label is CSS, not digits (verified live
    # Dec 1: kapook parsed, thairath's old text search did not).
    m = re.search(r'"prizes"\s*:\s*\{\s*"1"\s*:\s*\{[^}]*"data"\s*:\s*\[\s*"(\d{6})"', html)
    if m:
        return m.group(1)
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
            "prices": {"date": None, "slots_done": [], "gold": None,
                       "usd_mmk": None, "updatedAt": None},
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
        state.setdefault("prices", {"date": None, "slots_done": [], "gold": None,
                                   "usd_mmk": None, "updatedAt": None})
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
    def __init__(self, state_path, poll_seconds=7, setlive_key=None):
        self.state_path = state_path
        self.poll_seconds = poll_seconds
        self.state = load_state(state_path)
        self.last_glo_check = 0.0
        # v1.3.5: the live cycle is 7 s now, but the Thai fast portals
        # stay at most every 30 s — the draw-day fast branch below is
        # gated on this (sim-clock, now_yangon) so the portal load
        # does not 4x. None = never checked yet.
        self.last_glo_fast_check = None
        # SetLive (v1.2): explicit key wins (tests), else key file / env.
        # No key -> the server runs exactly like v1.1 (tick-only).
        self.setlive_key = setlive_key if setlive_key is not None else load_setlive_key()
        self.setlive_auth_failed = False
        self.setlive_last_poll = {}  # "YYYY-MM-DD/key" -> epoch seconds
        self.setlive_done = {}       # "YYYY-MM-DD/key" -> True once applied
        # SetLive closed days (v1.3.2): "YYYY-MM-DD" once a SetLive
        # answer (live or history) says today is a closed/holiday day —
        # 2D polling stops for that day. In-memory only; a restart just
        # re-learns it from the next answer (one call).
        self.setlive_closed_day = None
        # SetLive 3D (v1.3): phase + poll gating live in memory only; a
        # restart just re-polls once, which is harmless.
        self.setlive_3d_last_poll = 0.0
        self.setlive_3d_phase = None
        self.setlive_3d_polls = {}   # "YYYY-MM-DD" -> count (cap 20/day)
        self.setlive_3d_exhausted = False  # True once the 16:00 cutoff hit
        self.setlive_3d_daily_checked = None  # date of the last non-draw-day check
        # Per-feature auth failures (v1.3): a 401/403 on the 3D or prices
        # endpoint disables ONLY that feature. The shared flag below is
        # set only by the 2D endpoint (the key check); a bad key stops
        # everything, a plan-gated endpoint must not kill the 2D override.
        self.setlive_3d_auth_failed = False
        self.prices_auth_failed = False
        # Market prices (v1.3): last failed fetch, for the 1-hour retry gate.
        self.prices_last_failed = 0.0
        # SetLive history backfill (v1.3.1): epoch of the last history
        # fetch (0.0 = never, so the first cycle after startup is due
        # when a slot needs filling), per-slot retry stamps
        # ("YYYY-MM-DD/key@offset-minutes") already attempted today, and
        # a per-feature auth flag (a 401/403 on /twod-results disables
        # ONLY the backfill).
        self.setlive_history_last = 0.0
        self.setlive_history_checked = set()
        self.setlive_history_auth_failed = False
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
        if ext.get("closed"):
            # No SET trading today — stop 2D polling for the day.
            if self.setlive_closed_day != today:
                log("SetLive slot %s: today is a closed/holiday day, "
                    "no further 2D polls" % key)
            self.setlive_closed_day = today
            return True  # a charged call happened; persist the count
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

    def _poll_setlive_history(self, now, reason):
        """One /twod-results fetch; fills any still-null opening slot
        whose live window has closed (slot+12min) with the history's
        internet/modern values. Returns True when the state changed or a
        charged call happened (so the count persists). A 401/403
        disables ONLY the backfill."""
        self.setlive_history_last = time.time()
        payload, err, code = fetch_setlive_history(self.setlive_key)
        if err is not None:
            if code in (401, 403):
                self.setlive_history_auth_failed = True
                log("SetLive history disabled: %s (history only; 2D/3D/prices keep running)" % err)
            else:
                log("SetLive history fetch failed (%s): %s" % (reason, err))
            return False
        note_setlive_call(self.state, now, "history %s" % reason)
        today = fmt_date(now)
        now_seconds = now.hour * 3600 + now.minute * 60 + now.second
        ext = extract_setlive_history(payload, today)
        if ext.get("closed"):
            # No SET trading today — stop 2D polling for the day.
            if self.setlive_closed_day != today:
                log("SetLive history (%s): today is a closed/holiday day, "
                    "no further 2D polls" % reason)
            self.setlive_closed_day = today
        filled = False
        for key in OPEN_SLOTS:
            if not _slot_needs_history(self.state, today, key, now_seconds):
                continue
            vals = ext.get(key) or {}
            rec_before = get_slot(self.state, today, key)
            tick_before = ((rec_before or {}).get("tick_2d")
                           or (rec_before or {}).get("2d"))
            if apply_setlive_history_fill(self.state, today, key,
                                          vals.get("internet"),
                                          vals.get("modern"), now):
                if rec_before is None:
                    log("SetLive history (%s): slot %s filled — internet %s, modern %s"
                        % (reason, key, vals.get("internet"),
                           vals.get("modern") if vals.get("modern") is not None else "--"))
                else:
                    log("SetLive history (%s): slot %s upgraded to SetLive — "
                        "internet %s, modern %s (tick %s kept)"
                        % (reason, key, vals.get("internet"),
                           vals.get("modern") if vals.get("modern") is not None else "--",
                           tick_before if tick_before is not None else "?"))
                filled = True
        if not filled:
            log("SetLive history (%s): nothing to fill or upgrade for %s"
                % (reason, today))
        return True  # a charged call happened; persist the count

    def _history_backfill_due(self, now, now_seconds, today):
        """True when the hourly/startup sweep should run: a key is set,
        the history endpoint is not auth-disabled, some opening slot for
        today still needs history (null past slot+12min, or tick-only
        past slot+20min — see _slot_needs_history), and the last
        history fetch was at least SETLIVE_HISTORY_INTERVAL_SECONDS
        ago (0.0 = never, so the first cycle after startup is due when
        a slot needs filling)."""
        if not self.setlive_key or self.setlive_auth_failed or self.setlive_history_auth_failed:
            return False
        if time.time() - self.setlive_history_last < SETLIVE_HISTORY_INTERVAL_SECONDS:
            return False
        for key in OPEN_SLOTS:
            if _slot_needs_history(self.state, today, key, now_seconds):
                return True
        return False

    def _setlive_3d_due(self, now, now_minutes):
        """True when a SetLive 3D poll is due right now. v1.3.4: this
        gate is only reached from 16:00 (SetLive is the fallback now),
        so the 14:00-14:30 hourly phase check below never fires — the
        phase is unknown at 16:00 and the else branch already polls
        every 5 min then. Capped at SETLIVE_3D_MAX_POLLS_PER_DAY/day."""
        if now_minutes < SETLIVE_3D_DRAW_START_HOUR * 60:
            return False
        today = fmt_date(now)
        if self.setlive_3d_polls.get(today, 0) >= SETLIVE_3D_MAX_POLLS_PER_DAY:
            return False
        if now_minutes < 14 * 60 + 30:
            interval = SETLIVE_3D_IDLE_INTERVAL_SECONDS
        elif self.setlive_3d_phase in ("drawing", "delayed"):
            interval = SETLIVE_3D_DRAWING_INTERVAL_SECONDS
        elif self.setlive_3d_phase == "upcoming" and now_minutes < 15 * 60:
            interval = SETLIVE_3D_IDLE_INTERVAL_SECONDS
        else:
            interval = SETLIVE_3D_DRAWING_INTERVAL_SECONDS
        return time.time() - self.setlive_3d_last_poll >= interval

    def _poll_setlive_3d(self, now):
        """One SetLive 3D poll. Records today's draw when stored, logs
        the phase otherwise. Returns True when the state changed (or a
        charged call happened, so the count is persisted). A bad key
        disables SetLive for the process."""
        today = fmt_date(now)
        self.setlive_3d_last_poll = time.time()
        self.setlive_3d_polls[today] = self.setlive_3d_polls.get(today, 0) + 1
        payload, err, code = fetch_setlive_3d(self.setlive_key)
        if err is not None:
            if code in (401, 403):
                self.setlive_3d_auth_failed = True
                log("SetLive 3D disabled: %s (3D only; 2D/prices keep running)" % err)
            else:
                log("SetLive 3D poll failed: %s" % err)
            return True  # count nothing (no charged call), but persist state
        note_setlive_call(self.state, now, "3D latest")
        ext = extract_setlive_3d(payload)
        if ext.get("phase") is not None:
            self.setlive_3d_phase = ext["phase"]
        if ext.get("draw_date") is None or ext.get("first_prize") is None:
            log("SetLive 3D: no result yet (phase %s)"
                % (ext.get("phase") or "unknown"))
            return True
        if record_3d_from_setlive(self.state, ext, now):
            log("3D: SetLive first prize %s (last3 %s) for %s (phase %s)"
                % (ext["first_prize"], ext.get("last3") or ext["first_prize"][-3:],
                   ext["draw_date"], ext.get("phase") or "?"))
            return True
        log("SetLive 3D: %s already stored (phase %s)"
            % (ext["draw_date"], ext.get("phase") or "?"))
        return True

    def _poll_prices(self, now, slot):
        """One SetLive market-prices fetch for the given slot (HHMM).
        Success updates state["prices"] and marks the slot done; failure
        keeps the last cached values and arms the 1-hour retry gate.
        Returns True when the state changed."""
        payload, err, code = fetch_setlive_prices(self.setlive_key)
        if err is not None:
            if code in (401, 403):
                self.prices_auth_failed = True
                log("SetLive prices disabled: %s (prices only; 2D/3D keep running)" % err)
            else:
                log("SetLive prices fetch failed for slot %s: %s" % (slot, err))
            self.prices_last_failed = time.time()
            return False
        # v1.3.1: log the response shape (keys + currencies fragment)
        # so the next deploy reveals the exact /market-prices layout
        # if USD or the grade still miss.
        _log_prices_shape(payload, slot)
        note_setlive_call(self.state, now, "prices %s" % slot)
        ext = extract_prices(payload)
        today = fmt_date(now)
        prices = self.state.setdefault("prices", {"date": None, "slots_done": [],
                                                  "gold": None, "usd_mmk": None,
                                                  "updatedAt": None})
        if prices.get("date") != today:
            prices["date"] = today
            prices["slots_done"] = []
        if ext.get("gold") is not None:
            prices["gold"] = ext["gold"]
        if ext.get("usd_mmk") is not None:
            prices["usd_mmk"] = ext["usd_mmk"]
        if ext.get("gold") is None and ext.get("usd_mmk") is None:
            log("SetLive prices slot %s: no gold/USD in the answer, kept cache" % slot)
            self.prices_last_failed = time.time()
            return False
        prices["updatedAt"] = fmt_dt(now)
        if slot not in (prices.get("slots_done") or []):
            prices.setdefault("slots_done", []).append(slot)
        gold = prices.get("gold") or {}
        log("prices slot %s: gold %s %s / USD %s"
            % (slot,
               gold.get("grade") or "?",
               format(gold["sell"], ",.0f") if gold.get("sell") else "--",
               format(prices["usd_mmk"], ",.0f") if prices.get("usd_mmk") else "--"))
        return True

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
        # inside [slot+15min, slot+20min] (v1.3.2: the Free answer is a
        # 15-min-delayed snapshot, so nothing exists before slot+15min —
        # polling earlier only ever saw "--" and burned ~13 calls/slot),
        # at most once a minute per slot, and stop once the confirmed
        # internet value is applied. Tick capture above keeps running;
        # if SetLive yields nothing by slot+20min the tick capture
        # stands. No key -> this whole step is skipped. Sat/Sun are
        # skipped entirely (no SET trading), and once a SetLive answer
        # says today is a closed/holiday day, no further windows run.
        if (self.setlive_key and not self.setlive_auth_failed
                and now.weekday() < 5 and self.setlive_closed_day != today):
            for key in OPEN_SLOTS:
                target = SLOT_TARGETS[key]
                if not (target + SETLIVE_POLL_START_MINUTES * 60 <= now_seconds
                        <= target + SETLIVE_POLL_CAP_MINUTES * 60):
                    continue
                stamp = "%s/%s" % (today, key)
                if self.setlive_done.get(stamp):
                    continue
                last = self.setlive_last_poll.get(stamp, 0.0)
                if time.time() - last < SETLIVE_POLL_INTERVAL_SECONDS:
                    continue
                self.setlive_last_poll[stamp] = time.time()
                changed = self._poll_setlive(key, today, now) or changed

        # 2c. SetLive history backfill (v1.3.1): recover a missed opening
        # slot from /twod-results, or upgrade a tick-only one to the
        # SetLive numbers (v1.3.2 late override). Retries at
        # slot+12/+20/+45min (one call covers both slots), plus the
        # hourly sweep while a slot is still fillable. Each run happens
        # ONLY when a slot actually needs filling, so a normal day costs
        # zero extra calls. A tick-only slot only becomes fillable at
        # slot+20min (see _slot_needs_history) — the +12min retry is
        # for null slots. Sat/Sun and closed days are skipped, like the
        # live poll above.
        if (self.setlive_key and not self.setlive_auth_failed
                and not self.setlive_history_auth_failed
                and now.weekday() < 5 and self.setlive_closed_day != today):
            due_stamps = []
            for key in OPEN_SLOTS:
                if not _slot_needs_history(self.state, today, key, now_seconds):
                    continue
                target = SLOT_TARGETS[key]
                for off in SETLIVE_HISTORY_RETRY_OFFSETS_MINUTES:
                    stamp = "%s/%s@%d" % (today, key, off)
                    if (now_seconds >= target + off * 60
                            and stamp not in self.setlive_history_checked):
                        due_stamps.append(stamp)
            if due_stamps:
                for stamp in due_stamps:
                    self.setlive_history_checked.add(stamp)
                changed = self._poll_setlive_history(now, "retry") or changed
            elif self._history_backfill_due(now, now_seconds, today):
                changed = self._poll_setlive_history(now, "hourly") or changed

        # 3. 3D (v1.3.4): GLO is PRIMARY again on draw days — Dec 1
        # proved SetLive /threed-result-latest never delivers in time
        # (still serving the old Nov 16 draw at 15:57, phase absent),
        # while the GLO fast portals had 272375 at 16:00:08. The fast
        # portals are polled at most every 30 s from 14:30 until the
        # first prize is stored — v1.3.5 gates them on
        # last_glo_fast_check because the live cycle is 7 s now and
        # the portals must not be hit ~4x as often; SetLive is only
        # the fallback, polled from 16:00 while GLO still has nothing,
        # on its existing schedule (_setlive_3d_due: 5-min cadence once
        # past 15:00 with unknown phase) under the 20/day cap — the
        # two sources run in parallel after 16:00 and the first stored
        # result wins. A stored result ends all 3D polling for the
        # day; the 15-min GLO cadence below still confirms it via POST
        # (fills last2). Non-draw days and the backfill keep the v1.2
        # GLO cadence.
        now_minutes = now.hour * 60 + now.minute
        is_draw_day = now.day in (1, 16)
        # Fresh flag each draw day: the 16:00 fallback line must print
        # on every draw day it is needed, not just the first (the flag
        # was never reset in v1.3 — Dec 16 would have stayed silent).
        # Resetting before 16:00 is safe: the flag is only read at or
        # after the cutoff, and a stored result skips that branch.
        if is_draw_day and now_minutes < SETLIVE_3D_FALLBACK_CUTOFF_MINUTES:
            self.setlive_3d_exhausted = False
        if is_draw_day and not has_current_period_result(self.state, now):
            if is_draw_pending(now):
                # v1.3.5 gate: the live cycle is 7 s, but the fast
                # portals stay at most every 30 s (sim-clock, so the
                # mocked now_yangon in tests drives it too). Without
                # this the portal load would rise ~4x.
                if (self.last_glo_fast_check is None
                        or (now - self.last_glo_fast_check).total_seconds() >= 30):
                    # GLO primary: fast portals at most every 30 s
                    # from 14:30.
                    fetch_and_freeze(self.state, now)
                    changed = True
                    self.last_glo_check = time.time()
                    self.last_glo_fast_check = now
            # SetLive fallback (v1.3.4): from 16:00, only while GLO
            # still has nothing. Re-checks the stored result because
            # the GLO branch above may just have stored it — in that
            # case SetLive is never polled (Po: "if GLO already stored
            # the result, SetLive 3D polling stops for the day").
            if (self.setlive_key and not self.setlive_auth_failed
                    and not self.setlive_3d_auth_failed
                    and now_minutes >= SETLIVE_3D_FALLBACK_CUTOFF_MINUTES
                    and not has_current_period_result(self.state, now)):
                if not self.setlive_3d_exhausted:
                    log("3D: no GLO result by 16:00, falling back to SetLive")
                    self.setlive_3d_exhausted = True
                if self._setlive_3d_due(now, now_minutes):
                    changed = self._poll_setlive_3d(now) or changed
        elif time.time() - self.last_glo_check >= 900:
            fetch_and_freeze(self.state, now)
            changed = True
            self.last_glo_check = time.time()

        # 3b. SetLive 3D catch-up on non-draw days (v1.3): at most ONE
        # check per day, only when the current period's result is missing
        # from history (e.g. the server was down on the draw day). The
        # GLO backfill above already covers most misses without credits.
        if (not is_draw_day and self.setlive_key and not self.setlive_auth_failed
                and not self.setlive_3d_auth_failed
                and not has_current_period_result(self.state, now)
                and self.setlive_3d_daily_checked != today
                and now_minutes >= 8 * 60):
            self.setlive_3d_daily_checked = today
            changed = self._poll_setlive_3d(now) or changed

        # 4. Market prices (v1.3): 3x/day (08:00 / 12:00 / 16:00 Yangon),
        # cached in state.json, served from /api/prices. No key -> skip.
        if (self.setlive_key and not self.setlive_auth_failed
                and not self.prices_auth_failed):
            slot = prices_slot_due(now, self.state.get("prices") or {},
                                   self.prices_last_failed)
            if slot is not None:
                changed = self._poll_prices(now, slot) or changed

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
                self._send_json(200, {
                    "history": state.get("history3d", []),
                    "liveBarThai": live_bar_thai(state, now_yangon()),
                })
            elif path == "/api/prices":
                self._send_json(200, prices_response(state))
            else:
                self._send_json(404, {"error": "not found"})

    return Handler


def main():
    ap = argparse.ArgumentParser(description="my2d-server — Myanmar 2D server fetcher")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--state", default="/root/my2d-server/state.json")
    ap.add_argument("--poll-seconds", type=int, default=7)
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
