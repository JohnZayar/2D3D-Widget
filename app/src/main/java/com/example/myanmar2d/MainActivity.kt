package com.example.myanmar2d

import android.content.Context
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.*
import androidx.compose.animation.core.*
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.basicMarquee
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.ExperimentalMaterialApi
import androidx.compose.material.pullrefresh.PullRefreshIndicator
import androidx.compose.material.pullrefresh.pullRefresh
import androidx.compose.material.pullrefresh.rememberPullRefreshState
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Locale

private val YellowTop = Color(0xFFFFE600)
private val RedCard = Color(0xFFF44336)
private val GreenPill = Color(0xFF4CAF50)
private val GoldGreen = Color(0xFF43A047)
private val TickerBg = Color(0xFF111111)

// Restyle palette (v1.2): same yellow/red identity, cleaner execution —
// gold gradient header, deep-red gradient result cards, dark ink accents.
private val GoldDeep = Color(0xFFFFB300)
private val RedCardLight = Color(0xFFEF5350)
private val RedCardDeep = Color(0xFFC62828)
private val InkDark = Color(0xFF212121)
private val RedCardBrush: Brush
    get() = Brush.verticalGradient(listOf(RedCardLight, RedCardDeep))

// v1.3: Po prefers yellow cards — same gold as the header.
private val YellowCardBrush: Brush
    get() = Brush.verticalGradient(listOf(YellowTop, GoldDeep))

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        AlarmScheduler.scheduleAll(this)
        // v1.4.4: TwoDForegroundService is gone — the server (2dapi.23ledger.com)
        // captures on schedule, and the app reads from it when opened. No
        // background service, no notification.
        if (OverlayTickerService.isEnabledPref(this) && Settings.canDrawOverlays(this)) {
            OverlayTickerService.start(this)
        }
        setContent {
            MaterialTheme {
                AppRoot()
            }
        }
    }
}

private enum class Tab { HOME, RESULTS_2D, RESULTS_3D }

@Composable
private fun AppRoot() {
    var tab by remember { mutableStateOf(Tab.HOME) }
    var livePreview by remember { mutableStateOf<LivePreview?>(null) }
    var thaiLottery by remember { mutableStateOf<GloRepository.GloDrawResult?>(null) }
    val context = LocalContext.current
    val dateFmt = remember { SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()) }
    val timeFmt = remember { SimpleDateFormat("HH:mm:ss", Locale.getDefault()) }

    // v1.4.4: the background capture service is gone — the server
    // (2dapi.23ledger.com) captures on schedule and the app reads from it
    // when opened, so there is no status-bar Live notification and no
    // always-on service any more. Exact alarms stay as the silent local
    // fallback for 2D slots only.
    // Screen ထိပ်ဆုံးက Live Bar (overlay) ကို ပြ/မပြ toggle
    var overlayBarEnabled by remember { mutableStateOf(OverlayTickerService.isEnabledPref(context)) }
    val overlayPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) {
        // ပြန်ရောက်လာရင် permission တကယ်ရလား ပြန်စစ်မယ်
        if (Settings.canDrawOverlays(context)) {
            OverlayTickerService.start(context)
            overlayBarEnabled = true
        }
    }
    val onToggleOverlayBar: (Boolean) -> Unit = { wantEnabled ->
        if (wantEnabled) {
            if (Settings.canDrawOverlays(context)) {
                OverlayTickerService.start(context)
                overlayBarEnabled = true
            } else {
                val intent = android.content.Intent(
                    Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:${context.packageName}")
                )
                overlayPermissionLauncher.launch(intent)
            }
        } else {
            OverlayTickerService.stop(context)
            overlayBarEnabled = false
        }
    }

    val coroutineScope = rememberCoroutineScope()
    var isRefreshing by remember { mutableStateOf(false) }

    suspend fun refreshLiveDataNow() {
        // v1.4.4: server first (its clock-stamped numbers), local scrape fallback.
        ServerApi.fetchLive()?.let { server ->
            livePreview = LivePreview(server.set, server.value, server.date, server.time)
            return
        }
        when (val result = SettradeRepository.fetchLiveSetIndex()) {
            is SettradeRepository.FetchResult.Success -> {
                val now = NetworkTime.now()
                livePreview = LivePreview(
                    result.data.set, result.data.value,
                    dateFmt.format(now.time), timeFmt.format(now.time)
                )
            }
            is SettradeRepository.FetchResult.Failure -> {}
        }
    }

    LaunchedEffect(Unit) {
        while (true) {
            // v1.4.4: server first; on success the server's own date/time
            // stamp is shown and the loop ticks every 5 s (server data
            // changes slower than the scrape). On null, fall back to the
            // existing scrape block at the old 2 s cadence.
            val server = ServerApi.fetchLive()
            if (server != null) {
                livePreview = LivePreview(server.set, server.value, server.date, server.time)
                delay(5000)
                continue
            }
            when (val result = SettradeRepository.fetchLiveSetIndex()) {
                is SettradeRepository.FetchResult.Success -> {
                    val now = NetworkTime.now()
                    livePreview = LivePreview(
                        result.data.set, result.data.value,
                        dateFmt.format(now.time), timeFmt.format(now.time)
                    )
                }
                is SettradeRepository.FetchResult.Failure -> {}
            }
            delay(2000)
        }
    }

    // Thai (GLO) lottery: show whatever is cached immediately (never blank on cold start),
    // then try to fetch/freeze this period's (1st/16th, phone's local clock) result.
    LaunchedEffect(Unit) {
        thaiLottery = GloRepository.readCached(context)

        while (true) {
            // v1.4.4: server first — the server's 3D history is the
            // background source now (the foreground service's draw-day
            // polling is gone with it). On success, persist it (including
            // the cached current-period result on draw days, so the
            // "Confirmed" banner stops spinning) and show the newest entry.
            val serverHistory = ServerApi.fetch3DHistory()
            if (!serverHistory.isNullOrEmpty()) {
                GloRepository.syncHistoryFromServer(context, serverHistory)
                val newest = serverHistory.first()
                thaiLottery = GloRepository.GloDrawResult(
                    drawDateKey = newest.drawDateKey,
                    displayDate = newest.drawDateKey,
                    firstPrize = newest.firstPrize,
                    last3 = newest.last3,
                    last2 = null
                )
            } else {
                when (val result = GloRepository.fetchAndFreeze(context)) {
                    is GloRepository.FetchResult.Success -> thaiLottery = result.data
                    is GloRepository.FetchResult.Failure -> {} // keep showing whatever's cached
                }
            }
            // Draw-day afternoons, while the result is about to publish:
            // recheck every minute so the 3D number shows as soon as the
            // API posts it. Otherwise every 15 minutes is plenty.
            val drawPending = GloRepository.isDrawPending() &&
                !GloRepository.hasCurrentPeriodResult(context)
            delay(if (drawPending) 60_000L else 15 * 60 * 1000L)
        }
    }

    Scaffold(
        topBar = {
            Column {
                TopBar(
                    current = tab,
                    onTabSelected = { tab = it },
                    overlayBarEnabled = overlayBarEnabled,
                    onToggleOverlayBar = onToggleOverlayBar
                )
                LiveTickerBar(
                    live = livePreview,
                    thai = thaiLottery,
                    marketLive = isMarketLiveNow(
                        secondsSinceMidnight(
                            NetworkTime.now().get(Calendar.HOUR_OF_DAY),
                            NetworkTime.now().get(Calendar.MINUTE),
                            NetworkTime.now().get(Calendar.SECOND)
                        )
                    )
                )
            }
        }
    ) { padding ->
        Box(Modifier.padding(padding)) {
            when (tab) {
                Tab.HOME -> HomeScreen(
                    livePreviewShared = livePreview,
                    isRefreshing = isRefreshing,
                    onManualRefresh = {
                        coroutineScope.launch {
                            isRefreshing = true
                            refreshLiveDataNow()
                            isRefreshing = false
                        }
                    }
                )
                Tab.RESULTS_2D -> ResultsList2D()
                Tab.RESULTS_3D -> ThaiHistoryScreen()
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun LiveTickerBar(live: LivePreview?, thai: GloRepository.GloDrawResult?, marketLive: Boolean) {
    // Draw-day rule (Po, Dec 1): on the 1st/16th the bar stays blank for
    // Thai until today's result is actually stored — the previous draw's
    // number must not be shown on a draw-day morning. "" means blank:
    // the whole "Thai ..." segment is omitted below.
    val todayKey = SimpleDateFormat("yyyy-MM-dd", Locale.US).format(NetworkTime.now().time)
    val thaiText = GloRepository.liveBarThai(thai, todayKey)
    val thaiSegment = if (thaiText.isEmpty()) "" else "  |  Thai: $thaiText"

    if (!marketLive) {
        val nowSecondsForLabel = secondsSinceMidnight(
            NetworkTime.now().get(Calendar.HOUR_OF_DAY),
            NetworkTime.now().get(Calendar.MINUTE),
            NetworkTime.now().get(Calendar.SECOND)
        )
        Surface(modifier = Modifier.fillMaxWidth(), color = YellowTop, shadowElevation = 4.dp) {
            Text(
                "Market Break  \u2022  ${marketReopenLabel(nowSecondsForLabel)}$thaiSegment",
                color = InkDark.copy(alpha = 0.75f),
                fontSize = 12.sp,
                maxLines = 1,
                softWrap = false,
                modifier = Modifier.fillMaxWidth().padding(vertical = 8.dp).padding(horizontal = 12.dp)
            )
        }
        return
    }

    val setText = live?.let { "%.2f".format(it.set) } ?: "1569.49"
    val valueText = live?.let { "%,.2f".format(it.value) } ?: "54,381.15"

    val tickerText = buildAnnotatedString {
        append("Set ")
        // highlight the 2nd digit after Set's decimal point
        val setParts = setText.split('.')
        if (setParts.size > 1 && setParts[1].length >= 2) {
            append(setParts[0] + "." + setParts[1].substring(0, 1))
            withStyle(SpanStyle(color = GoldGreen, fontWeight = FontWeight.Bold)) {
                append(setParts[1].substring(1, 2))
            }
            if (setParts[1].length > 2) append(setParts[1].substring(2))
        } else {
            append(setText)
        }

        append("     |     Val ")
        // highlight the 1 digit right before Val's decimal point
        val valParts = valueText.split('.')
        val valInt = valParts.getOrNull(0).orEmpty()
        if (valParts.size > 1 && valInt.isNotEmpty()) {
            append(valInt.substring(0, valInt.length - 1))
            withStyle(SpanStyle(color = GoldGreen, fontWeight = FontWeight.Bold)) {
                append(valInt.substring(valInt.length - 1))
            }
            append("." + valParts[1])
        } else {
            append(valueText)
        }

        if (thaiSegment.isNotEmpty()) append("     |     Thai: $thaiText     |     ")
    }

    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = YellowTop,
        shadowElevation = 4.dp
    ) {
        Text(
            text = tickerText,
            color = InkDark,
            fontSize = 12.sp,
            maxLines = 1,
            softWrap = false,
            modifier = Modifier
                .fillMaxWidth()
                .padding(vertical = 8.dp)
                .basicMarquee(
                    iterations = Int.MAX_VALUE,
                    velocity = 55.dp
                )
        )
    }
}

@Composable
private fun ThaiHistoryScreen() {
    val context = LocalContext.current
    var history by remember { mutableStateOf(GloRepository.getHistory(context)) }
    var cached by remember { mutableStateOf(GloRepository.readCached(context)) }
    var isDrawDayLive by remember { mutableStateOf(false) }
    val keyFmt = remember { SimpleDateFormat("yyyy-MM-dd", Locale.US) }

    LaunchedEffect(Unit) {
        while (true) {
            // v1.4.4: server first — the server is the background 3D source
            // now. Persist it (draw-day newest entry also refreshes the
            // cached result the "Confirmed" banner reads) and show it.
            val serverHistory = ServerApi.fetch3DHistory()
            if (!serverHistory.isNullOrEmpty()) {
                GloRepository.syncHistoryFromServer(context, serverHistory)
                history = serverHistory
                cached = GloRepository.readCached(context)
            }

            val now = NetworkTime.now()
            val dayOfMonth = now.get(Calendar.DAY_OF_MONTH)
            val nowSeconds = secondsSinceMidnight(
                now.get(Calendar.HOUR_OF_DAY), now.get(Calendar.MINUTE), now.get(Calendar.SECOND)
            )
            val noon = secondsSinceMidnight(12, 0, 0)
            val isDrawDay = dayOfMonth == 1 || dayOfMonth == 16
            isDrawDayLive = isDrawDay && nowSeconds >= noon

            if (isDrawDayLive) {
                val todayKey = keyFmt.format(now.time)
                if (cached == null || cached?.drawDateKey != todayKey) {
                    when (val result = GloRepository.fetchAndFreeze(context)) {
                        is GloRepository.FetchResult.Success -> {
                            cached = result.data
                            history = GloRepository.getHistory(context)
                        }
                        is GloRepository.FetchResult.Failure -> {}
                    }
                }
            }
            delay(30_000)
        }
    }

    Column(Modifier.fillMaxSize()) {
        if (isDrawDayLive) {
            val now = NetworkTime.now()
            val todayKey = keyFmt.format(now.time)
            val confirmedToday = cached?.takeIf { it.drawDateKey == todayKey }

            Surface(color = Color.Transparent, modifier = Modifier.fillMaxWidth()) {
                Column(
                    Modifier.background(RedCard).padding(20.dp).fillMaxWidth(),
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    if (confirmedToday != null) {
                        Text(confirmedToday.last3, fontSize = 64.sp, fontWeight = FontWeight.Bold, color = Color(0xFFFFEB3B))
                        Spacer(Modifier.height(8.dp))
                        Text("Confirmed \u2022 $todayKey", fontSize = 13.sp, color = Color.White)
                    } else {
                        CircularProgressIndicator(color = Color.White, modifier = Modifier.size(28.dp))
                        Spacer(Modifier.height(8.dp))
                        Text("Live \u2022 ရလဒ်ကို ခဏစောင့်ပါ", fontSize = 14.sp, color = Color.White)
                    }
                }
            }
        }

        if (history.isEmpty()) {
            Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Spacer(Modifier.height(40.dp))
                Text(
                    "Thai lottery ရလဒ် မရှိသေးပါ။ ၁ ရက် သို့မဟုတ် ၁၆ ရက်နေ့ ရလဒ်ထွက်တာနဲ့ ဒီနေရာမှာ ပေါ်လာပါလိမ့်မယ်။",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
            }
            return@Column
        }

        LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            items(history) { entry ->
                Surface(shape = RoundedCornerShape(20.dp), color = Color.Transparent, shadowElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
                    Row(
                        Modifier.background(RedCard, RoundedCornerShape(20.dp)).padding(20.dp).fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        LabeledValue("Date", entry.drawDateKey, valueColor = Color.White)
                        LabeledValue("3D", entry.last3, valueColor = Color(0xFFFFEB3B), big = true)
                    }
                }
            }
        }
    }
}

@Composable
private fun TabPill(label: String, selected: Boolean, onClick: () -> Unit) {
    TextButton(
        onClick = onClick,
        shape = RoundedCornerShape(50),
        colors = ButtonDefaults.textButtonColors(
            containerColor = if (selected) InkDark else Color.Transparent,
            contentColor = if (selected) YellowTop else InkDark
        ),
        contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp)
    ) {
        Text(label, fontWeight = FontWeight.Bold, fontSize = 14.sp)
    }
}

@Composable
private fun TopBar(
    current: Tab,
    onTabSelected: (Tab) -> Unit,
    overlayBarEnabled: Boolean,
    onToggleOverlayBar: (Boolean) -> Unit
) {
    var showLiveSettings by remember { mutableStateOf(false) }

    Column(
        Modifier.fillMaxWidth()
            .background(Brush.verticalGradient(listOf(YellowTop, GoldDeep)))
            .padding(horizontal = 16.dp, vertical = 10.dp)
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween, modifier = Modifier.fillMaxWidth()) {
            Column {
                Text("Myanmar 2D", fontSize = 22.sp, fontWeight = FontWeight.Bold, color = Color.Black)
                Text("v${BuildConfig.VERSION_NAME}", fontSize = 11.sp, color = Color.DarkGray)
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                TabPill("2D", current == Tab.RESULTS_2D) { onTabSelected(Tab.RESULTS_2D) }
                TabPill("3D", current == Tab.RESULTS_3D) { onTabSelected(Tab.RESULTS_3D) }
                TabPill("Home", current == Tab.HOME) { onTabSelected(Tab.HOME) }

                Box {
                    IconButton(onClick = { showLiveSettings = true }) {
                        Text("\u2699", fontSize = 20.sp) // ⚙ gear
                    }
                    DropdownMenu(expanded = showLiveSettings, onDismissRequest = { showLiveSettings = false }) {
                        DropdownMenuItem(
                            text = { Text("Screen ထိပ် Live Bar (overlay)", fontSize = 13.sp) },
                            onClick = { onToggleOverlayBar(!overlayBarEnabled) },
                            trailingIcon = {
                                Switch(checked = overlayBarEnabled, onCheckedChange = onToggleOverlayBar)
                            }
                        )
                    }
                }
            }
        }
    }
}

private data class CapturedSlot(
    // v1.4.7: nullable — a history-backfilled opening slot (server
    // v1.3.1, source "setlive-history") has no tick (set/value null)
    // and is displayed from its SetLive numbers instead.
    val set: Double?,
    val value: Double?,
    val date: String,
    val capturedAt: String,
    // v1.4.4: the server's own "2d" for this slot. When set (server sync),
    // the server's number is displayed as-is, never recomputed from
    // set/value (the server's variant — e.g. kalock's Internet number —
    // can differ from the local formula). Local captures pass null.
    val twoDOverride: String? = null,
    // v1.4.5: kalock-style opening-slot numbers (server v1.2 / SetLive).
    // modern2d = SetLive modern_* ("--" in the UI until the server's
    // SetLive poll records it). internet2d = SetLive internet_* once
    // source == "setlive" (v1.4.7: or "setlive-history"); null otherwise,
    // so the UI falls back to the slot's own 2d (the tick capture) until
    // the override arrives. Local captures pass null for both. No TW —
    // TW is the Taiwan SET number from a different site; SetLive has no
    // TW field (Po, Dec 1 13:27).
    val modern2d: String? = null,
    val internet2d: String? = null
) {
    val twoD: String get() = twoDOverride
        ?: if (set != null && value != null) calculate2D(set, value) else "--"
    /** What the opening-slot card shows as Modern ("--" when unknown). */
    val modernText: String get() = modern2d ?: "--"
    /** What the opening-slot card shows as Internet (tick 2d until SetLive overrides). */
    val internetText: String get() = internet2d ?: twoD
}

private data class LivePreview(
    val set: Double,
    val value: Double,
    val date: String,
    val time: String
) {
    val twoD: String get() = calculate2D(set, value)
}

// Schedule constants come from MarketSchedule (single source of truth) -
// previously this file kept its own copies that could drift out of sync.
private val MORNING_START_H get() = MarketSchedule.MORNING_START_H
private val MORNING_START_M get() = MarketSchedule.MORNING_START_M
private val MORNING_START_S get() = MarketSchedule.MORNING_START_S
private val SLOT_1_H get() = MarketSchedule.SLOT_1_H
private val SLOT_1_M get() = MarketSchedule.SLOT_1_M
private val SLOT_1_S get() = MarketSchedule.SLOT_1_S
private val REOPEN_H get() = MarketSchedule.REOPEN_H
private val REOPEN_M get() = MarketSchedule.REOPEN_M
private val REOPEN_S get() = MarketSchedule.REOPEN_S
private val SLOT_2_H get() = MarketSchedule.SLOT_2_H
private val SLOT_2_M get() = MarketSchedule.SLOT_2_M
private val SLOT_2_S get() = MarketSchedule.SLOT_2_S
private const val CAPTURE_GRACE_SECONDS = 1800

private fun secondsSinceMidnight(h: Int, m: Int, s: Int) = h * 3600 + m * 60 + s

/**
 * The live number block's blink: a 3.0-second cycle — fully ON for ~2.5 s,
 * GONE for ~0.5 s — with INSTANT transitions, so the whole live number
 * block (big number + SET/Value row) pulses as a single unit.
 * The alpha is hoisted to ONE shared value in HomeScreen and applied to the
 * big number AND the live SET/Value row together (Po's group-blink scope).
 *
 * v1.4.0: driven by a real-time coroutine timer (LaunchedEffect + delay),
 * NOT by rememberInfiniteTransition. The infinite-transition version never
 * visibly animated on Po's phone (Nov 30 video: 38 s in a live window, no
 * dim at all): Compose pins an infinite transition at its target value
 * when the system animator duration scale is 0 ("Animation off"), so the
 * alpha sat at 1f forever. delay() is real time and ignores that setting —
 * the app's own 2 s live-data loop already proves timer loops run fine on
 * his phone. Dim floor is 0.35 (Po's corrected spec: a DIM, never fully
 * gone). This replaces the v1.3.5-era 6.7 s fade keyframes, whose slow
 * breathing is what Po called "like a heartbeat".
 *
 * v1.4.1: kalock-exact — the number VANISHES (alpha 0f) for 0.5 s every
 * 3.0 s, full for 2.5 s in between. Po chose this explicitly on Nov 30
 * 14:08 ("kalock လို လုံးဝ ပျောက်သွားအောင် လုပ်"), overriding his Nov 29
 * rule "a DIM, never fully vanishes". Evidence: his two kalock screenshots
 * 4 s apart (14:06:51 headline "67" full green; 14:06:55 headline + live
 * SET/Value completely gone, blank white; frozen 12:01 card stays) and the
 * 4 fps pixel measurement of kalock v1.6.8 (dim depth ~0, 0.5 s, exact
 * 3.0 s cycle). Our v1.4.0 dim (0.5 s at 0.35 floor) measured exactly
 * on-schedule too (dims at 1.75/4.75/7.75/10.75/13.75/16.75 s), yet Po
 * reads it as a brief flash ("ခဏပဲ ဖလပ်ဆို မှိန်တာ", Po Nov 30 14:04):
 * a dip to pale green is too shallow to register as a deliberate pulse.
 * So the floor goes to 0 — same 3 s cycle, same hard cuts, same timer.
 */
@Composable
private fun rememberPulseAlpha(): Float {
    var alpha by remember { mutableStateOf(1f) }
    LaunchedEffect(Unit) {
        while (true) {
            alpha = 1f
            delay(2500)
            alpha = 0f
            delay(500)
        }
    }
    return alpha
}

private enum class HeadlinePhase { IDLE_BEFORE_START, LIVE, FROZEN_MORNING, FROZEN_EVENING, PENDING_MORNING, PENDING_EVENING }

/** True only during the two live-trading windows: 9:30-12:01 and 14:00-16:30. */
private fun isMarketLiveNow(nowSeconds: Int): Boolean {
    val morningStart = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
    val slot1Target = secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S)
    val reopen = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)
    val slot2Target = secondsSinceMidnight(SLOT_2_H, SLOT_2_M, SLOT_2_S)
    return (nowSeconds in morningStart until slot1Target) || (nowSeconds in reopen until slot2Target)
}

/** What to tell the user while the ticker bar is paused/closed. */
private fun marketReopenLabel(nowSeconds: Int): String {
    val morningStart = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
    val slot1Target = secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S)
    val reopen = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)
    return when {
        nowSeconds < morningStart -> "Reopens 9:30 AM"
        nowSeconds < reopen -> "Reopens 2:00 PM"
        else -> "Reopens 9:30 AM"
    }
}

private fun currentHeadlinePhase(nowSeconds: Int, slot1: CapturedSlot?, slot2: CapturedSlot?): HeadlinePhase {
    val morningStart = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
    val slot1Target = secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S)
    val reopen = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)
    val slot2Target = secondsSinceMidnight(SLOT_2_H, SLOT_2_M, SLOT_2_S)
    return when {
        nowSeconds < morningStart -> HeadlinePhase.IDLE_BEFORE_START
        nowSeconds < slot1Target -> HeadlinePhase.LIVE
        nowSeconds < reopen -> if (slot1 != null) HeadlinePhase.FROZEN_MORNING else HeadlinePhase.PENDING_MORNING
        nowSeconds < slot2Target -> HeadlinePhase.LIVE
        else -> if (slot2 != null) HeadlinePhase.FROZEN_EVENING else HeadlinePhase.PENDING_EVENING
    }
}

@OptIn(ExperimentalMaterialApi::class)
@Composable
private fun HomeScreen(
    livePreviewShared: LivePreview?,
    isRefreshing: Boolean = false,
    onManualRefresh: () -> Unit = {}
) {
    val context = LocalContext.current

    var slot1 by remember { mutableStateOf<CapturedSlot?>(null) }
    var slot2 by remember { mutableStateOf<CapturedSlot?>(null) }
    var slot0930 by remember { mutableStateOf<CapturedSlot?>(null) }
    var slot1400 by remember { mutableStateOf<CapturedSlot?>(null) }
    var lastResetDate by remember { mutableStateOf("") }
    var lastError by remember { mutableStateOf<String?>(null) }

    // v1.4.0 group blink: ONE shared pulse for the whole live number block
    // (big number + SET row + Value row) so they blink as a single unit.
    // A single shared alpha State keeps them perfectly in sync.
    val pulseAlpha = rememberPulseAlpha()


    val dateFmt = remember { SimpleDateFormat("yyyy-MM-dd", Locale.getDefault()) }
    val timeFmt = remember { SimpleDateFormat("HH:mm:ss", Locale.getDefault()) }

    LaunchedEffect(Unit) {
        val today = dateFmt.format(NetworkTime.now().time)
        HistoryStore.getSlot(context, today, HistoryStore.SLOT_1201)?.let {
            slot1 = CapturedSlot(it.set, it.value, today, it.capturedAt)
        }
        HistoryStore.getSlot(context, today, HistoryStore.SLOT_1630)?.let {
            slot2 = CapturedSlot(it.set, it.value, today, it.capturedAt)
        }
        HistoryStore.getSlot(context, today, HistoryStore.SLOT_0930)?.let {
            slot0930 = CapturedSlot(it.set, it.value, today, it.capturedAt)
        }
        HistoryStore.getSlot(context, today, HistoryStore.SLOT_1400)?.let {
            slot1400 = CapturedSlot(it.set, it.value, today, it.capturedAt)
        }
    }

    // v1.4.4: server-slot sync — launch + every 30 s. The server captures
    // on schedule even while the app is closed, so opening the app any time
    // shows the full day: each returned slot sets the matching state AND is
    // persisted (recordSlotForce) so ResultsList2D agrees. The server's own
    // "2d" is passed as twoDOverride and displayed as-is, never recomputed.
    // The 1 s local capture loop below stays unchanged — it only fires when
    // a slot state is null, so it stays quiet while the server is up and is
    // the fallback when the server is down.
    LaunchedEffect(Unit) {
        while (true) {
            try {
                val today = dateFmt.format(NetworkTime.now().time)
                ServerApi.fetchSlots(today)?.forEach { (slotKey, serverSlot) ->
                    // v1.4.7: a history-backfilled slot (server v1.3.1)
                    // has no tick, so there is nothing to persist to the
                    // local tick store — the 30 s server sync keeps the
                    // UI correct. Persist only real tick records.
                    if (serverSlot.set != null && serverSlot.value != null) {
                        HistoryStore.recordSlotForce(
                            context, today, slotKey,
                            serverSlot.set, serverSlot.value, serverSlot.capturedAt
                        )
                    }
                    val slot = CapturedSlot(
                        serverSlot.set, serverSlot.value, today, serverSlot.capturedAt,
                        twoDOverride = serverSlot.twoD,
                        // v1.4.5: Modern + Internet for the opening slots.
                        // Internet is the SetLive value once the server
                        // says source == "setlive" (v1.4.7: or
                        // "setlive-history"); while tick-only it stays
                        // null and the card shows the tick 2d.
                        modern2d = serverSlot.modern2d,
                        internet2d = if (serverSlot.source == "setlive" || serverSlot.source == "setlive-history") serverSlot.setlive2d else null
                    )
                    when (slotKey) {
                        HistoryStore.SLOT_0930 -> slot0930 = slot
                        HistoryStore.SLOT_1201 -> slot1 = slot
                        HistoryStore.SLOT_1400 -> slot1400 = slot
                        HistoryStore.SLOT_1630 -> slot2 = slot
                    }
                }
            } catch (ignored: Exception) {
                // Server down / not deployed yet: local capture loop + alarms cover it.
            }
            delay(30_000)
        }
    }

    LaunchedEffect(Unit) {
        val slot1Target = secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S)
        val slot2Target = secondsSinceMidnight(SLOT_2_H, SLOT_2_M, SLOT_2_S)
        val slot0930Target = secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S)
        val slot1400Target = secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S)

        while (true) {
            val now = NetworkTime.now()
            val today = dateFmt.format(now.time)

            if (today != lastResetDate) {
                lastResetDate = today
                if (HistoryStore.getSlot(context, today, HistoryStore.SLOT_1201) == null) slot1 = null
                if (HistoryStore.getSlot(context, today, HistoryStore.SLOT_1630) == null) slot2 = null
                if (HistoryStore.getSlot(context, today, HistoryStore.SLOT_0930) == null) slot0930 = null
                if (HistoryStore.getSlot(context, today, HistoryStore.SLOT_1400) == null) slot1400 = null
            }

            val nowSeconds = secondsSinceMidnight(
                now.get(Calendar.HOUR_OF_DAY), now.get(Calendar.MINUTE), now.get(Calendar.SECOND)
            )

            if (slot0930 == null && nowSeconds in slot0930Target..(slot0930Target + CAPTURE_GRACE_SECONDS)) {
                // v1.4.2: opening slot — fresh-stamped fetch only, so a
                // transitional / stale print can never be frozen in.
                when (val result = SettradeRepository.fetchLiveSetIndexFresh()) {
                    is SettradeRepository.FetchResult.Success -> {
                        // ဖွင့်ချိန် slot: source page က အရင် session ရဲ့ ပိတ်တန်ဖိုး
                        // အဟောင်းတွေကိုပဲ ပြနေသေးရင် မဖမ်းဘူး — တန်ဖိုးပြောင်းသွားမှ
                        // session အသစ် စပြီမှန်းသိပြီး ဖမ်းမယ် (မဟုတ်ရင် အဟောင်းကို
                        // first-wins နဲ့ သော့ခတ်မိပြီး ဘယ်တော့မှ မမှန်တော့ဘူး)
                        val baseline = HistoryStore.previousSessionFinal(context, today, HistoryStore.SLOT_0930)
                        if (HistoryStore.isNewSessionData(result.data.set, result.data.value, baseline)) {
                            val capturedAt = timeFmt.format(NetworkTime.now().time)
                            val winner = HistoryStore.recordSlotIfAbsent(context, today, HistoryStore.SLOT_0930, result.data.set, result.data.value, capturedAt)
                            slot0930 = CapturedSlot(winner.set, winner.value, today, winner.capturedAt)
                        }
                    }
                    is SettradeRepository.FetchResult.Failure -> lastError = result.reason
                }
            }
            if (slot1400 == null && nowSeconds in slot1400Target..(slot1400Target + CAPTURE_GRACE_SECONDS)) {
                // v1.4.2: opening slot — fresh-stamped fetch only, so a
                // transitional / stale print can never be frozen in.
                when (val result = SettradeRepository.fetchLiveSetIndexFresh()) {
                    is SettradeRepository.FetchResult.Success -> {
                        // အပေါ်က 9:30 slot နည်းတူပဲ — နေ့လယ် session အသစ်စမှ ဖမ်းမယ်
                        val baseline = HistoryStore.previousSessionFinal(context, today, HistoryStore.SLOT_1400)
                        if (HistoryStore.isNewSessionData(result.data.set, result.data.value, baseline)) {
                            val capturedAt = timeFmt.format(NetworkTime.now().time)
                            val winner = HistoryStore.recordSlotIfAbsent(context, today, HistoryStore.SLOT_1400, result.data.set, result.data.value, capturedAt)
                            slot1400 = CapturedSlot(winner.set, winner.value, today, winner.capturedAt)
                        }
                    }
                    is SettradeRepository.FetchResult.Failure -> lastError = result.reason
                }
            }

            if (slot1 == null && nowSeconds in slot1Target..(slot1Target + CAPTURE_GRACE_SECONDS)) {
                when (val result = SettradeRepository.fetchLiveSetIndex()) {
                    is SettradeRepository.FetchResult.Success -> {
                        val capturedAt = timeFmt.format(NetworkTime.now().time)
                        val winner = HistoryStore.recordSlotIfAbsent(context, today, HistoryStore.SLOT_1201, result.data.set, result.data.value, capturedAt)
                        slot1 = CapturedSlot(winner.set, winner.value, today, winner.capturedAt)
                    }
                    is SettradeRepository.FetchResult.Failure -> lastError = result.reason
                }
            }
            if (slot2 == null && nowSeconds in slot2Target..(slot2Target + CAPTURE_GRACE_SECONDS)) {
                when (val result = SettradeRepository.fetchLiveSetIndex()) {
                    is SettradeRepository.FetchResult.Success -> {
                        val capturedAt = timeFmt.format(NetworkTime.now().time)
                        val winner = HistoryStore.recordSlotIfAbsent(context, today, HistoryStore.SLOT_1630, result.data.set, result.data.value, capturedAt)
                        slot2 = CapturedSlot(winner.set, winner.value, today, winner.capturedAt)
                    }
                    is SettradeRepository.FetchResult.Failure -> lastError = result.reason
                }
            }

            delay(1000)
        }
    }

    val pullRefreshState = rememberPullRefreshState(
        refreshing = isRefreshing,
        onRefresh = onManualRefresh
    )

    Box(Modifier.fillMaxSize().pullRefresh(pullRefreshState)) {
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
        Spacer(Modifier.height(8.dp))

        val nowCalForPhase = NetworkTime.now()
        val nowSecondsForPhase = secondsSinceMidnight(
            nowCalForPhase.get(Calendar.HOUR_OF_DAY),
            nowCalForPhase.get(Calendar.MINUTE),
            nowCalForPhase.get(Calendar.SECOND)
        )
        // v1.4.3: headline is thick + big (150sp Black) like kalock — Po, 2026-11-30.
        val phase = currentHeadlinePhase(nowSecondsForPhase, slot1, slot2)

        when (phase) {
            HeadlinePhase.IDLE_BEFORE_START -> {
                Text(
                    text = "--",
                    fontSize = 150.sp,
                    fontWeight = FontWeight.Black,
                    color = Color.LightGray
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "Starts at 9:00 AM",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
            }
            HeadlinePhase.FROZEN_MORNING -> {
                Text(
                    text = slot1!!.twoD,
                    fontSize = 150.sp,
                    fontWeight = FontWeight.Black,
                    color = GoldGreen
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    // Po's display rule (2026-10-21): show the OFFICIAL slot
                    // minute like kalock does, not the internal capture
                    // second (the +5 s capture itself is deliberate and
                    // stays - only this label changes).
                    "Confirmed 12:01 PM \u2022 ${slot1!!.date} 12:01",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Reopens live at 2:00 PM",
                    fontSize = 12.sp,
                    color = Color.Gray
                )
            }
            HeadlinePhase.FROZEN_EVENING -> {
                Text(
                    text = slot2!!.twoD,
                    fontSize = 150.sp,
                    fontWeight = FontWeight.Black,
                    color = GoldGreen
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "Confirmed 4:30 PM \u2022 ${slot2!!.date} 16:30",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
            }
            HeadlinePhase.PENDING_MORNING -> {
                Text(
                    text = "--",
                    fontSize = 150.sp,
                    fontWeight = FontWeight.Black,
                    color = Color.LightGray
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "12:01 PM ရလဒ်ကို ခဏစောင့်ပါ",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
                Spacer(Modifier.height(4.dp))
                Text(
                    "Reopens live at 2:00 PM",
                    fontSize = 12.sp,
                    color = Color.Gray
                )
            }
            HeadlinePhase.PENDING_EVENING -> {
                Text(
                    text = "--",
                    fontSize = 150.sp,
                    fontWeight = FontWeight.Black,
                    color = Color.LightGray
                )
                Spacer(Modifier.height(8.dp))
                Text(
                    "4:30 PM ရလဒ်ကို ခဏစောင့်ပါ",
                    fontSize = 14.sp,
                    color = Color.DarkGray
                )
            }
            HeadlinePhase.LIVE -> {
                if (livePreviewShared != null) {
                    Text(
                        text = livePreviewShared.twoD,
                        fontSize = 150.sp,
                        fontWeight = FontWeight.Black,
                        color = GoldGreen,
                        modifier = Modifier.alpha(pulseAlpha)
                    )
                    Spacer(Modifier.height(8.dp))
                    Text(
                        "Live \u2022 ${livePreviewShared.date} ${livePreviewShared.time}",
                        fontSize = 14.sp,
                        color = Color.DarkGray
                    )
                } else {
                    CircularProgressIndicator(color = GoldGreen)
                    Spacer(Modifier.height(8.dp))
                    Text("Fetching live SET Index...", fontSize = 14.sp, color = Color.DarkGray)
                }
            }
        }

        lastError?.let {
            Spacer(Modifier.height(4.dp))
            Text(
                "Last fetch issue: $it",
                fontSize = 11.sp,
                color = InkDark,
                modifier = Modifier.padding(horizontal = 8.dp)
            )
        }

        Spacer(Modifier.height(16.dp))

        SlotCard(
            label = "12:01 PM",
            slot = slot1,
            live = livePreviewShared,
            liveWindowActive = nowSecondsForPhase >= secondsSinceMidnight(MORNING_START_H, MORNING_START_M, MORNING_START_S) &&
                nowSecondsForPhase < secondsSinceMidnight(SLOT_1_H, SLOT_1_M, SLOT_1_S),
            pulseAlpha = pulseAlpha
        )
        Spacer(Modifier.height(16.dp))
        SlotCard(
            label = "4:30 PM",
            slot = slot2,
            live = livePreviewShared,
            liveWindowActive = nowSecondsForPhase >= secondsSinceMidnight(REOPEN_H, REOPEN_M, REOPEN_S) &&
                nowSecondsForPhase < secondsSinceMidnight(SLOT_2_H, SLOT_2_M, SLOT_2_S),
            pulseAlpha = pulseAlpha
        )
        Spacer(Modifier.height(16.dp))
        SlotCard(
            label = "9:30 AM",
            slot = slot0930,
            live = null,
            liveWindowActive = false,
            compact = true
        )
        Spacer(Modifier.height(16.dp))
        SlotCard(
            label = "2:00 PM",
            slot = slot1400,
            live = null,
            liveWindowActive = false,
            compact = true
        )
        }

        PullRefreshIndicator(
            refreshing = isRefreshing,
            state = pullRefreshState,
            modifier = Modifier.align(Alignment.TopCenter)
        )
    }
}

@Composable
private fun SlotCard(
    label: String,
    slot: CapturedSlot?,
    live: LivePreview?,
    liveWindowActive: Boolean,
    compact: Boolean = false,
    pulseAlpha: Float = 1f
) {
    Surface(shape = RoundedCornerShape(20.dp), color = Color.Transparent, shadowElevation = 6.dp, modifier = Modifier.fillMaxWidth()) {
        Column(
            Modifier.background(RedCard, RoundedCornerShape(20.dp)).padding(20.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Text(label, fontSize = 26.sp, fontWeight = FontWeight.Bold, color = Color.White)
            Spacer(Modifier.height(4.dp))
            Spacer(Modifier.height(8.dp))

            val twoDText = slot?.twoD ?: "--"

            if (compact) {
                // v1.4.5: opening slots show Modern + Internet kalock-style
                // (no TW — TW is the Taiwan SET number, a different site;
                // Po left it out). Modern is "--" until the server's
                // SetLive poll records it; Internet is the tick capture
                // until SetLive overrides it. No capture yet: "--" / "--".
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceEvenly) {
                    LabeledValue("Modern", slot?.modernText ?: "--", valueColor = Color(0xFFFFEB3B), big = true)
                    LabeledValue("Internet", slot?.internetText ?: "--", valueColor = Color(0xFFFFEB3B), big = true)
                }
            } else {
                val useLive = liveWindowActive && slot == null
                // v1.3.9 group blink: the live SET/Value/2D row shares the
                // headline's pulse so the whole number block blinks as one unit.
                val rowModifier = if (useLive) {
                    Modifier.fillMaxWidth().alpha(pulseAlpha)
                } else {
                    Modifier.fillMaxWidth()
                }

                Row(rowModifier, horizontalArrangement = Arrangement.SpaceBetween) {
                    val setText = slot?.set?.let { "%.2f".format(it) } ?: (if (useLive) live?.let { "%.2f".format(it.set) } else null) ?: "--"
                    val valueText = slot?.value?.let { "%,.2f".format(it) } ?: (if (useLive) live?.let { "%,.2f".format(it.value) } else null) ?: "--"
                    LabeledValue("SET", setText)
                    LabeledValue("Value", valueText)
                    LabeledValue("2D", twoDText, valueColor = Color(0xFFFFEB3B), big = true)
                }
            }
        }
    }
}

@Composable
private fun ResultsList2D() {
    val context = LocalContext.current
    val dates = remember { HistoryStore.getAllDates(context) }

    if (dates.isEmpty()) {
        Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Spacer(Modifier.height(40.dp))
            Text(
                "No confirmed results yet. Once the app captures 12:01 PM or 4:30 PM, they'll show up here.",
                fontSize = 14.sp,
                color = Color.DarkGray
            )
        }
        return
    }

    LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        items(dates) { date ->
            Column {
                DatePill(text = date)
                Spacer(Modifier.height(12.dp))
                HistoryStore.getSlot(context, date, HistoryStore.SLOT_1201)?.let { slot ->
                    ResultCard(TwoDResult(time = "12:01 PM", set = slot.set, value = slot.value, date = date))
                    Spacer(Modifier.height(12.dp))
                }
                HistoryStore.getSlot(context, date, HistoryStore.SLOT_1630)?.let { slot ->
                    ResultCard(TwoDResult(time = "4:30 PM", set = slot.set, value = slot.value, date = date))
                }
            }
        }
    }
}

@Composable
private fun ResultsList3D() {
    LazyColumn(contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
        items(SampleData.threeDHistory) { result ->
            ThreeDCard(result)
        }
    }
}

@Composable
private fun DatePill(text: String) {
    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
        Surface(shape = RoundedCornerShape(50), color = InkDark) {
            Text(text, color = YellowTop, fontWeight = FontWeight.Bold, modifier = Modifier.padding(horizontal = 24.dp, vertical = 10.dp))
        }
    }
}

@Composable
private fun ResultCard(result: TwoDResult) {
    Surface(shape = RoundedCornerShape(20.dp), color = Color.Transparent, shadowElevation = 6.dp, modifier = Modifier.fillMaxWidth()) {
        Column(
            Modifier.background(RedCard, RoundedCornerShape(20.dp)).padding(20.dp),
            horizontalAlignment = Alignment.CenterHorizontally
        ) {
            Text(result.time, fontSize = 26.sp, fontWeight = FontWeight.Bold, color = Color.White)
            Spacer(Modifier.height(12.dp))
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                LabeledValue("SET", "%.2f".format(result.set))
                LabeledValue("Value", "%,.2f".format(result.value))
                LabeledValue("2D", result.twoD, valueColor = Color(0xFFFFEB3B), big = true)
            }
        }
    }
}

@Composable
private fun ThreeDCard(result: ThreeDResult) {
    Surface(shape = RoundedCornerShape(20.dp), color = Color.Transparent, shadowElevation = 4.dp, modifier = Modifier.fillMaxWidth()) {
        Row(
            Modifier.background(RedCard, RoundedCornerShape(20.dp)).padding(20.dp).fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            LabeledValue("Date", result.date, valueColor = Color.White)
            LabeledValue("3D", result.threeD, valueColor = Color(0xFFFFEB3B), big = true)
        }
    }
}

@Composable
private fun LabeledValue(label: String, value: String, valueColor: Color = Color.White, big: Boolean = false, modifier: Modifier = Modifier) {
    Column(modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(label, fontSize = 13.sp, color = Color.White.copy(alpha = 0.75f))
        Spacer(Modifier.height(4.dp))
        Text(
            value,
            fontSize = if (big) 30.sp else 20.sp,
            fontWeight = FontWeight.Bold,
            color = valueColor
        )
    }
}
