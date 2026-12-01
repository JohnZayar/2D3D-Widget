# my2d-server v1.3.0 — Myanmar 2D server fetcher (for app v1.4.6+)

Server-side fetcher for the Myanmar 2D app. It runs on Outline-1 and does
the fetching the phone used to do, on a fixed schedule:

- Live SET index / trading Value, polled every 30 seconds
- The four daily 2D slot captures (09:30 / 12:01 / 14:00 / 16:30 Yangon)
- Thai GLO 3D history (1st/16th draws, backfilled to ~6 entries)
- **v1.2:** the two opening slots' displayed 2D comes from the SetLive
  feed (the same number every Myanmar 2D app shows — see below)
- **v1.3:** 3D comes from SetLive (`/threed-result-latest`, official
  GLO-backed) on draw days, with the GLO scrape kept only as a
  16:00 fallback; gold + USD prices from SetLive (`/market-prices`,
  3x/day) for the app's Live bar

The app reads from it when opened — no background service, no
notification, nothing missed, and it opens on plain mobile data (no VPN).

Python standard library ONLY — no pip packages to install.

## Files

- `server.py` — the whole service (API + fetcher + scheduler)
- `ecosystem.config.js` — pm2 config (alternative start method, see step 3)
- `README.md` — this file

## API

- `GET /api/health` → `{"ok": true, "version": "1.3.0", "time": "..."}`
- `GET /api/live` → `{"set": 1467.12, "value": 54916.64, "updatedAt": "2026-11-30 14:19:30", "date": "2026-11-30"}`
- `GET /api/slots?date=YYYY-MM-DD` → `{"date": "...", "slots": {"0930": {...}|null, "1201": ..., "1400": ..., "1630": ...}}`
  An opening slot overridden by SetLive carries extra fields:
  `"tick_2d"` (what the SET ticks gave), `"setlive_2d"`,
  `"modern_2d"`, `"source": "setlive"`, `"setliveAt"`. The app reads
  `"2d"` as before; the extra fields are ignored by it.
- `GET /api/3d` → `{"history": [{"date": "2026-11-16", "firstPrize": "645654", "last3": "654"}], "liveBarThai": "645654"}` (newest first). `liveBarThai` is the first prize the Live bar may show right now — `null` on a draw day (1st/16th) until today's result is actually stored, so the bar never shows the previous draw's number on a draw-day morning (Po, Dec 1); on non-draw days it is the newest stored draw.
- `GET /api/prices` → `{"date": "2026-12-01", "gold": {"grade": "16peye", "kyattha_mmk_buy": 7650000, "kyattha_mmk_sell": 7700000}, "usd_mmk": 5420, "updatedAt": "2026-12-01 12:00:41"}` — gold is MMK per kyattha (16 Pe Ye preferred); values are `null` until the first successful fetch, and the last cached values are served when a fetch fails.

State lives in `/root/my2d-server/state.json` (created on first run).
The server listens on `127.0.0.1:8091` only — it is reached from outside
through the Cloudflare tunnel as `https://2dapi.23ledger.com`.

## 3D via SetLive (v1.3)

On draw days (1st/16th) the server polls `GET /threed-result-latest`
instead of scraping GLO: official GLO-backed data, with a `schedule`
object whose `phase` says `upcoming` / `drawing` / `delayed` / `done`.
Polling: nothing before 14:00, one phase check per hour 14:00–14:30,
every 5 minutes from 14:30 while the phase is `drawing`/`delayed` (or
unknown once past 15:00). A stored result for today ends polling for
the day. If SetLive still has nothing by 16:00, the old GLO scrape
runs as the fallback and the log says which source won. Non-draw days:
at most one check per day, only when the current period's result is
missing from history (a missed draw day). Backfill of older draws
still uses the GLO POST path. With no key, 3D runs exactly like v1.2
(GLO scrape only).

## Market prices (v1.3)

`GET /market-prices` is fetched 3x/day (08:00, 12:00, 16:00 Yangon —
prices move slowly), cached in `state.json`, and served from
`/api/prices`: the headline Myanmar gold grade (16 Pe Ye preferred,
buy/sell in MMK per kyattha) and the USD/MMK rate. A failed fetch
keeps serving the last cached values with their `updatedAt`; a failed
slot retries at most once an hour. Lucky Number is NOT fetched — its
API (`/number-insights/2d/lucky`) needs the Plus plan ($15/month),
which Po has not approved (Dec 1: gold + dollar first, Lucky later).

Credit budget (Free plan: 500 credits/month, 3 req/min): 2D polls
~200–260/mo + 3D drawing polls ~48/mo worst + prices ~90/mo =
~350–400/mo. One shared monthly counter (all SetLive calls) with a
warning logged at 400. The server never uses the SSE live stream.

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
[slot, slot+12min] and lets the SetLive **internet** value override the
slot's displayed `2d` (the app shows the Internet variant, per the
Nov 30 decision; the Modern value is stored as `modern_2d`). The
tick-captured set/value stay in the record. A value is accepted when it
is present and (when the answer carries a round_status for the slot)
that status is `confirmed` or `corrected`. If SetLive yields nothing by
slot+12min, the tick capture stands. Closing slots (12:01 / 16:30) are
tick based; 3D is SetLive based (see above).

OPEN RISK — Free plan "Live 2D 15 minutes delayed": it is not known
whether the delay also applies to the STORED modern/internet slot
results. If it does, a 14:00 number may appear ~15 min after the slot
(later than kalock's ~6 min) but still matching — and the 12-minute
poll cap would miss it entirely. If the 14:00 test shows the value
arriving late, raise `SETLIVE_POLL_CAP_MINUTES` in server.py (and
consider Starter, $5/month, realtime, 10,000 credits).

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
4. Verify (step 5) — then install app v1.4.4

## Step 1 — Cloudflare DNS (on the Cloudflare website, 23ledger.com zone)

Add one record, exactly like the existing `api.23ledger.com` one:

- Type: `CNAME`
- Name: `2dapi`
- Target: `46caaaab-11df-4b49-843e-6b048d6ed96f.cfargotunnel.com`
- Proxy status: `Proxied` (orange cloud ON)
- Save

## Step 2 — Upload + unzip (Termius, host Outline-1)

SFTP-upload `my2d-server-v1.3.zip` into `/tmp`
(Termius may rename it to a UUID name — that is fine).
**If the file lands in /root instead of /tmp** (the SFTP file browser
sometimes defaults there), unzip from `/root/my2d-server-v1.3.zip`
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

Expected: `{"ok": true, "version": "1.3.0", "time": "..."}`. If it
still says `1.1.0`, the OLD zip was unzipped (check where the new zip
actually landed with `ls -l /root/*.zip /tmp/*.zip` and unzip the
`my2d-server-v1.3.zip` file directly).

## Step 3 — Start it with pm2 (Termius, host Outline-1)

Start the server (one line):

pm2 start /root/my2d-server/server.py --name my2d-server --interpreter python3 -- --port 8091 --state /root/my2d-server/state.json

Save the pm2 list so it restarts after a reboot:

pm2 save

Check it answers (separate command):

curl -s http://127.0.0.1:8091/api/health

Expected: `{"ok": true, "version": "1.3.0", "time": "..."}`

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
