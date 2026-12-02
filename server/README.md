# my2d-server v1.3.5 — Myanmar 2D server fetcher (for app v1.4.7+)

Server-side fetcher for the Myanmar 2D app. It runs on Outline-1 and does
the fetching the phone used to do, on a fixed schedule:

- Live SET index / trading Value, polled every 7 seconds
- The four daily 2D slot captures (09:30 / 12:01 / 14:00 / 16:30 Yangon)
- Thai GLO 3D history (1st/16th draws, backfilled to ~6 entries)
- **v1.2:** the two opening slots' displayed 2D comes from the SetLive
  feed (the same number every Myanmar 2D app shows — see below)
- **v1.3:** 3D comes from SetLive (`/threed-result-latest`, official
  GLO-backed) on draw days, with the GLO scrape kept only as a
  16:00 fallback (flipped back in v1.3.4 — see below); gold + USD
  prices from SetLive (`/market-prices`,
  3x/day) for the app's Live bar
- **v1.3.1:** the Free plan delays the WHOLE `/twod-result-live`
  answer ~15 min, so the live poll cap is 20 min (the values only
  appear at ~slot+18min), and a missed opening slot is recovered
  from `/twod-results` history (retries at slot+12/+20/+45min plus
  an hourly sweep; never overwrites; source `"setlive-history"`).
  The USD/grade prices parsing is hardened (the first live fetch
  parsed gold but `usd_mmk` and `grade` came back null) and every
  prices fetch logs the response shape for the next deploy.
- **v1.3.2:** the live 2D poll starts at slot+15min ([slot+15min,
  slot+20min], ~6 polls/slot) and Sat/Sun are skipped entirely for
  the 2D poll and the history backfill — the Free plan's 15-min delay
  makes earlier polls pure waste (~400 credits/mo worst, inside the
  Free 500).
- **v1.3.5:** the live poll cycle is 7 s now (was 30 s — Po, Dec 2:
  Live seconds lagged ~10 s behind real time). The draw-day GLO fast
  portals stay at most every 30 s (gated on `last_glo_fast_check`),
  so the Thai portal load does not rise. No APK change — the app
  already fetches every 5 s.
- **v1.3.4:** 3D is back to GLO-primary (see "3D via GLO" below)
  — Dec 1 proved SetLive `/threed-result-latest` never delivers in
  time (still the old Nov 16 draw at 15:57), while GLO had 272375 at
  16:00:08. SetLive is the fallback from 16:00 only. Thairath's page
  shape changed (number now in an embedded JSON blob) — the parser
  reads that first, old text search kept as fallback.
- **v1.3.3:** the USD parser is fixed for the VERIFIED
  `/market-prices` shape (Dec 1 16:00 pm2 log): `currencies` is a
  list of `{series: {code}, quote: {buy, sell}}` items — the code
  lives in `series.code` and the prices in `quote` as strings.
  `usd_mmk` is now the SELL price (5310 on Dec 1; buy 5210),
  consistent with gold's sell display. The grade already resolved
  on the real shape (`"16peye"` stored) — no grade change needed.

The app reads from it when opened — no background service, no
notification, nothing missed, and it opens on plain mobile data (no VPN).

Python standard library ONLY — no pip packages to install.

## Files

- `server.py` — the whole service (API + fetcher + scheduler)
- `ecosystem.config.js` — pm2 config (alternative start method, see step 3)
- `README.md` — this file

## API

- `GET /api/health` → `{"ok": true, "version": "1.3.5", "time": "..."}`
- `GET /api/live` → `{"set": 1467.12, "value": 54916.64, "updatedAt": "2026-11-30 14:19:30", "date": "2026-11-30"}`
- `GET /api/slots?date=YYYY-MM-DD` → `{"date": "...", "slots": {"0930": {...}|null, "1201": ..., "1400": ..., "1630": ...}}`
  An opening slot overridden by SetLive carries extra fields:
  `"tick_2d"` (what the SET ticks gave), `"setlive_2d"`,
  `"modern_2d"`, `"source": "setlive"`, `"setliveAt"`. A slot
  recovered from history (v1.3.1) instead carries `"source":
  "setlive-history"`, `"backfilled": true`, and `set`/`value`/`tick_2d`
  are `null` (no tick). The app reads `"2d"` as before; the extra
  fields are ignored by it.
- `GET /api/3d` → `{"history": [{"date": "2026-11-16", "firstPrize": "645654", "last3": "654"}], "liveBarThai": "645654"}` (newest first). `liveBarThai` is the first prize the Live bar may show right now — `null` on a draw day (1st/16th) until today's result is actually stored, so the bar never shows the previous draw's number on a draw-day morning (Po, Dec 1); on non-draw days it is the newest stored draw.
- `GET /api/prices` → `{"date": "2026-12-01", "gold": {"grade": "16peye", "kyattha_mmk_buy": 7650000, "kyattha_mmk_sell": 7700000}, "usd_mmk": 5420, "updatedAt": "2026-12-01 12:00:41"}` — gold is MMK per kyattha (16 Pe Ye preferred); values are `null` until the first successful fetch, and the last cached values are served when a fetch fails.

State lives in `/root/my2d-server/state.json` (created on first run).
The server listens on `127.0.0.1:8091` only — it is reached from outside
through the Cloudflare tunnel as `https://2dapi.23ledger.com`.

## 3D via GLO (v1.3.4 — flipped back from SetLive-primary)

On draw days (1st/16th) the GLO fast portals (sanook / kapook /
thairath race — first valid result wins) are polled every 30 seconds
from 14:30 until the first prize is stored; the GLO POST then
confirms it ~15 min later (fills `last2`). SetLive
`GET /threed-result-latest` is only the fallback: polled from 16:00
while GLO still has nothing, every 5 minutes under the 20/day cap —
the two sources run in parallel after 16:00 and the first stored
result wins. A stored result ends all 3D polling for the day.

Why the flip: Dec 1 proved SetLive never delivers in time — its
polls at 15:36–15:57 all answered "2026-11-16 already stored (phase
?)" (the old draw, no phase field), 40 min after the Dec 1 draw,
while GLO had first prize 272375 at 16:00:08 and confirmed it at
16:15:20. GLO-primary would have caught it ~15:17–15:18, inside the
15:20 deadline. Non-draw days: at most one SetLive check per day,
only when the current period's result is missing from history (a
missed draw day). Backfill of older draws still uses the GLO POST
path. With no key, 3D runs exactly like v1.2 (GLO scrape only).

Log lines to watch on a draw day: `3D: fast portal first prize
<6 digits> for <date> (last2 pending)` (GLO won), then `3D: GLO
confirmed first prize <6 digits> for <date>` (~15 min later);
`3D: no GLO result by 16:00, falling back to SetLive` (only when
GLO is still empty at 16:00), then `3D: SetLive first prize ...`
or `SetLive 3D: no result yet (phase ...)` / `SetLive 3D: <date>
already stored (phase ...)` (the stale-answer signature — the
answer still serves an old draw).

## Market prices (v1.3)

`GET /market-prices` is fetched 3x/day (08:00, 12:00, 16:00 Yangon —
prices move slowly), cached in `state.json`, and served from
`/api/prices`: the headline Myanmar gold grade (16 Pe Ye preferred,
buy/sell in MMK per kyattha) and the USD/MMK rate. A failed fetch
keeps serving the last cached values with their `updatedAt`; a failed
slot retries at most once an hour. Lucky Number is NOT fetched — its
API (`/number-insights/2d/lucky`) needs the Plus plan ($15/month),
which Po has not approved (Dec 1: gold + dollar first, Lucky later).

Credit budget (Free plan: 500 credits/month, 3 req/min): the live 2D
polls dominate — the Free answer is a 15-min-delayed snapshot, so the
values only appear at ~slot+18min. v1.3.2 polls only inside
[slot+15min, slot+20min]: ~6 polls per slot, ~12/trading day,
~264/mo worst (~176 typical, since the override usually lands at
slot+18min and stops the poll). Sat/Sun are skipped entirely for the
2D poll and the backfill (no SET trading), and a closed/holiday day
stops 2D polling once a SetLive answer says so. 3D SetLive fallback polls ~0/mo on a normal day (only when
GLO has nothing by 16:00 — at most a few per draw day), prices
~90/mo, history backfill ~0 on a normal day.
Total ~400/mo worst — inside the Free 500. One shared monthly
counter (all SetLive calls) with a warning logged at 400. The server
never uses the SSE live stream. (v1.3.1 polled from slot+0 and cost
~950/mo — more than the Free 500; that is what v1.3.2 fixes. The
Starter plan, $5/month, would make the numbers realtime at ~14:03
like kalock, but Po chose the Free route on Dec 1.)

## History backfill (v1.3.1)

A missed opening slot (e.g. Dec 1 09:30, lost before v1.1 was
deployed) is recovered from `GET /twod-results` (60-day history, same
`internet_*`/`modern_*` fields per day). The backfill runs at
slot+12min, slot+20min and slot+45min (one call covers both slots),
plus an hourly sweep while a slot is still fillable, plus once at
startup — but ONLY when a slot actually needs filling, so a normal day
costs zero extra calls. It never touches a record that already has
`setlive_2d` (live override or an earlier fill). A null slot is filled
once its live window has closed (slot+12min); a tick-only slot is
UPGRADED once the live window has closed (slot+20min, v1.3.2 late
override — tick `set`/`value`/`tick_2d`/`capturedAt` are kept, the
displayed `2d` becomes the internet value, source
`"setlive-history"`). This is what fixes a slot like Dec 1 14:00,
whose tick record (Internet 00) stands until the history value (91)
arrives. Filled records carry `"source": "setlive-history"` and
`"backfilled": true` with `set`/`value`/`tick_2d` null. The history
endpoint is delayed the same ~15 min (verified live Dec 1 14:08:
`internet_200`/`modern_200` still `"--"`), which is why the slot+20min
retry is the one that usually catches the values. Sat/Sun are skipped
entirely for the backfill (no SET trading), like the live poll. A
401/403 on `/twod-results` disables ONLY the backfill. The app needs
v1.4.7 to display a backfilled slot (its `fetchSlots` used to skip any
slot with null set/value).

## Market prices parsing (v1.3.1, verified shape v1.3.3)

The first live `/market-prices` fetch (Dec 1 14:18) parsed gold (buy
10,170,000 / sell 10,270,000 MMK per kyattha) but `usd_mmk` and `grade`
came back null — the currencies layout differs from the docs. The
parser now tries every plausible layout: currencies as a code-keyed
dict (`{"USD": 5420}` / `{"USD": {"rate": 5420}}`), a list of items
(`code` / `currency_code` / `name` = "US Dollar" / "USDMMK"), a
single-item dict, a flat `USD` key (number, dict or list), more
container keys (`fx`, `forex`, `exchange`, ...), rates as
comma-strings, and a `mmk` rate field. The grade is read from
`code`/`name`/`grade`/`purity`/`type`/`label`/`title`/`karat` (or a
bare 15/16 number → `"16 Pe Ye"`), plus a sibling `gold_grade` field.
Every prices fetch also logs one debug line with the response's
top-level keys, the gold item's keys, and the first 400 chars of the
currencies fragment — read it with `pm2 logs my2d-server` if USD or
the grade still miss after a deploy.

**v1.3.3 — the shape is now VERIFIED** (Dec 1 16:00 pm2 log):
`currencies` is a list of items shaped `{"series": {"code": "usd",
"slug": "currency-usd", "name": {"en": "United States Dollar", ...}},
"quote": {"buy": "5210", "sell": "5310", ...}}` — the code lives in
`series.code`, the prices in `quote` as strings; `gold` is a list of
grade items shaped `{"series": {"code": "16peye", ...}, "quote":
{"buy": "10170000", "sell": "10270000"}, "stale": false}`. The
parser reads the nested series code (previously every item looked
anonymous, so USD always missed) and `usd_mmk` is the SELL price
(5310), consistent with gold's sell display. The 16:00 fetch also
proved the grade already resolves on this shape (`"16peye"` stored
in `/api/prices`) — no grade change was needed.

## SetLive opening-slot numbers (v1.2)

Why: Dec 1 09:30 kalock showed Modern 96 / Internet 79 while the live
SET ticks gave 04 (09:30) / 09 (09:36) — and every other Myanmar 2D app
showed the same 96/79. Those numbers come from SetLive
(setlive.myanmarnode.com), the shared feed: its docs say the
`modern_*` / `internet_*` fields "are manually updated by an external
source. They may arrive a few minutes after the official draw time." A
person types them in — they are NOT computed from the live ticks, so no
tick-based capture can ever reproduce them.

What v1.2 does: for the two OPENING slots only (09:30 / 14:00) the
server polls `GET /twod-result-live` once a minute inside
[slot+15min, slot+20min] (v1.3.2: was [slot, slot+20min] — the Free
answer is a 15-min-delayed snapshot, so nothing exists before
slot+15min) and lets the SetLive **internet** value override the
slot's displayed `2d` (the app shows the Internet variant, per the Nov
30 decision; the Modern value is stored as `modern_2d`). The
tick-captured set/value stay in the record. A value is accepted when
it is present and (when the answer carries a round_status for the
slot) that status is `confirmed` or `corrected`. If SetLive yields
nothing by slot+20min, the tick capture stands — and the history
backfill (above) recovers or upgrades the slot later. Sat/Sun are
skipped entirely for the 2D poll, and a SetLive answer that says
`is_close_day` / `is_holiday` stops 2D polling for that day. Closing
slots (12:01 / 16:30) are tick based; 3D is SetLive based (see above).

CONFIRMED (Dec 1 14:06, pm2 log) — Free plan "Live 2D 15 minutes
delayed" applies to the WHOLE `/twod-result-live` answer: every poll
logs "answer states delay 15", then "no internet value yet". Kalock
showed the 2:00 numbers at 14:03, but our polls at 14:04/14:05/14:06
still saw nothing. The values are manually entered ~slot+3min, so on
a 15-min-delayed snapshot they only become visible at ~slot+18min —
which is why the poll runs [slot+15min, slot+20min] and why the
backfill exists. The 2D polls cost ~264/mo worst (~176 typical) — see
the credit budget above.

### Install the API key (Termius, host Outline-1)

The server reads the key from `/root/my2d-server/.setlive-key` (first
line) or the `SETLIVE_API_KEY` environment variable. **Never paste the
key in chat and never put it in the repo.** Type it yourself, hidden,
with this command (it reads one line without echoing it, then saves
it — press Enter after typing the key):

read -s KEY; printf '%s' "$KEY" > /root/my2d-server/.setlive-key; unset KEY

Then restart the server (separate command):

pm2 restart my2d-server

Check the log shows `SetLive enabled (key configured)` (separate
command):

pm2 logs my2d-server --lines 10

With NO key file the server runs exactly like v1.1 (tick-only) and
logs `SetLive disabled (no key ...)`. A wrong key logs `SetLive
disabled: HTTP 401 ...` once and stops polling until restart.

## Deploy order (do these in order)

1. DNS (step 1) — so the name exists by the time we test it
2. Server files + pm2 start (steps 2–3)
3. Tunnel rule (step 4) — so the name reaches the server
4. Verify (step 5) — then install app v1.4.7

## Step 1 — Cloudflare DNS (on the Cloudflare website, 23ledger.com zone)

Add one record, exactly like the existing `api.23ledger.com` one:

- Type: `CNAME`
- Name: `2dapi`
- Target: `46caaaab-11df-4b49-843e-6b048d6ed96f.cfargotunnel.com`
- Proxy status: `Proxied` (orange cloud ON)
- Save

## Step 2 — Upload + unzip (Termius, host Outline-1)

SFTP-upload `my2d-server-v1.3.5.zip` into `/tmp`
(Termius may rename it to a UUID name — that is fine).
**If the file lands in /root instead of /tmp** (the SFTP file browser
sometimes defaults there), unzip from `/root/my2d-server-v1.3.5.zip`
instead — see the note below.

Then in the terminal, one command at a time:

Check which zip file arrived newest:

ls -t /tmp/*.zip | head -1

Unzip it into place:

unzip -o $(ls -t /tmp/*.zip | head -1) -d /root/my2d-server/

**Upgrade (v1.1 already running):** the same unzip overwrites the
files in place. No DNS or tunnel changes are needed — only restart:

pm2 restart my2d-server

Then check the version (separate command):

curl -s http://127.0.0.1:8091/api/health

Expected: `{"ok": true, "version": "1.3.5", "time": "..."}`. If it
still says `1.3.4`, the OLD zip was unzipped (check where the new zip
actually landed with `ls -l /root/*.zip /tmp/*.zip` and unzip the
`my2d-server-v1.3.5.zip` file directly).

## Step 3 — Start it with pm2 (Termius, host Outline-1)

Start the server (one line):

pm2 start /root/my2d-server/server.py --name my2d-server --interpreter python3 -- --port 8091 --state /root/my2d-server/state.json

Save the pm2 list so it restarts after a reboot:

pm2 save

Check it answers (separate command):

curl -s http://127.0.0.1:8091/api/health

Expected: `{"ok": true, "version": "1.3.5", "time": "..."}`

Check the live data too (separate command):

curl -s http://127.0.0.1:8091/api/live

Expected: `{"set": ..., "value": ..., "updatedAt": "...", "date": "..."}`
(If `set` is `null`, the first fetch is still running — wait a minute and
try again. If it stays `null`, check the logs — see "Logs" below.)

## Step 4 — Tunnel rule (Termius, host Outline-1)

Add `2dapi.23ledger.com → localhost:8091` to the tunnel config.
Paste this whole block, then press Enter once (the heredoc needs it):

python3 - <<'EOF'
p = '/root/.cloudflared/config.yml'
s = open(p).read()
if '2dapi.23ledger.com' not in s:
    new = s.replace('  - service: http_status:404', '  - hostname: 2dapi.23ledger.com\n    service: http://localhost:8091\n  - service: http_status:404')
    if new != s:
        open(p, 'w').write(new)
        print('added 2dapi rule')
    else:
        print('catch-all line not found - check config format')
else:
    print('rule already present')
EOF

It must print `added 2dapi rule` (or `rule already present`).
If it prints `catch-all line not found`, STOP and tell Muse — do not
edit the config by hand.

Check the rule is there:

grep -A1 2dapi /root/.cloudflared/config.yml

Expected:

  - hostname: 2dapi.23ledger.com
    service: http://localhost:8091

Restart the tunnel (separate command):

systemctl restart cf-tunnel-named

Check it is running (separate command):

systemctl is-active cf-tunnel-named

Expected: `active`

## Step 5 — Verify from the public internet (Termius, host Outline-1)

Wait a few minutes after step 1 (DNS), then run (separate command):

curl -s https://2dapi.23ledger.com/api/live

Expected: the same live JSON as step 3. If it fails, wait a few more
minutes (DNS) and try again. If it still fails after 10 minutes, tell
Muse what the command printed.

## Logs / restart / stop

See the last 30 log lines:

pm2 logs my2d-server --lines 30

Restart after any file change:

pm2 restart my2d-server

Stop (only if you ever want the server off):

pm2 stop my2d-server

## Notes

- Slot captures start from the NEXT slot after the server starts. Slots
  earlier today stay empty until tomorrow — that is normal (the server
  cannot reconstruct a past 2D slot; the live pages only show the present).
  From tomorrow, the full day is captured even if the phone is off.
- 3D history backfills immediately (past draws come from the GLO API),
  so the 3D tab should show ~6 entries within a minute of starting.
- The server polls the Thai sources every 30 seconds. That is far gentler
  than the phone app's old 2-second loop.
- No new server spending: this runs on the existing Outline-1 box, on
  the existing 23ledger.com domain.
