# my2d-server v1.1.0 — Myanmar 2D server fetcher (for app v1.4.4+)

Server-side fetcher for the Myanmar 2D app. It runs on Outline-1 and does
the fetching the phone used to do, on a fixed schedule:

- Live SET index / trading Value, polled every 30 seconds
- The four daily 2D slot captures (09:30 / 12:01 / 14:00 / 16:30 Yangon)
- Thai GLO 3D history (1st/16th draws, backfilled to ~6 entries)

The app reads from it when opened — no background service, no
notification, nothing missed, and it opens on plain mobile data (no VPN).

Python standard library ONLY — no pip packages to install.

## Files

- `server.py` — the whole service (API + fetcher + scheduler)
- `ecosystem.config.js` — pm2 config (alternative start method, see step 3)
- `README.md` — this file

## API

- `GET /api/health` → `{"ok": true, "version": "1.1.0", "time": "..."}`
- `GET /api/live` → `{"set": 1467.12, "value": 54916.64, "updatedAt": "2026-11-30 14:19:30", "date": "2026-11-30"}`
- `GET /api/slots?date=YYYY-MM-DD` → `{"date": "...", "slots": {"0930": {...}|null, "1201": ..., "1400": ..., "1630": ...}}`
- `GET /api/3d` → `{"history": [{"date": "2026-11-16", "firstPrize": "645654", "last3": "654"}]}` (newest first)

State lives in `/root/my2d-server/state.json` (created on first run).
The server listens on `127.0.0.1:8091` only — it is reached from outside
through the Cloudflare tunnel as `https://2dapi.23ledger.com`.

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

SFTP-upload `my2d-server-v1.zip` into `/tmp`
(Termius may rename it to a UUID name — that is fine).

Then in the terminal, one command at a time:

Check which zip file arrived newest:

ls -t /tmp/*.zip | head -1

Unzip it into place:

unzip -o $(ls -t /tmp/*.zip | head -1) -d /root/my2d-server/

## Step 3 — Start it with pm2 (Termius, host Outline-1)

Start the server (one line):

pm2 start /root/my2d-server/server.py --name my2d-server --interpreter python3 -- --port 8091 --state /root/my2d-server/state.json

Save the pm2 list so it restarts after a reboot:

pm2 save

Check it answers (separate command):

curl -s http://127.0.0.1:8091/api/health

Expected: `{"ok": true, "version": "1.1.0", "time": "..."}`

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
