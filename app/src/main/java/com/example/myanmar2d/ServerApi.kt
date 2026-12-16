package com.example.myanmar2d

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/**
 * v1.4.4: reads live numbers, slot captures and 3D history from Po's own
 * server (2dapi.23ledger.com) instead of scraping the Thai sites from the
 * phone. The server fetches + stores on schedule; the app only reads when
 * it is open — so nothing is missed and no background service or
 * notification is needed any more.
 *
 * Every call returns null on ANY failure (server down, DNS missing, bad
 * HTTP code, unparseable body, null set/value) — callers always fall back
 * to the local fetch paths (SettradeRepository / GloRepository).
 * Timeouts are connect 15 s / read 30 s (v1.4.8, was 4 s / 6 s): long
 * enough for a TLS fetch on a 1-6 KB/s connection to usually succeed,
 * so the live loop's 5 s cadence actually advances the Live time
 * instead of timing out most tries; a dead server still falls back,
 * just after a longer wait.
 *
 * Contract (fixed):
 *   GET /api/live  -> {"set": 1467.12, "value": 54916.64,
 *                      "updatedAt": "2026-11-30 14:19:30", "date": "2026-11-30"}
 *                      set/value may be null until the server's first fetch.
 *   GET /api/slots?date=YYYY-MM-DD -> {"date": ..., "slots": {
 *                      "0930": {"set":..,"value":..,"2d":"26","capturedAt":"09:30:41"} | null,
 *                      "1201": ... | null, "1400": ... | null, "1630": ... | null}}
 *                      v1.4.5: opening slots (0930/1400) may also carry
 *                      "setlive_2d" (Internet), "modern_2d" (Modern),
 *                      "tick_2d" and "source" ("setlive" once the SetLive
 *                      override landed, absent while tick-only). The app
 *                      shows Modern + Internet kalock-style for those two
 *                      slots; closing slots never carry these fields.
 *                      v1.4.7: set/value may be null ONLY for a
 *                      history-backfilled opening slot (server v1.3.1,
 *                      source "setlive-history"): it carries the SetLive
 *                      numbers but no tick. Such a slot must still be
 *                      included when it has modern_2d or setlive_2d;
 *                      anything else without set/value is skipped. The
 *                      displayed Internet number is setlive_2d when
 *                      source is "setlive" or "setlive-history"; before
 *                      the override lands it shows "--" (v1.4.9 — the
 *                      tick is never shown as Internet, Po Dec 2).
 *   GET /api/3d    -> {"history": [{"date": "2026-11-16",
 *                      "firstPrize": "645654", "last3": "654"}],
 *                      "liveBarThai": "645654"} (newest first)
 *                      v1.4.6: "liveBarThai" is the first prize the Live
 *                      bar may show right now — null on a draw day
 *                      (1st/16th) until today's result is actually
 *                      stored, so the bar never shows the previous
 *                      draw's number on a draw-day morning (Po, Dec 1).
 *   GET /api/prices -> {"date": "2026-12-01",
 *                      "gold": {"grade": "16peye",
 *                               "kyattha_mmk_buy": 7650000,
 *                               "kyattha_mmk_sell": 7700000},
 *                      "usd_mmk": 5420,
 *                      "updatedAt": "2026-12-01 12:00:41"}
 *                      v1.4.6: gold is MMK per kyattha (16 Pe Ye
 *                      preferred); values are null until the server's
 *                      first successful fetch. No Lucky Number here —
 *                      its API needs the Plus plan (Po: later).
 *   GET /api/health -> {"ok": true}
 * No API key.
 */
object ServerApi {

    private const val BASE_URL = "https://2dapi.23ledger.com"
    // v1.4.8: connect 15 s / read 30 s (was 4 s / 6 s). On a 1-6 KB/s
    // connection a TLS fetch through Cloudflare routinely exceeds 4+6 s,
    // so most live-loop tries timed out and the Live time only jumped
    // every 5-10 min (Po, Dec 1). Longer timeouts let slow fetches
    // succeed; a truly dead server still falls back, just after a
    // longer wait — the fallback is the point, not the speed.
    private const val CONNECT_TIMEOUT_MS = 15_000
    private const val READ_TIMEOUT_MS = 30_000

    data class ServerLive(
        val set: Double, val value: Double, val date: String, val time: String,
        // v1.4.12: server v1.3.6 says today is a closed day (weekend /
        // SET holiday) — no live number exists; set/value are 0.
        val closed: Boolean = false
    )

    data class ServerSlot(
        val set: Double?,
        val value: Double?,
        val twoD: String?,
        val capturedAt: String,
        // v1.4.5: SetLive opening-slot numbers (server v1.2 records them on
        // the slot when its poll confirms internet_*): modern2d is Modern,
        // setlive2d is Internet, source is "setlive" once overridden and
        // absent while tick-only. Null on closing slots and before any
        // SetLive poll. No TW — TW is the Taiwan SET number from a
        // different site; SetLive has no TW field (Po, Dec 1 13:27).
        // v1.4.7: set/value are nullable — a history-backfilled slot
        // (server v1.3.1, source "setlive-history") has no tick.
        val modern2d: String? = null,
        val setlive2d: String? = null,
        val source: String? = null
    )

    /** GET /api/live — null when the server has no numbers yet or any step fails. */
    suspend fun fetchLive(): ServerLive? = withContext(Dispatchers.IO) {
        try {
            val root = getJson("/api/live") ?: return@withContext null
            if (root.optBoolean("closed", false)) {
                val date = root.optString("date").takeIf { it.isNotBlank() }
                    ?: return@withContext null
                MarketSchedule.serverClosedDate = date
                return@withContext ServerLive(0.0, 0.0, date, "", closed = true)
            }
            if (root.isNull("set") || root.isNull("value")) return@withContext null
            val set = root.optDouble("set", Double.NaN)
            val value = root.optDouble("value", Double.NaN)
            if (set.isNaN() || value.isNaN()) return@withContext null
            // "yyyy-MM-dd HH:mm:ss" -> date + time (server clock, Myanmar time).
            val updatedAt = root.optString("updatedAt").takeIf { it.isNotBlank() }
                ?: return@withContext null
            val parts = updatedAt.split(" ")
            if (parts.size != 2) return@withContext null
            ServerLive(set, value, parts[0], parts[1])
        } catch (e: Exception) {
            null
        }
    }

    /** GET /api/slots?date=YYYY-MM-DD — only the non-null slots, keyed 0930/1201/1400/1630. */
    suspend fun fetchSlots(date: String): Map<String, ServerSlot>? = withContext(Dispatchers.IO) {
        try {
            val root = getJson("/api/slots?date=$date") ?: return@withContext null
            // v1.4.14: closed day — remember it and return empty so the
            // caller clears/purges any poisoned local slots for today.
            if (root.optBoolean("closed", false)) {
                MarketSchedule.serverClosedDate = date
                return@withContext emptyMap()
            }
            val slotsObj = root.optJSONObject("slots") ?: return@withContext null
            val out = mutableMapOf<String, ServerSlot>()
            for (key in listOf("0930", "1201", "1400", "1630")) {
                val o = slotsObj.optJSONObject(key) ?: continue
                val set = if (o.isNull("set")) null
                    else o.optDouble("set", Double.NaN).takeIf { !it.isNaN() }
                val value = if (o.isNull("value")) null
                    else o.optDouble("value", Double.NaN).takeIf { !it.isNaN() }
                val modern2d = o.optString("modern_2d").takeIf { it.isNotBlank() }
                val setlive2d = o.optString("setlive_2d").takeIf { it.isNotBlank() }
                // v1.4.7: a history-backfilled opening slot (server
                // v1.3.1) has no tick (set/value null) but carries the
                // SetLive numbers — include it; otherwise a tickless
                // slot is skipped as before.
                if ((set == null || value == null) && setlive2d == null && modern2d == null) continue
                out[key] = ServerSlot(
                    set = set,
                    value = value,
                    twoD = o.optString("2d").takeIf { it.isNotBlank() },
                    capturedAt = o.optString("capturedAt"),
                    modern2d = modern2d,
                    setlive2d = setlive2d,
                    source = o.optString("source").takeIf { it.isNotBlank() }
                )
            }
            out
        } catch (e: Exception) {
            null
        }
    }

    /** GET /api/3d — newest first; null on any failure. */
    suspend fun fetch3DHistory(): List<GloRepository.HistoryEntry>? =
        fetch3D()?.history

    /**
     * GET /api/3d with the Live-bar Thai value (v1.4.6): [Server3D.history]
     * is the draw history (newest first); [Server3D.liveBarThai] is the
     * first prize the Live bar may show right now, or null when it must
     * stay blank (draw-day morning, before today's result is stored).
     * Null when the whole call fails — callers fall back to the local
     * GloRepository cache + its own draw-day rule.
     */
    data class Server3D(
        val history: List<GloRepository.HistoryEntry>,
        val liveBarThai: String?
    )

    suspend fun fetch3D(): Server3D? = withContext(Dispatchers.IO) {
        try {
            val root = getJson("/api/3d") ?: return@withContext null
            val arr = root.optJSONArray("history") ?: return@withContext null
            val history = (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val date = o.optString("date").takeIf { it.isNotBlank() } ?: return@mapNotNull null
                val first = o.optString("firstPrize").takeIf { it.isNotBlank() } ?: return@mapNotNull null
                GloRepository.HistoryEntry(date, first)
            }
            Server3D(
                history = history,
                liveBarThai = root.optString("liveBarThai").takeIf { it.isNotBlank() }
            )
        } catch (e: Exception) {
            null
        }
    }

    /**
     * v1.4.6: gold + dollar prices for the Live bar (server v1.3,
     * GET /api/prices). [ServerPrices.goldSell] is the headline Myanmar
     * gold price in MMK per kyattha (16 Pe Ye preferred); [usdMmk] the
     * USD/MMK rate. Any field may be null until the server's first
     * successful fetch — callers show "--". Null when the whole call fails.
     */
    data class ServerPrices(
        val goldGrade: String?,
        val goldBuy: Double?,
        val goldSell: Double?,
        val usdMmk: Double?,
        val updatedAt: String?
    )

    /** GET /api/prices — null on any failure. */
    suspend fun fetchPrices(): ServerPrices? = withContext(Dispatchers.IO) {
        try {
            val root = getJson("/api/prices") ?: return@withContext null
            val goldObj = root.optJSONObject("gold")
            val buy = goldObj?.let { if (it.isNull("kyattha_mmk_buy")) null else it.optDouble("kyattha_mmk_buy", Double.NaN).takeIf { v -> !v.isNaN() } }
            val sell = goldObj?.let { if (it.isNull("kyattha_mmk_sell")) null else it.optDouble("kyattha_mmk_sell", Double.NaN).takeIf { v -> !v.isNaN() } }
            val usd = if (root.isNull("usd_mmk")) null else root.optDouble("usd_mmk", Double.NaN).takeIf { !it.isNaN() }
            ServerPrices(
                goldGrade = goldObj?.optString("grade")?.takeIf { it.isNotBlank() },
                goldBuy = buy,
                goldSell = sell,
                usdMmk = usd,
                updatedAt = root.optString("updatedAt").takeIf { it.isNotBlank() }
            )
        } catch (e: Exception) {
            null
        }
    }

    /** One GET that returns the parsed JSON object, or null on non-200 / any failure. */
    private fun getJson(path: String): JSONObject? {
        val connection = URL("$BASE_URL$path").openConnection() as HttpURLConnection
        return try {
            connection.connectTimeout = CONNECT_TIMEOUT_MS
            connection.readTimeout = READ_TIMEOUT_MS
            connection.requestMethod = "GET"
            connection.instanceFollowRedirects = true
            connection.setRequestProperty("Accept", "application/json")
            connection.useCaches = false
            val code = connection.responseCode
            // Same as SettradeRepository.fetchHtml: sync the phone clock
            // from the server's Date header, never the phone clock.
            NetworkTime.updateFromHeader(connection.getHeaderField("Date"))
            if (code !in 200..299) return null
            val body = connection.inputStream.bufferedReader().use { it.readText() }
            if (body.isBlank()) null else JSONObject(body)
        } catch (e: Exception) {
            null
        } finally {
            connection.disconnect()
        }
    }
}
