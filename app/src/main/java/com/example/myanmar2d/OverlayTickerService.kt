package com.example.myanmar2d

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.view.Gravity
import android.view.WindowManager
import android.widget.TextView
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Draws a thin, full-width, always-on-top bar at the very top of the
 * screen (over whatever app is currently open) showing a live-scrolling
 * line of Set / Value / 2D / Thai lottery data - similar to
 * [LiveTickerBar] inside the app itself, but visible everywhere.
 *
 * v1.4.6: the ticker also shows gold + dollar prices (server
 * /api/prices, refreshed at most every 5 min) and the Thai first prize
 * follows the draw-day rule (Po, Dec 1) — on the 1st/16th the previous
 * draw's number stays hidden until today's result is actually stored
 * (server /api/3d "liveBarThai" decides when known, else the local
 * frozen-cache rule).
 *
 * v1.4.10: the slot numbers are server-driven too (GET /api/slots,
 * refreshed at most every 5 min) — opening slots (09:30, 14:00) show
 * the SetLive Internet number once the server's override lands, "--"
 * before that; the local tick capture is never shown as an opening
 * number (Po, Dec 2: the bar showed the 09:30 tick 12 while the real
 * numbers were Modern 26 / Internet 11). Closing slots (12:01, 16:30)
 * show the server's tick, local tick only as fallback when the server
 * is unreachable.
 *
 * Requires the "Display over other apps" permission, which the user must
 * grant manually from Settings (Android does not allow requesting it via
 * a normal runtime dialog) - see [MainActivity] for the permission flow.
 *
 * Android still requires a small mandatory notification for any running
 * foreground service; that notification is kept as low-priority/minimal
 * as the platform allows.
 */
class OverlayTickerService : Service() {

    private val scope = CoroutineScope(Dispatchers.Default + Job())
    private var windowManager: WindowManager? = null
    private var tickerView: TextView? = null
    private val mainHandler = Handler(Looper.getMainLooper())
    private var scrollRunnable: Runnable? = null

    // v1.4.6: gold + dollar prices (server /api/prices) and the server's
    // Live-bar Thai value (server /api/3d "liveBarThai"), both refreshed
    // at most every 5 minutes — the ticker itself rebuilds every 10 s.
    // Prices change slowly; a failed refresh keeps the last good values.
    private var cachedPrices: ServerApi.ServerPrices? = null
    private var pricesFetchedAtMs = 0L
    private var pricesFailedAtMs = 0L
    // Tri-state for the server Thai value: serverThaiKnown == false means
    // never fetched (or never succeeded) — fall back to the local rule.
    // When known, cachedServerThai is the value, or null when the server
    // says the bar must stay blank (draw-day morning).
    private var cachedServerThai: String? = null
    private var serverThaiKnown = false
    private var serverThaiFetchedAtMs = 0L
    private var serverThaiFailedAtMs = 0L
    // v1.4.10: server slot numbers (GET /api/slots), refreshed at most
    // every 5 minutes like prices/Thai. The cache is date-keyed: slots
    // are per-day, so a cache from a previous day must never be used.
    private var cachedServerSlots: Map<String, ServerApi.ServerSlot>? = null
    private var cachedServerSlotsDate: String? = null
    private var serverSlotsFetchedAtMs = 0L
    private var serverSlotsFailedAtMs = 0L

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            setEnabledPref(applicationContext, false)
            stopSelf()
            return START_NOT_STICKY
        }

        startForeground(NOTIFICATION_ID, buildServiceNotification())
        showOverlay()
        startUpdating()
        return START_STICKY
    }

    private fun showOverlay() {
        if (tickerView != null) return

        windowManager = getSystemService(Context.WINDOW_SERVICE) as WindowManager

        val overlayType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        } else {
            @Suppress("DEPRECATION")
            WindowManager.LayoutParams.TYPE_PHONE
        }

        val barHeightPx = (26 * resources.displayMetrics.density).toInt()

        // System ရဲ့ တကယ့် status bar (နာရီ/battery) အမြင့်ကို တိုင်းပြီး၊
        // ကျွန်တော်တို့ bar ကို အဲဒီ အောက်ကနေမှ စတင်ပြရန် y offset ချမယ်
        val statusBarResId = resources.getIdentifier("status_bar_height", "dimen", "android")
        val statusBarHeightPx = if (statusBarResId > 0) {
            resources.getDimensionPixelSize(statusBarResId)
        } else {
            (24 * resources.displayMetrics.density).toInt()
        }

        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            barHeightPx,
            overlayType,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.TOP
            y = statusBarHeightPx // status bar ရဲ့ တိုက်ရိုက်အောက်ကနေ စတင်မည်
        }

        val tv = TextView(this).apply {
            setBackgroundColor(Color.parseColor("#FFFFE600")) // app ရဲ့ အဝါရောင် theme အတိုင်း
            setTextColor(Color.BLACK)
            textSize = 13f
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setSingleLine(true)
            setHorizontallyScrolling(true)
            ellipsize = null
            gravity = Gravity.CENTER_VERTICAL
            setPadding(24, 4, 24, 4)
            text = "Myanmar 2D - Live bar စတင်နေသည်..."
        }

        tickerView = tv
        try {
            windowManager?.addView(tv, params)
            startCustomMarquee(tv)
        } catch (e: Exception) {
            // Permission not actually granted (or revoked) - stop cleanly
            // rather than crash the whole service.
            stopSelf()
        }
    }

    /**
     * Manual continuous right-to-left scroll using View.scrollTo(), which
     * (unlike Android's built-in ellipsize=MARQUEE) is never reset by a
     * setText() call - so refreshing the ticker's text every poll interval
     * no longer interrupts or restarts the scroll animation.
     */
    private fun startCustomMarquee(tv: TextView) {
        val stepPx = (1.6f * resources.displayMetrics.density).toInt().coerceAtLeast(1)
        val intervalMs = 16L // ~60fps

        tv.post {
            tv.scrollTo(-tv.width.coerceAtLeast(1), 0) // စတင်ချိန်မှာ ညာဘက်က off-screen ကနေ ဝင်လာမည်
        }

        scrollRunnable = object : Runnable {
            override fun run() {
                val textWidth = tv.layout?.getLineWidth(0)?.toInt()
                    ?: tv.paint.measureText(tv.text.toString()).toInt()
                val viewWidth = tv.width
                if (viewWidth > 0) {
                    var newScrollX = tv.scrollX + stepPx
                    if (newScrollX > textWidth) {
                        newScrollX = -viewWidth // ဘယ်ဘက်ကနေ လုံးဝထွက်သွားရင် ညာဘက်က ပြန်ဝင်လာမည်
                    }
                    tv.scrollTo(newScrollX, 0)
                }
                mainHandler.postDelayed(this, intervalMs)
            }
        }
        mainHandler.post(scrollRunnable!!)
    }

    private fun startUpdating() {
        scope.launch {
            while (true) {
                val text = buildTickerText()
                withContext(Dispatchers.Main) {
                    tickerView?.text = text
                }
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    private val greenHighlight = Color.parseColor("#4CAF50")

    /** Same highlight rule as the in-app LiveTickerBar: hundredths digit for Set, last integer digit for Value. */
    private fun appendHighlightedSet(sb: SpannableStringBuilder, setText: String) {
        val parts = setText.split('.')
        if (parts.size > 1 && parts[1].length >= 2) {
            sb.append(parts[0]).append(".").append(parts[1].substring(0, 1))
            val start = sb.length
            sb.append(parts[1].substring(1, 2))
            sb.setSpan(ForegroundColorSpan(greenHighlight), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (parts[1].length > 2) sb.append(parts[1].substring(2))
        } else {
            sb.append(setText)
        }
    }

    private fun appendHighlightedValue(sb: SpannableStringBuilder, valueText: String) {
        val parts = valueText.split('.')
        val intPart = parts.getOrNull(0).orEmpty()
        if (parts.size > 1 && intPart.isNotEmpty()) {
            sb.append(intPart.substring(0, intPart.length - 1))
            val start = sb.length
            sb.append(intPart.substring(intPart.length - 1))
            sb.setSpan(ForegroundColorSpan(greenHighlight), start, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            sb.append(".").append(parts[1])
        } else {
            sb.append(valueText)
        }
    }

    /**
     * v1.4.6: refresh gold + dollar prices from the server (GET
     * /api/prices) at most every 5 minutes. A failed refresh keeps the
     * last good values (or nulls -> "--" on first run).
     */
    private suspend fun refreshPricesIfStale() {
        val nowMs = System.currentTimeMillis()
        if (nowMs - pricesFetchedAtMs < PRICES_REFRESH_MS) return
        if (pricesFailedAtMs > 0 && nowMs - pricesFailedAtMs < PRICES_REFRESH_MS) return
        val fetched = ServerApi.fetchPrices()
        if (fetched != null) {
            cachedPrices = fetched
            pricesFetchedAtMs = nowMs
        } else {
            pricesFailedAtMs = nowMs
        }
    }

    /**
     * v1.4.6: refresh the server's Live-bar Thai value (GET /api/3d
     * "liveBarThai") at most every 5 minutes. When known, the server's
     * answer wins: a value shows it, null means blank (draw-day morning).
     * A failed refresh keeps the previous known state (or unknown).
     */
    private suspend fun refreshServerThaiIfStale() {
        val nowMs = System.currentTimeMillis()
        if (nowMs - serverThaiFetchedAtMs < SERVER_THAI_REFRESH_MS) return
        if (serverThaiFailedAtMs > 0 && nowMs - serverThaiFailedAtMs < SERVER_THAI_REFRESH_MS) return
        val fetched = ServerApi.fetch3D()
        if (fetched != null) {
            cachedServerThai = fetched.liveBarThai
            serverThaiKnown = true
            serverThaiFetchedAtMs = nowMs
        } else {
            serverThaiFailedAtMs = nowMs
        }
    }

    /**
     * v1.4.10: refresh the server's slot numbers (GET /api/slots) at most
     * every 5 minutes, like prices/Thai. A failed refresh keeps the last
     * good values for the same date (or nothing); a cache from another
     * date is discarded and refetched immediately — slots are per-day.
     */
    private suspend fun refreshServerSlotsIfStale(today: String) {
        if (cachedServerSlotsDate != today) {
            cachedServerSlots = null
            cachedServerSlotsDate = today
            serverSlotsFetchedAtMs = 0L
            serverSlotsFailedAtMs = 0L
        }
        val nowMs = System.currentTimeMillis()
        if (nowMs - serverSlotsFetchedAtMs < SERVER_SLOTS_REFRESH_MS) return
        if (serverSlotsFailedAtMs > 0 && nowMs - serverSlotsFailedAtMs < SERVER_SLOTS_REFRESH_MS) return
        val fetched = ServerApi.fetchSlots(today)
        if (fetched != null) {
            cachedServerSlots = fetched
            serverSlotsFetchedAtMs = nowMs
        } else {
            serverSlotsFailedAtMs = nowMs
        }
    }

    /**
     * v1.4.10: what the Live bar shows for one slot. Server-first, same
     * rule as the in-app cards since v1.4.9:
     * - Opening slots (09:30, 14:00): the server slot's SetLive Internet
     *   number, but ONLY once the server says source is "setlive" or
     *   "setlive-history" — before the override lands the answer is
     *   "--". The server's "2d" on a tick-only opening slot is the tick
     *   capture, so it must never be used here (Po, Dec 2: the bar
     *   showed the 09:30 tick 12 while the real numbers were Modern 26
     *   / Internet 11).
     * - Closing slots (12:01, 16:30): the server slot's "2d", which IS
     *   the tick capture and the answer. If the server has no record
     *   (fetch failed), the local HistoryStore tick is the fallback —
     *   the tick is the closing number.
     * - No server record and no fallback: "--".
     */
    private fun serverSlotText(today: String, key: String, opening: Boolean): String {
        val server = if (cachedServerSlotsDate == today) cachedServerSlots?.get(key) else null
        if (opening) {
            if (server?.source == "setlive" || server?.source == "setlive-history") {
                server.setlive2d?.let { return it }
            }
            return "--"
        }
        server?.twoD?.let { return it }
        HistoryStore.getSlot(applicationContext, today, key)?.let {
            return calculate2D(it.set, it.value)
        }
        return "--"
    }

    /**
     * Po's exact format (Dec 1): "ယနေ့ ရွှေဈေး <gold> , ဒေါ်လာဈေး <dollar>"
     * — gold first (MMK per kyattha, 16 Pe Ye headline grade), dollar
     * second (MMK per USD), "--" for a value with no data yet.
     */
    private fun pricesSegment(): String {
        val prices = cachedPrices
        val goldText = prices?.goldSell?.let { "%,.0f".format(it) }
            ?: prices?.goldBuy?.let { "%,.0f".format(it) }
            ?: "--"
        val usdText = prices?.usdMmk?.let { "%,.0f".format(it) } ?: "--"
        return "   |   ယနေ့ ရွှေဈေး $goldText , ဒေါ်လာဈေး $usdText"
    }

    /**
     * The "Thai ..." segment, or "" when it must be omitted. Server-first:
     * when the server's liveBarThai is known it decides (value -> show,
     * null -> blank on a draw-day morning). Otherwise the local rule on
     * the frozen cache (draw-day + cached draw is not today -> blank).
     */
    private fun thaiSegment(cached: GloRepository.GloDrawResult?, today: String): String {
        if (serverThaiKnown) {
            val value = cachedServerThai ?: return ""
            return "   |   Thai $value"
        }
        val text = GloRepository.liveBarThai(cached, today)
        if (text.isEmpty()) return ""
        return "   |   Thai $text"
    }

    private suspend fun buildTickerText(): CharSequence {
        refreshPricesIfStale()
        refreshServerThaiIfStale()
        val thai = GloRepository.readCached(applicationContext)

        val dateFmt = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.getDefault())
        val nowCal = NetworkTime.now()
        val today = dateFmt.format(nowCal.time)
        refreshServerSlotsIfStale(today)
        // v1.4.10: slot numbers are server-driven (same rule as the
        // in-app cards since v1.4.9) — the local HistoryStore tick is
        // never shown for an opening slot; it survives only as the
        // closing-slot fallback when the server is unreachable.
        val slot0930Text = serverSlotText(today, HistoryStore.SLOT_0930, opening = true)
        val slot1400Text = serverSlotText(today, HistoryStore.SLOT_1400, opening = true)
        val slot1201Text = serverSlotText(today, HistoryStore.SLOT_1201, opening = false)
        val slot1630Text = serverSlotText(today, HistoryStore.SLOT_1630, opening = false)

        val nowSeconds = MarketSchedule.secondsSinceMidnight(
            nowCal.get(java.util.Calendar.HOUR_OF_DAY),
            nowCal.get(java.util.Calendar.MINUTE),
            nowCal.get(java.util.Calendar.SECOND)
        )

        // App ရဲ့ Top Ticker Bar အတိုင်းပဲ - break period မှာ SET/Value/2D
        // live ဂဏန်းတွေ ရပ်ပြီး "Market Break" ပြပါမည် (ဒါပေမဲ့ အတည်ပြုပြီးသား
        // 12:01/4:30 ဂဏန်းတွေကတော့ Live ပျောက်သွားလည်း ဆက်ပြနေရမည်)
        if (!MarketSchedule.isMarketLiveNow(nowSeconds)) {
            val sb = SpannableStringBuilder()
            sb.append("9:30AM ").append(slot0930Text)
            sb.append("   |   12:01PM ").append(slot1201Text)
            sb.append("   |   2PM ").append(slot1400Text)
            sb.append("   |   4:30PM ").append(slot1630Text)
            sb.append("   |   Market Break \u2022 Reopens ").append(MarketSchedule.reopenLabel(nowSeconds))
            sb.append(pricesSegment())
            sb.append(thaiSegment(thai, today))
            return sb
        }

        val sb = SpannableStringBuilder()
        when (val result = SettradeRepository.fetchLiveSetIndex()) {
            is SettradeRepository.FetchResult.Success -> {
                val d = result.data
                sb.append("9:30AM ").append(slot0930Text)
                sb.append("   |   12:01PM ").append(slot1201Text)
                sb.append("   |   SET ")
                appendHighlightedSet(sb, "%.2f".format(d.set))
                sb.append("   |   Value ")
                appendHighlightedValue(sb, "%,.2f".format(d.value))
                sb.append("   |   2D ").append(d.twoD)
                sb.append("   |   2PM ").append(slot1400Text)
                sb.append("   |   4:30PM ").append(slot1630Text)
                sb.append(pricesSegment())
                sb.append(thaiSegment(thai, today))
                sb.append("   |   Live")
            }
            is SettradeRepository.FetchResult.Failure -> {
                sb.append("9:30AM ").append(slot0930Text)
                sb.append("   |   12:01PM ").append(slot1201Text)
                sb.append("   |   SET --   |   Value --")
                sb.append("   |   2PM ").append(slot1400Text)
                sb.append("   |   4:30PM ").append(slot1630Text)
                sb.append(pricesSegment())
                sb.append(thaiSegment(thai, today))
                sb.append("   |   ခဏစောင့်ပါ...")
            }
        }
        return sb
    }

    private fun buildServiceNotification(): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Myanmar 2D Live Bar အလုပ်လုပ်နေသည်")
            .setContentText("ပိတ်ရန် App ထဲက Switch ကို off ပါ")
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .build()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Live Bar Service",
                NotificationManager.IMPORTANCE_MIN
            ).apply {
                description = "Screen ထိပ်ဆုံးက Live bar ကို run နေစေရန်"
                setShowBadge(false)
            }
            val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            manager.createNotificationChannel(channel)
        }
    }

    override fun onDestroy() {
        scrollRunnable?.let { mainHandler.removeCallbacks(it) }
        scrollRunnable = null
        tickerView?.let {
            try {
                windowManager?.removeView(it)
            } catch (e: Exception) {
                // View was already removed / never attached - ignore.
            }
        }
        tickerView = null
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val CHANNEL_ID = "overlay_ticker_channel"
        const val NOTIFICATION_ID = 1002
        const val ACTION_STOP = "com.example.myanmar2d.OVERLAY_STOP"

        // Overlay is meant to feel closer to real-time than the pull-down
        // notification, but still avoids hammering the source site.
        const val POLL_INTERVAL_MS = 10_000L

        // v1.4.6: gold/dollar prices and the server Thai value refresh at
        // most every 5 minutes (the ticker rebuilds every 10 s).
        const val PRICES_REFRESH_MS = 5 * 60 * 1000L
        const val SERVER_THAI_REFRESH_MS = 5 * 60 * 1000L
        // v1.4.10: server slot numbers refresh at most every 5 minutes too.
        const val SERVER_SLOTS_REFRESH_MS = 5 * 60 * 1000L

        private const val PREFS_NAME = "myanmar2d_settings"
        private const val KEY_ENABLED = "overlay_bar_enabled"

        fun isEnabledPref(context: Context): Boolean =
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getBoolean(KEY_ENABLED, false)

        fun setEnabledPref(context: Context, enabled: Boolean) {
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit().putBoolean(KEY_ENABLED, enabled).apply()
        }

        fun start(context: Context) {
            setEnabledPref(context, true)
            val intent = Intent(context, OverlayTickerService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }

        fun stop(context: Context) {
            setEnabledPref(context, false)
            val intent = Intent(context, OverlayTickerService::class.java).apply {
                action = ACTION_STOP
            }
            context.startService(intent)
        }
    }
}
