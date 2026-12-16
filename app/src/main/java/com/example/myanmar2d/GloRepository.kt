package com.example.myanmar2d

import android.content.Context
import android.util.Log
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

/**
 * Fetches the Thai Government Lottery (GLO) result and freezes it locally until the
 * next draw (GLO draws on the 1st and 16th of every month). Uses the phone's own
 * local clock for period calculation - no timezone conversion.
 *
 * Source order (v1.3.7 - Po's "fast link" fix, 2026-10-22; v1.3.9 - Thairath
 * added and all three raced in parallel, 2026-11-01): the official GLO
 * checking API only publishes the first prize up to ~2 HOURS after the live
 * broadcast ends, which is why the 3D number used to appear so late. The fast
 * Thai news portals post it within minutes, so fetchAndFreeze now tries:
 *   1. Sanook  GET https://news.sanook.com/lotto/check/DDMMYYYY/ (Buddhist year)
 *   2. Kapook  GET https://lottery.kapook.com/check (latest draw; date-validated)
 *   3. Thairath GET https://www.thairath.co.th/lottery (latest draw; date-validated;
 *      first prize renders as "4, 2, 3, 2, 2, 4" after the 6,000,000 label)
 *   v1.3.9: the three race in parallel, first valid result wins.
 *   4. GLO     POST https://www.glo.or.th/api/checking/getLotteryResult
 *              Body: {"date":"DD","month":"MM","year":"YYYY"}
 * GLO stays as the official confirmation: when a fast-sourced result is cached
 * without a last-2 yet, a later call retries GLO once to complete the record.
 * Fast sources supply the FIRST PRIZE only (the 3D headline) - verified live
 * against the 2026-10-16 draw (first prize 011781 on both portals).
 *
 * The raw GLO response is logged (Log.d, tag "GloRepository") on every fetch
 * attempt so the exact JSON shape can be inspected in Logcat.
 */
object GloRepository {

    private const val TAG = "GloRepository"
    private const val PREFS_NAME = "glo_cache"
    private const val KEY_DATE = "cached_draw_date"          // "yyyy-MM-dd" of the draw this result belongs to
    private const val KEY_FIRST = "cached_first_prize"
    private const val KEY_LAST2 = "cached_last2"
    private const val KEY_DISPLAY_DATE = "cached_display_date"
    private const val KEY_HISTORY = "history_json"            // JSON array of every confirmed draw (1st/16th only)

    private const val ENDPOINT = "https://www.glo.or.th/api/checking/getLotteryResult"
    private val keyFmt = SimpleDateFormat("yyyy-MM-dd", Locale.US)

    // v1.4.13: holiday-shifted draws (mirror of server v1.3.7 DRAW_SHIFTS).
    // Nominal 1st/16th period -> actual draw date. The Dec 16 2026 draw
    // moved to Dec 17 (special holiday; SET closed Dec 16) and Jan 1 2027
    // to Jan 2. Results are stored under the ACTUAL date, matching the
    // server/SetLive draw_date. Without this the app waits on Dec 16 for
    // a draw that never happens and shows no live card on Dec 17.
    private val DRAW_SHIFTS = mapOf(
        "2026-12-16" to "2026-12-17",
        "2027-01-01" to "2027-01-02"
    )

    /** Actual draw date ("yyyy-MM-dd") for a nominal 1st/16th period key. */
    fun actualDrawKey(nominalKey: String): String = DRAW_SHIFTS[nominalKey] ?: nominalKey

    /** True on the ACTUAL draw date: a shifted-to date counts, the
     *  nominal date a draw moved away from does not. */
    fun isDrawDayKey(todayKey: String): Boolean {
        if (todayKey in DRAW_SHIFTS.values) return true
        val day = todayKey.substring(8, 10).toIntOrNull() ?: return false
        return (day == 1 || day == 16) && todayKey !in DRAW_SHIFTS
    }

    // v1.4.2 backfill: a fresh install's history holds at most one entry
    // (the current period). Fill up to this many entries by fetching past
    // draw periods from the GLO endpoint.
    private const val BACKFILL_TARGET_ENTRIES = 6
    private const val BACKFILL_PREVIOUS_PERIODS = 5

    sealed class FetchResult {
        data class Success(val data: GloDrawResult, val debugRaw: String? = null) : FetchResult()
        data class Failure(val reason: String, val debugRaw: String? = null) : FetchResult()
    }

    data class GloDrawResult(
        val drawDateKey: String,   // "yyyy-MM-dd" - which draw (1st/16th) this result belongs to
        val displayDate: String,
        val firstPrize: String,    // full 6-digit first-prize number
        val last3: String,         // last 3 digits of the first prize
        val last2: String?
    )

    /** The most recent draw date (1st or 16th) on/before today, per the phone's own clock. */
    private fun currentPeriodCalendar(): Calendar {
        val cal = Calendar.getInstance()
        val day = cal.get(Calendar.DAY_OF_MONTH)
        cal.set(Calendar.DAY_OF_MONTH, if (day < 16) 1 else 16)
        cal.set(Calendar.HOUR_OF_DAY, 0)
        cal.set(Calendar.MINUTE, 0)
        cal.set(Calendar.SECOND, 0)
        cal.set(Calendar.MILLISECOND, 0)
        return cal
    }

    /** Whatever result is currently saved on-device (could be this period's, or an older one). */
    fun readCached(context: Context): GloDrawResult? {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val date = prefs.getString(KEY_DATE, null) ?: return null
        val first = prefs.getString(KEY_FIRST, null) ?: return null
        return GloDrawResult(
            drawDateKey = date,
            displayDate = prefs.getString(KEY_DISPLAY_DATE, date) ?: date,
            firstPrize = first,
            last3 = first.takeLast(3),
            last2 = prefs.getString(KEY_LAST2, null)
        )
    }

    /** "yyyy-MM-dd" key of the draw period currently in effect, as the
     *  ACTUAL draw date. Before a shifted draw happens (e.g. Dec 16 for
     *  the Dec 17 draw) the period in effect is still the previous draw. */
    fun currentPeriodKey(): String {
        val todayKey = keyFmt.format(Calendar.getInstance().time)
        val nominal = currentPeriodCalendar()
        val actual = actualDrawKey(keyFmt.format(nominal.time))
        if (actual <= todayKey) return actual
        return actualDrawKey(keyFmt.format(previousPeriodCalendar(nominal).time))
    }

    /**
     * Draw-day rule for the Live bar (Po, Dec 1): on the 1st/16th the bar
     * must NOT show the previous draw's first prize — it stays blank
     * until TODAY's result is actually stored. [cached] is the frozen
     * result (or null); [todayKey] is "yyyy-MM-dd" from network time
     * (never the phone clock). Returns "" when blank, the first prize
     * otherwise ("------" when nothing is cached yet). Callers omit the
     * whole "Thai ..." segment when this returns "".
     */
    fun liveBarThai(cached: GloDrawResult?, todayKey: String): String {
        if (cached == null) return "------"
        if (isDrawDayKey(todayKey) && cached.drawDateKey != todayKey) return ""
        return cached.firstPrize
    }

    /** True once this period's result has been fetched and frozen locally. */
    fun hasCurrentPeriodResult(context: Context): Boolean =
        readCached(context)?.drawDateKey == currentPeriodKey()

    /**
     * True during the window when a draw's result is about to be published:
     * a draw day (1st/16th) from 14:30 local time onwards. The first prize
     * is announced near the end of the afternoon live draw (~15:17 Myanmar
     * time), but the portals publish at slightly different moments - so during
     * this window callers should poll [fetchAndFreeze] about every 30 seconds
     * (v1.3.9; was once a minute) instead of every 15 minutes, and stop as soon as
     * [hasCurrentPeriodResult] turns true.
     */
    fun isDrawPending(now: Calendar = Calendar.getInstance()): Boolean {
        if (!isDrawDayKey(keyFmt.format(now.time))) return false
        val minutes = now.get(Calendar.HOUR_OF_DAY) * 60 + now.get(Calendar.MINUTE)
        return minutes >= 14 * 60 + 30
    }

    data class HistoryEntry(val drawDateKey: String, val firstPrize: String) {
        val last3: String get() = firstPrize.takeLast(3)
    }

    /** Every draw (1st/16th) result captured so far, most recent first. */
    fun getHistory(context: Context): List<HistoryEntry> {
        val raw = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_HISTORY, null) ?: return emptyList()
        return try {
            val arr = JSONArray(raw)
            (0 until arr.length()).mapNotNull { i ->
                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                val date = o.optString("date").takeIf { it.isNotBlank() } ?: return@mapNotNull null
                val first = o.optString("firstPrize").takeIf { it.isNotBlank() } ?: return@mapNotNull null
                HistoryEntry(date, first)
            }.sortedByDescending { it.drawDateKey }
        } catch (e: Exception) {
            emptyList()
        }
    }

    private fun appendToHistory(context: Context, data: GloDrawResult) {        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val existing = try {
            JSONArray(prefs.getString(KEY_HISTORY, null) ?: "[]")
        } catch (e: Exception) {
            JSONArray()
        }

        val kept = (0 until existing.length())
            .mapNotNull { existing.optJSONObject(it) }
            .filter { it.optString("date") != data.drawDateKey } // drop any old entry for this same date
            .toMutableList()

        kept.add(JSONObject().apply {
            put("date", data.drawDateKey)
            put("firstPrize", data.firstPrize)
        })

        val capped = kept
            .sortedByDescending { it.optString("date") }
            .take(60) // twice a month -> ~2.5 years of history, plenty

        val out = JSONArray()
        capped.forEach { out.put(it) }
        prefs.edit().putString(KEY_HISTORY, out.toString()).apply()
    }

    /**
     * v1.4.4: merge a server-side 3D history (newest first) into the local
     * history_json — same JSONArray pattern as [appendToHistory], server
     * wins on same-date duplicates, newest-first, capped at 60.
     *
     * The cached current-period keys are NOT touched, with ONE exception:
     * the draw-day "Confirmed" banner reads [readCached], not the history
     * — so when the server's newest entry IS today's draw, freeze it as
     * the cached result too (keeping any last-2 already cached for that
     * same date), otherwise the banner keeps spinning while the history
     * already shows the result.
     */
    fun syncHistoryFromServer(context: Context, entries: List<HistoryEntry>) {
        if (entries.isEmpty()) return
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val existing = try {
            JSONArray(prefs.getString(KEY_HISTORY, null) ?: "[]")
        } catch (e: Exception) {
            JSONArray()
        }

        val byDate = LinkedHashMap<String, JSONObject>()
        for (i in 0 until existing.length()) {
            val o = existing.optJSONObject(i) ?: continue
            val d = o.optString("date")
            if (d.isNotBlank()) byDate[d] = o
        }
        for (entry in entries) {
            byDate[entry.drawDateKey] = JSONObject().apply {
                put("date", entry.drawDateKey)
                put("firstPrize", entry.firstPrize)
            }
        }

        val capped = byDate.values
            .sortedByDescending { it.optString("date") }
            .take(60)

        val out = JSONArray()
        capped.forEach { out.put(it) }

        val edit = prefs.edit().putString(KEY_HISTORY, out.toString())

        val todayKey = keyFmt.format(Calendar.getInstance().time)
        val newest = entries.maxByOrNull { it.drawDateKey }
        if (newest != null && newest.drawDateKey == todayKey) {
            val prevLast2 = prefs.getString(KEY_LAST2, null)
                ?.takeIf { prefs.getString(KEY_DATE, null) == todayKey }
            edit.putString(KEY_DATE, newest.drawDateKey)
                .putString(KEY_FIRST, newest.firstPrize)
                .putString(KEY_LAST2, prevLast2)
                .putString(KEY_DISPLAY_DATE, newest.drawDateKey)
        }
        edit.apply()
    }

    private fun saveCache(context: Context, data: GloDrawResult) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
            .putString(KEY_DATE, data.drawDateKey)
            .putString(KEY_FIRST, data.firstPrize)
            .putString(KEY_LAST2, data.last2)
            .putString(KEY_DISPLAY_DATE, data.displayDate)
            .apply()
        appendToHistory(context, data)
    }

    /**
     * Returns the number that should be shown right now:
     *  - if this period's (current 1st/16th) result is already cached, returns it with no
     *    network call
     *  - otherwise tries to fetch it; on success, freezes (caches) it as the new result
     *  - on failure (draw not announced yet, or network issue), keeps returning the last
     *    cached (older) result so the screen never goes blank - just keep calling this
     *    periodically and it will pick up the new result automatically once available
     */
    suspend fun fetchAndFreeze(context: Context): FetchResult = withContext(Dispatchers.IO) {
        // v1.4.13: actual draw date (holiday shifts) — on Dec 16 this is
        // still the Dec 1 period, on Dec 17 it is the Dec 17 draw.
        val periodKey = currentPeriodKey()

        val cached = readCached(context)
        if (cached != null && cached.drawDateKey == periodKey && cached.last2 != null) {
            // Current period already frozen — still fill the history behind it.
            backfillHistoryIfNeeded(context)
            return@withContext FetchResult.Success(cached)
        }

        val day = periodKey.substring(8, 10)
        val month = periodKey.substring(5, 7)
        val year = periodKey.substring(0, 4)

        // Fast sources (Sanook, Kapook, Thairath - raced in parallel, v1.3.9):
        // they publish the first prize within minutes of the broadcast, while
        // the official GLO API below can lag ~2 hours. Skipped when this
        // period is already cached (that path falls through to GLO to fill
        // in the missing last-2).
        if (cached?.drawDateKey != periodKey) {
            val fast = fetchFastFirstPrize(day, month, year)
            if (fast != null) {
                val fresh = GloDrawResult(
                    drawDateKey = periodKey,
                    displayDate = "$day/$month/$year",
                    firstPrize = fast,
                    last3 = fast.takeLast(3),
                    last2 = null
                )
                saveCache(context, fresh)
                backfillHistoryIfNeeded(context)
                return@withContext FetchResult.Success(fresh)
            }
        }

        when (val glo = fetchGloPostForPeriod(day, month, year, periodKey)) {
            is FetchResult.Success -> {
                saveCache(context, glo.data)
                backfillHistoryIfNeeded(context)
                FetchResult.Success(glo.data, debugRaw = glo.debugRaw)
            }
            is FetchResult.Failure -> {
                cached?.let { FetchResult.Success(it, debugRaw = glo.debugRaw) } ?: glo
            }
        }
    }

    /**
     * One GLO POST for one explicit draw period (day/month/year, CE year).
     * Used by fetchAndFreeze for the current period and by the v1.4.2
     * history backfill for past periods — the GLO endpoint accepts any
     * past date, while the fast portals only ever show the latest draw.
     * Returns Success with the parsed result, or Failure (with the raw
     * response for Logcat) when the endpoint has no result for that period
     * yet or the call fails. Never touches the cache — the caller decides
     * whether to saveCache / appendToHistory.
     */
    private fun fetchGloPostForPeriod(day: String, month: String, year: String, periodKey: String): FetchResult {
        try {
            val conn = (URL(ENDPOINT).openConnection() as HttpURLConnection).apply {
                requestMethod = "POST"
                doOutput = true
                setRequestProperty("Content-Type", "application/json")
                connectTimeout = 10_000
                readTimeout = 10_000
            }
            val body = JSONObject().apply {
                put("date", day); put("month", month); put("year", year)
            }.toString()
            conn.outputStream.use { it.write(body.toByteArray(Charsets.UTF_8)) }

            val code = conn.responseCode
            val stream = if (code in 200..299) conn.inputStream else conn.errorStream
            val raw = stream?.bufferedReader()?.use { it.readText() }.orEmpty()

            Log.d(TAG, "period=$periodKey httpCode=$code rawResponse=$raw")

            if (code !in 200..299) {
                return FetchResult.Failure("HTTP $code", debugRaw = raw)
            }

            val root = JSONObject(raw)
            val first = extractPrizeNumber(root, "first")
            if (first == null) {
                Log.d(TAG, "Could not find 'first' field - draw for $periodKey may not be announced yet, or the field name differs from what's expected. Check the rawResponse line above.")
                return FetchResult.Failure("First-prize field not found", debugRaw = raw)
            }

            val last2 = extractPrizeNumber(root, "last2")
            val displayDate =
                root.optJSONObject("response")?.optJSONObject("result")?.optString("date")
                    ?.takeIf { it.isNotBlank() }
                    ?: root.optJSONObject("response")?.optString("date")?.takeIf { it.isNotBlank() }
                    ?: root.optString("date").takeIf { it.isNotBlank() }
                    ?: "$day/$month/$year"

            return FetchResult.Success(
                GloDrawResult(
                    drawDateKey = periodKey,
                    displayDate = displayDate,
                    firstPrize = first,
                    last3 = first.takeLast(3),
                    last2 = last2
                ),
                debugRaw = raw
            )
        } catch (e: Exception) {
            Log.d(TAG, "Exception fetching GLO result: ${e.message}")
            return FetchResult.Failure(e.message ?: "Unknown error")
        }
    }

    /** One draw period back from [cal] (1st/16th): 16th -> 1st same month, 1st -> 16th previous month. */
    private fun previousPeriodCalendar(cal: Calendar): Calendar {
        val prev = cal.clone() as Calendar
        if (prev.get(Calendar.DAY_OF_MONTH) == 16) {
            prev.set(Calendar.DAY_OF_MONTH, 1)
        } else {
            prev.add(Calendar.MONTH, -1)
            prev.set(Calendar.DAY_OF_MONTH, 16)
        }
        prev.set(Calendar.HOUR_OF_DAY, 0)
        prev.set(Calendar.MINUTE, 0)
        prev.set(Calendar.SECOND, 0)
        prev.set(Calendar.MILLISECOND, 0)
        return prev
    }

    /**
     * v1.4.2: backfill the 3D history after a fresh install.
     *
     * fetchAndFreeze only ever fetches the CURRENT period, so a fresh
     * install's history holds at most one entry (Nov 30: only 2026-11-16
     * 654, while kalock lists back to 2026-09-01). When the history holds
     * fewer than BACKFILL_TARGET_ENTRIES entries, walk the previous draw
     * periods and fetch each explicitly via the GLO POST endpoint (it
     * accepts any past date; the fast portals only show the latest draw).
     * Entries are appended only — appendToHistory already drops any
     * same-date duplicate, and the current-period cache keys are never
     * touched (no saveCache here). No-ops once the history is full, so
     * calling it on every fetchAndFreeze poll is safe.
     */
    private suspend fun backfillHistoryIfNeeded(context: Context) = withContext(Dispatchers.IO) {
        if (getHistory(context).size >= BACKFILL_TARGET_ENTRIES) return@withContext
        var cal = currentPeriodCalendar()
        repeat(BACKFILL_PREVIOUS_PERIODS) {
            cal = previousPeriodCalendar(cal)
            // v1.4.13: shifted draws live under their actual date.
            val periodKey = actualDrawKey(keyFmt.format(cal.time))
            if (getHistory(context).any { it.drawDateKey == periodKey }) return@repeat
            val day = periodKey.substring(8, 10)
            val month = periodKey.substring(5, 7)
            val year = periodKey.substring(0, 4)
            when (val r = fetchGloPostForPeriod(day, month, year, periodKey)) {
                is FetchResult.Success -> appendToHistory(context, r.data)
                is FetchResult.Failure -> { /* leave this period missing; next poll retries */ }
            }
            if (getHistory(context).size >= BACKFILL_TARGET_ENTRIES) return@withContext
        }
    }

    // ------------------------------------------------------------------
    // Fast sources (v1.3.7). Both verified live on 2026-10-22 against the
    // 2026-10-16 draw: first prize 011781 on Sanook and on Kapook.
    // ------------------------------------------------------------------

    private const val FAST_UA =
        "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"

    private val THAI_MONTHS = arrayOf(
        "มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน",
        "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม", "พฤศจิกายน", "ธันวาคม"
    )

    private fun httpGetText(url: String): String? = try {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            setRequestProperty("User-Agent", FAST_UA)
            connectTimeout = 10_000
            readTimeout = 10_000
        }
        if (conn.responseCode in 200..299) {
            conn.inputStream.bufferedReader().use { it.readText() }
        } else null
    } catch (e: Exception) {
        null
    }

    /** First prize (6 digits) from the fast portals, or null if none has it yet.
     *
     *  v1.3.9: all three portals are RACED in parallel (first valid result
     *  wins) instead of sequentially, so one slow or hanging portal can't
     *  eat the whole poll cycle - which matters on a slow mobile link where
     *  each fetch can burn its full 10 s timeouts. */
    private suspend fun fetchFastFirstPrize(day: String, month: String, yearCE: String): String? =
        coroutineScope {
            val jobs = listOf(
                async { fetchFromSanook(day, month, yearCE) },
                async { fetchFromKapook(day, month, yearCE) },
                async { fetchFromThairath(day, month, yearCE) }
            )
            try {
                val pending = jobs.toMutableList()
                while (pending.isNotEmpty()) {
                    val done = pending.filter { it.isCompleted }
                    if (done.isEmpty()) {
                        delay(200)
                        continue
                    }
                    for (d in done) {
                        pending.remove(d)
                        val v = try { d.await() } catch (e: Exception) { null }
                        if (v != null) {
                            pending.forEach { it.cancel() }
                            return@coroutineScope v
                        }
                    }
                }
                null
            } finally {
                jobs.forEach { it.cancel() }
            }
        }

    private fun fetchFromSanook(day: String, month: String, yearCE: String): String? {
        val beYear = (yearCE.toIntOrNull() ?: return null) + 543
        val html = httpGetText("https://news.sanook.com/lotto/check/$day$month$beYear/") ?: return null
        Regex("""lotto__number--first[^>]*>\s*(\d{6})""").find(html)?.let {
            return it.groupValues[1]
        }
        // Fallback: the JSON-LD articleBody carries the results as plain text
        // ("รางวัลที่ 1 ... <6 digits>") even when the styled markup differs.
        val labelIdx = html.indexOf("รางวัลที่ 1")
        if (labelIdx < 0) return null
        val slice = html.substring(labelIdx, minOf(html.length, labelIdx + 200))
        return Regex("""\d{6}""").find(slice)?.value
    }

    private fun fetchFromKapook(day: String, month: String, yearCE: String): String? {
        val beYear = (yearCE.toIntOrNull() ?: return null) + 543
        val monthIdx = (month.toIntOrNull() ?: return null) - 1
        if (monthIdx !in THAI_MONTHS.indices) return null
        val html = httpGetText("https://lottery.kapook.com/check") ?: return null
        // /check always shows the LATEST draw - trust it only when the page's
        // own printed draw date is THIS draw, else we'd freeze the old result.
        val expected = "วันที่ ${day.toInt()} ${THAI_MONTHS[monthIdx]} $beYear"
        if (!html.contains(expected)) return null
        return Regex("""<h4>รางวัลที่ 1</h4>\s*<strong>(\d{6})</strong>""")
            .find(html)?.groupValues?.get(1)
    }

    /**
     * Thairath (v1.3.9): https://www.thairath.co.th/lottery always shows the
     * LATEST draw, so it is date-validated like Kapook. The first prize
     * renders as comma-separated digits ("4, 2, 3, 2, 2, 4") right after the
     * "รางวัลละ 6,000,000 บาท" label, which is unique to the first prize
     * (neighbouring prizes are 100,000) - that anchors the parse so a
     * "รางวัลข้างเคียงรางวัลที่ 1" section can never be mistaken for it.
     * Verified live 2026-11-01 (first prize 423224).
     */
    private fun fetchFromThairath(day: String, month: String, yearCE: String): String? {
        val beYear = (yearCE.toIntOrNull() ?: return null) + 543
        val monthIdx = (month.toIntOrNull() ?: return null) - 1
        if (monthIdx !in THAI_MONTHS.indices) return null
        val html = httpGetText("https://www.thairath.co.th/lottery") ?: return null
        val expectedDate = "งวดประจำวันที่ ${day.trimStart('0')} ${THAI_MONTHS[monthIdx]} $beYear"
        if (!html.contains(expectedDate)) return null
        // Strip tags first: digits may sit in separate spans in the raw HTML.
        val text = html.replace(Regex("<[^>]*>"), " ")
        var searchFrom = 0
        while (true) {
            val labelIdx = text.indexOf("รางวัลที่ 1", searchFrom)
            if (labelIdx < 0) return null
            val window = text.substring(labelIdx, minOf(text.length, labelIdx + 600))
            val prizeIdx = window.indexOf("6,000,000")
            if (prizeIdx >= 0) {
                val slice = window.substring(prizeIdx, minOf(window.length, prizeIdx + 300))
                // "4, 2, 3, 2, 2, 4" (also tolerates "4 2 3 2 2 4" / "423224")
                Regex("""(\d(?:\s*,\s*\d){5})""").find(slice)?.let {
                    val digits = it.groupValues[1].filter { c -> c.isDigit() }
                    if (digits.length == 6) return digits
                }
                Regex("""(\d(?:\s+\d){5})""").find(slice)?.let {
                    val digits = it.groupValues[1].filter { c -> c.isDigit() }
                    if (digits.length == 6) return digits
                }
                Regex("""\d{6}""").find(slice)?.let { return it.value }
                return null // anchored on the real first prize but no digits: retry next poll
            }
            searchFrom = labelIdx + 1
        }
    }

    /**
     * Confirmed real GLO shape (from a live response):
     *   response.result.data.<key>.number[].value   e.g. data.first.number[0].value = "730640"
     * ("number" is an array of {"round": Int, "value": String} objects, not plain strings.)
     *
     * Falls back to a few looser shapes in case a different endpoint/prize key ever differs.
     */
    private fun extractPrizeNumber(root: JSONObject, key: String): String? {
        val data = root.optJSONObject("response")?.optJSONObject("result")?.optJSONObject("data")
        data?.optJSONObject(key)?.let { prizeObj ->
            val numArr = prizeObj.optJSONArray("number")
            if (numArr != null && numArr.length() > 0) {
                numArr.optJSONObject(0)?.optString("value")?.takeIf { it.isNotBlank() }?.let { return it }
                numArr.optString(0).takeIf { it.isNotBlank() && it != "null" }?.let { return it }
            }
            prizeObj.optString("value").takeIf { it.isNotBlank() }?.let { return it }
        }

        // Looser fallback shapes (older guesses, kept just in case):
        val containers = listOfNotNull(root.optJSONObject("response"), root)
        for (container in containers) {
            if (!container.has(key)) continue
            when (val value = container.get(key)) {
                is String -> if (value.isNotBlank()) return value
                is JSONArray -> if (value.length() > 0) return value.optString(0).takeIf { it.isNotBlank() }
                is JSONObject -> {
                    value.optJSONArray("number")?.let { arr ->
                        if (arr.length() > 0) {
                            arr.optJSONObject(0)?.optString("value")?.takeIf { it.isNotBlank() }?.let { return it }
                            return arr.optString(0).takeIf { it.isNotBlank() }
                        }
                    }
                    val numStr = value.optString("number", "")
                    if (numStr.isNotBlank()) return numStr
                }
                else -> {}
            }
        }
        return null
    }
}
