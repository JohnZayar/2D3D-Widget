package com.example.myanmar2d

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

/**
 * Always-on background capture engine: polls the live SET index, records
 * the 9:30 / 12:01 / 2:00 / 4:30 slot captures, polls the Thai GLO draw on
 * draw days, and re-syncs the capture alarms — whether or not the app is
 * open. (The exact alarms in [CaptureAlarmReceiver] run the same rules as
 * a backup path; whichever records first wins.)
 *
 * v1.4.3 (Po, 2026-11-30): the status-bar Live 2D notification is GONE —
 * the toggle, the "2D: <number>" / "Market Break" notifications and the
 * "ပိတ်မည်" stop action were removed. The service itself stays, because
 * it is the capture engine. Android still requires a foreground service to
 * show a notification, so it shows one minimal generic "running"
 * notification (same pattern as [OverlayTickerService]) — no 2D number,
 * no Live text. There is no way to turn the service off from the app any
 * more; it restarts on app open and on boot/update.
 */
class TwoDForegroundService : Service() {

    private val scope = CoroutineScope(Dispatchers.Default + Job())
    private var lastGloAttemptMs: Long = 0L
    private var alarmsResynced = false

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Must call startForeground within a few seconds of the service starting.
        // v1.4.3: minimal generic notification only — no Live 2D number any more.
        startForeground(NOTIFICATION_ID, buildServiceNotification())
        startUpdating()
        return START_STICKY
    }

    private fun startUpdating() {
        scope.launch {
            while (true) {
                maybePollGlo()
                if (!alarmsResynced && NetworkTime.isSynced()) {
                    alarmsResynced = true
                    try { AlarmScheduler.scheduleAll(applicationContext) } catch (ignored: Exception) {}
                }
                val nowCal = NetworkTime.now()
                val nowSeconds = MarketSchedule.secondsSinceMidnight(
                    nowCal.get(java.util.Calendar.HOUR_OF_DAY),
                    nowCal.get(java.util.Calendar.MINUTE),
                    nowCal.get(java.util.Calendar.SECOND)
                )
                if (!MarketSchedule.isMarketLiveNow(nowSeconds)) {
                    // The closing-capture moments (12:01:05 / 16:30:05) sit just
                    // OUTSIDE the "live" windows, so the live branch never
                    // sees them — handle closing captures from here.
                    maybeCaptureClosing()
                } else {
                    when (val result = SettradeRepository.fetchLiveSetIndex()) {
                        is SettradeRepository.FetchResult.Success -> {
                            maybeCapture(result.data)
                        }
                        is SettradeRepository.FetchResult.Failure -> {
                            // Nothing to show any more (v1.4.3: no Live
                            // notification) — just poll again next round.
                        }
                    }
                }
                delay(POLL_INTERVAL_MS)
            }
        }
    }

    /**
     * 3D (Thai GLO) draw-day polling, so the 3D number lands on its own —
     * no need for anyone to open the app or sit on the 3D tab. The main
     * loop ticks every 20s; on draw days (1st/16th) from 14:30 local this
     * races the fast portals (Sanook, Kapook, Thairath) about every 30
     * seconds until this period's result is frozen, then stops by itself. (Before this, nothing polled
     * GLO in the background at all: the number only updated while the app
     * was open — the 15-minute in-app loop — which is why it could sit
     * unposted until ~4 PM even though the result was out at ~3:17.)
     */
    private suspend fun maybePollGlo() {
        try {
            if (!GloRepository.isDrawPending()) return
            if (GloRepository.hasCurrentPeriodResult(applicationContext)) return
            val nowMs = System.currentTimeMillis()
            if (nowMs - lastGloAttemptMs < GLO_POLL_INTERVAL_MS) return
            lastGloAttemptMs = nowMs
            GloRepository.fetchAndFreeze(applicationContext)
        } catch (ignored: Exception) {
        }
    }

    /**
     * Slot capture, owned by this always-running service so captures happen
     * whether or not anyone opens the app. The exact alarms
     * (CaptureAlarmReceiver) run the same rules as a backup path; whichever
     * records first wins and the other path sees the slot already stored.
     *
     * Opening slots (9:30 / 2:00) record only once the fetched numbers are
     * provably the NEW session's (see HistoryStore.isNewSessionData) — the
     * service polls every 20s, so a still-stale page just means "check again
     * on the next poll" instead of locking in the previous session's finals.
     * Closing slots record at the official close + 5s (12:01:05 / 16:30:05),
     * when the finals are frozen and the standard app confirms them.
     */
    private fun maybeCapture(data: SettradeRepository.LiveMarketData) {
        try {
            val ctx = applicationContext
            val nowCal = NetworkTime.now()
            val today = SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()).format(nowCal.time)
            val capturedAt = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(nowCal.time)
            val nowSeconds = MarketSchedule.secondsSinceMidnight(
                nowCal.get(Calendar.HOUR_OF_DAY), nowCal.get(Calendar.MINUTE), nowCal.get(Calendar.SECOND)
            )
            captureOpeningSlot(
                ctx, today, HistoryStore.SLOT_0930,
                MarketSchedule.secondsSinceMidnight(MarketSchedule.MORNING_START_H, MarketSchedule.MORNING_START_M, MarketSchedule.MORNING_START_S),
                data, capturedAt, nowSeconds
            )
            captureOpeningSlot(
                ctx, today, HistoryStore.SLOT_1400,
                MarketSchedule.secondsSinceMidnight(MarketSchedule.REOPEN_H, MarketSchedule.REOPEN_M, MarketSchedule.REOPEN_S),
                data, capturedAt, nowSeconds
            )
            captureClosingSlot(
                ctx, today, HistoryStore.SLOT_1201,
                MarketSchedule.secondsSinceMidnight(MarketSchedule.SLOT_1_H, MarketSchedule.SLOT_1_M, MarketSchedule.SLOT_1_S),
                data, capturedAt, nowSeconds
            )
            captureClosingSlot(
                ctx, today, HistoryStore.SLOT_1630,
                MarketSchedule.secondsSinceMidnight(MarketSchedule.SLOT_2_H, MarketSchedule.SLOT_2_M, MarketSchedule.SLOT_2_S),
                data, capturedAt, nowSeconds
            )
        } catch (ignored: Exception) {
        }
    }

    /** Closing slots only — called from the not-live branch around 12:03 / 16:32. */
    private suspend fun maybeCaptureClosing() {
        try {
            val ctx = applicationContext
            val nowCal = NetworkTime.now()
            val today = SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()).format(nowCal.time)
            val nowSeconds = MarketSchedule.secondsSinceMidnight(
                nowCal.get(Calendar.HOUR_OF_DAY), nowCal.get(Calendar.MINUTE), nowCal.get(Calendar.SECOND)
            )
            val slot1Target = MarketSchedule.secondsSinceMidnight(MarketSchedule.SLOT_1_H, MarketSchedule.SLOT_1_M, MarketSchedule.SLOT_1_S)
            val slot2Target = MarketSchedule.secondsSinceMidnight(MarketSchedule.SLOT_2_H, MarketSchedule.SLOT_2_M, MarketSchedule.SLOT_2_S)
            val slot1Due = nowSeconds in slot1Target..(slot1Target + CLOSE_CAPTURE_WINDOW_SECONDS) &&
                HistoryStore.getSlot(ctx, today, HistoryStore.SLOT_1201) == null
            val slot2Due = nowSeconds in slot2Target..(slot2Target + CLOSE_CAPTURE_WINDOW_SECONDS) &&
                HistoryStore.getSlot(ctx, today, HistoryStore.SLOT_1630) == null
            if (!slot1Due && !slot2Due) return
            when (val result = SettradeRepository.fetchLiveSetIndex()) {
                is SettradeRepository.FetchResult.Success -> {
                    val capturedAt = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(NetworkTime.now().time)
                    if (slot1Due) {
                        HistoryStore.recordSlotIfAbsent(ctx, today, HistoryStore.SLOT_1201, result.data.set, result.data.value, capturedAt)
                    }
                    if (slot2Due) {
                        HistoryStore.recordSlotIfAbsent(ctx, today, HistoryStore.SLOT_1630, result.data.set, result.data.value, capturedAt)
                    }
                }
                is SettradeRepository.FetchResult.Failure -> {}
            }
        } catch (ignored: Exception) {
        }
    }

    private fun captureOpeningSlot(
        context: Context, today: String, slotKey: String, targetSeconds: Int,
        data: SettradeRepository.LiveMarketData, capturedAt: String, nowSeconds: Int
    ) {
        if (nowSeconds < targetSeconds || nowSeconds > targetSeconds + OPEN_CAPTURE_WINDOW_SECONDS) return
        if (HistoryStore.getSlot(context, today, slotKey) != null) return
        val baseline = HistoryStore.previousSessionFinal(context, today, slotKey)
        if (!HistoryStore.isNewSessionData(data.set, data.value, baseline)) return
        HistoryStore.recordSlotIfAbsent(context, today, slotKey, data.set, data.value, capturedAt)
    }

    private fun captureClosingSlot(
        context: Context, today: String, slotKey: String, targetSeconds: Int,
        data: SettradeRepository.LiveMarketData, capturedAt: String, nowSeconds: Int
    ) {
        if (nowSeconds < targetSeconds || nowSeconds > targetSeconds + CLOSE_CAPTURE_WINDOW_SECONDS) return
        if (HistoryStore.getSlot(context, today, slotKey) != null) return
        HistoryStore.recordSlotIfAbsent(context, today, slotKey, data.set, data.value, capturedAt)
    }

    /**
     * v1.4.3: Android still requires a foreground service to show a
     * notification, so this is the same minimal generic pattern as
     * [OverlayTickerService] — no 2D number, no Live text, no stop action.
     */
    private fun buildServiceNotification(): Notification {
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("Myanmar 2D အလုပ်လုပ်နေသည်")
            .setContentText("စာရင်းဖမ်းယူနေပါသည်")
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .build()
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "Myanmar 2D Service",
                NotificationManager.IMPORTANCE_MIN
            ).apply {
                description = "Background capture service ကို run နေစေရန်"
                setShowBadge(false)
            }
            val manager = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            manager.createNotificationChannel(channel)
        }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        // v1.4.3: the Live 2D status-bar notification is gone. The service
        // keeps only a minimal generic foreground notification (Android
        // requires one); the channel is renamed so the old "2D Live"
        // channel never shows again.
        const val CHANNEL_ID = "myanmar2d_service_channel"
        const val NOTIFICATION_ID = 1001

        // How often the service re-scrapes the live SET index while running
        // in the background. Kept longer than the in-app 2s ticker on
        // purpose, to avoid hammering the source site continuously all day.
        // (20s -> 10s in v1.3.8, with the dual-source fetch: Po could see the
        // background number trailing other apps while values were moving.)
        const val POLL_INTERVAL_MS = 10_000L

        // How long after an opening (9:30 / 2:00) the service keeps trying to
        // catch the first new-session numbers, and how long after a closing
        // target (12:03 / 16:32) a closing capture stays valid.
        const val OPEN_CAPTURE_WINDOW_SECONDS = 600
        const val CLOSE_CAPTURE_WINDOW_SECONDS = 1800

        // 3D draw-day polling cadence (see maybePollGlo): v1.3.9 polls every
        // 30 s so the number lands within ~a minute of the fastest portal
        // publishing it (was 60 s; the 2026-11-01 draw showed ~5 min late).
        const val GLO_POLL_INTERVAL_MS = 30_000L

        // v1.4.3: no enabled-pref any more — the toggle is gone and the
        // service always runs as the background capture engine.
        fun start(context: Context) {
            val intent = Intent(context, TwoDForegroundService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }
}
