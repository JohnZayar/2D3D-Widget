package com.example.myanmar2d

import java.util.Calendar

/**
 * Single source of truth for the daily live/break schedule, so the in-app
 * ticker, the status-bar notification, and the overlay bar all agree on
 * exactly when the market is "live" vs "on break".
 */
object MarketSchedule {

    // v1.4.12: closed days. Weekends are known locally; SET holidays are
    // learned from the server (/api/live "closed": true, server v1.3.6
    // checks the SetLive holiday calendar daily) and remembered here so
    // every surface blanks the Live number instead of ticking the last
    // close all day (Po, 2026-12-15: other apps show nothing on closed
    // days). Date string "yyyy-MM-dd" (Yangon) the server last said is
    // closed; null when unknown/open.
    @Volatile var serverClosedDate: String? = null

    fun isWeekendNow(): Boolean {
        val dow = NetworkTime.now().get(Calendar.DAY_OF_WEEK)
        return dow == Calendar.SATURDAY || dow == Calendar.SUNDAY
    }

    /** True on Sat/Sun or a server-confirmed SET holiday (today). */
    fun isClosedDayNow(today: String): Boolean =
        isWeekendNow() || serverClosedDate == today
    const val MORNING_START_H = 9
    const val MORNING_START_M = 30
    const val MORNING_START_S = 2

    // Final-capture slots: the official close + 5 seconds (12:01:05 /
    // 16:30:05 Myanmar) - the moment the standard app confirms and posts
    // the result. (Po, 2026-10-20: the numbers are frozen well before the
    // close, so confirming at +2 minutes like v1.0-v1.3.x did just posted
    // the same result 2 minutes late. The old app's stale locks at :06 came
    // from capturedAt being snapshotted BEFORE the fetch and from cached
    // pages - both fixed in v1.1 - not from the close itself.)
    const val SLOT_1_H = 12
    const val SLOT_1_M = 1
    const val SLOT_1_S = 5

    const val REOPEN_H = 14
    const val REOPEN_M = 0
    const val REOPEN_S = 2

    const val SLOT_2_H = 16
    const val SLOT_2_M = 30
    const val SLOT_2_S = 5

    fun secondsSinceMidnight(h: Int, m: Int, s: Int): Int = h * 3600 + m * 60 + s

    /** True only during the two live-trading windows: 9:30-12:01 and 14:00-16:30.
     *  Never on a closed day (weekend / server-confirmed holiday). */
    fun isMarketLiveNow(nowSeconds: Int): Boolean {
        if (isWeekendNow()) return false
        val today = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.US)
            .format(NetworkTime.now().time)
        if (serverClosedDate == today) return false
        val morningStart = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
        val slot1Target = secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S)
        val reopen = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)
        val slot2Target = secondsSinceMidnight(SLOT_2_H, SLOT_2_M, SLOT_2_S)
        return (nowSeconds in morningStart until slot1Target) || (nowSeconds in reopen until slot2Target)
    }

    /** What to show while paused/closed. */
    fun reopenLabel(nowSeconds: Int): String {
        val morningStart = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
        val reopen = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)
        return when {
            nowSeconds < morningStart -> "9:30 AM"
            nowSeconds < reopen -> "2:00 PM"
            else -> "9:30 AM"
        }
    }
}
