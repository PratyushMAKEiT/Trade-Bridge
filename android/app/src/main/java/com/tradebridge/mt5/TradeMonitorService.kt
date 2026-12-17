package com.tradebridge.mt5

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Color
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.view.View
import android.widget.RemoteViews
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.Locale
import java.util.concurrent.Executors

class TradeMonitorService : Service() {

    companion object {
        const val CHANNEL_ONGOING = "trade_live_ongoing_v2"
        const val CHANNEL_PRICE_ALERT = "price_alerts_ring_v2"
        const val CHANNEL_TRADE_EVENTS = "trade_events_alerts_v2"

        const val NOTIF_ID_ONGOING = 1001
        const val NOTIF_ID_PRICE_ALERT = 2001

        const val ACTION_START = "com.tradebridge.mt5.ACTION_START_MONITOR"
        const val ACTION_STOP = "com.tradebridge.mt5.ACTION_STOP_MONITOR"
        const val ACTION_DISMISS_RING = "com.tradebridge.mt5.ACTION_DISMISS_RING"
        const val ACTION_UPDATE_PREFS = "com.tradebridge.mt5.ACTION_UPDATE_PREFS"

        const val BROADCAST_PRICE_ALERT = "com.tradebridge.mt5.BROADCAST_PRICE_ALERT"
        const val BROADCAST_DISMISS_ALERT = "com.tradebridge.mt5.BROADCAST_DISMISS_ALERT"

        const val EXTRA_BASE_URL = "base_url"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_EVENT_ID = "event_id"

        @Volatile
        var isForegroundUiVisible: Boolean = false

        fun start(context: Context, baseUrl: String, token: String) {
            val intent = Intent(context, TradeMonitorService::class.java).apply {
                action = ACTION_START
                putExtra(EXTRA_BASE_URL, baseUrl)
                putExtra(EXTRA_TOKEN, token)
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(intent)
            } else {
                context.startService(intent)
            }
        }
    }

    private lateinit var nm: NotificationManager
    private lateinit var soundEngine: SoundEngine
    private val mainHandler = Handler(Looper.getMainLooper())
    private val ioExecutor = Executors.newSingleThreadExecutor()

    private var baseUrl: String = ""
    private var token: String = ""
    private var ws: WebSocket? = null
    private var running = false
    private var explicitlyStopped = false
    private var lastNotifUpdateMs = 0L

    private var baselineLoaded = false
    private var lastTrailId = 0
    private var lastAlertEventId = 0
    private var activeRingingEventId = 0
    private var prevConnected = false
    private val prevPositions = HashMap<Long, Pair<Double, Double>>()

    override fun onCreate() {
        super.onCreate()
        nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        soundEngine = SoundEngine.shared(applicationContext)
        createChannels()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val prefs = getSharedPreferences(MainActivity.PREFS_NAME, Context.MODE_PRIVATE)
        when (intent?.action) {
            ACTION_STOP -> {
                explicitlyStopped = true
                running = false
                soundEngine.stopAlertRing()
                AlertOverlayController.dismissSystemOverlay(this)
                closeSocket()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
                return START_NOT_STICKY
            }
            ACTION_DISMISS_RING -> {
                val evId = intent.getIntExtra(EXTRA_EVENT_ID, 0)
                dismissAlertAndStopRing(evId)
                return START_STICKY
            }
            ACTION_UPDATE_PREFS -> {
                val liveBar = prefs.getBoolean(MainActivity.KEY_LIVE_BAR, true)
                if (!liveBar) {
                    explicitlyStopped = true
                    running = false
                    closeSocket()
                    stopForeground(STOP_FOREGROUND_REMOVE)
                    stopSelf()
                }
                return START_STICKY
            }
            else -> {
                explicitlyStopped = false
                val url = intent?.getStringExtra(EXTRA_BASE_URL)
                    ?: prefs.getString(MainActivity.KEY_ACTIVE_BASE_URL, "")
                    ?: ""
                val tok = intent?.getStringExtra(EXTRA_TOKEN)
                    ?: prefs.getString(MainActivity.KEY_TOKEN, "")
                    ?: ""
                if (url.isNotBlank() && tok.isNotBlank()) {
                    val changed = (url != baseUrl || tok != token)
                    baseUrl = url
                    token = tok
                    prefs.edit().putString(MainActivity.KEY_ACTIVE_BASE_URL, baseUrl).apply()
                    startForegroundNow()
                    if (!running || changed) {
                        running = true
                        baselineLoaded = false
                        connectWebSocket()
                    }
                } else {
                    stopSelf()
                }
            }
        }
        return START_STICKY
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        super.onTaskRemoved(rootIntent)
        if (!explicitlyStopped && running && baseUrl.isNotBlank() && token.isNotBlank()) {
            // Schedule Doze-safe service revival if swiped away from Recents
            try {
                val restartIntent = Intent(applicationContext, MonitorRestartReceiver::class.java)
                val pi = PendingIntent.getBroadcast(
                    applicationContext,
                    7001,
                    restartIntent,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )
                val am = getSystemService(Context.ALARM_SERVICE) as AlarmManager
                am.setAndAllowWhileIdle(
                    AlarmManager.ELAPSED_REALTIME_WAKEUP,
                    SystemClock.elapsedRealtime() + 600L,
                    pi
                )
            } catch (_: Exception) {
            }
        }
    }

    override fun onDestroy() {
        running = false
        soundEngine.stopAlertRing()
        AlertOverlayController.dismissSystemOverlay(this)
        closeSocket()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun stopRingLocally(evId: Int) {
        soundEngine.stopAlertRing()
        AlertOverlayController.dismissSystemOverlay(this)
        if (evId > 0) {
            nm.cancel(NOTIF_ID_PRICE_ALERT + (evId % 50))
        } else {
            for (i in 0 until 50) nm.cancel(NOTIF_ID_PRICE_ALERT + i)
        }
        sendBroadcast(Intent(BROADCAST_DISMISS_ALERT).apply {
            setPackage(packageName)
            putExtra(EXTRA_EVENT_ID, evId)
        })
        if (evId <= 0 || evId == activeRingingEventId) {
            activeRingingEventId = 0
        }
    }

    private fun dismissAlertAndStopRing(evId: Int) {
        stopRingLocally(evId)
        if (baseUrl.isNotBlank() && token.isNotBlank()) {
            ioExecutor.execute { PcWakeClient.acknowledgeAlert(baseUrl, token, evId) }
        }
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val ongoing = NotificationChannel(
            CHANNEL_ONGOING,
            if (BuildConfig.ALERTS_ONLY) "Live Price Alerts Panel" else "Live Running Trades Panel",
            NotificationManager.IMPORTANCE_LOW
        ).apply {
            description = if (BuildConfig.ALERTS_ONLY) {
                "Displays live watched instruments and active price alerts in Samsung notification shade"
            } else {
                "Displays live floating profit, account summary, and open positions in Samsung notification shade"
            }
            setShowBadge(false)
            enableVibration(false)
            setSound(null, null)
        }

        val priceAlert = NotificationChannel(
            CHANNEL_PRICE_ALERT,
            "Price Alerts (High-Priority Popup)",
            NotificationManager.IMPORTANCE_HIGH
        ).apply {
            description = "Heads-up popup and alarm notification when a symbol reaches target price"
            enableVibration(true)
            vibrationPattern = longArrayOf(0, 400, 180, 400, 180, 450)
            lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            setSound(null, null) // SoundEngine handles loud USAGE_ALARM system sound even in Silent mode
        }

        val tradeEv = NotificationChannel(
            CHANNEL_TRADE_EVENTS,
            "Trade & Trailing SL Updates",
            NotificationManager.IMPORTANCE_DEFAULT
        ).apply {
            description = "Trade open/close, Breakeven lock, and Smart Trailing SL sound alerts"
            setSound(null, null)
        }

        nm.createNotificationChannel(ongoing)
        nm.createNotificationChannel(priceAlert)
        nm.createNotificationChannel(tradeEv)
    }

    private fun startForegroundNow() {
        val compact = RemoteViews(packageName, R.layout.notif_trade_compact).apply {
            setTextViewText(R.id.nc_title, if (BuildConfig.ALERTS_ONLY) "Trade Alerts Monitor" else "MT5 Live Monitor")
            setTextViewText(R.id.nc_sub, "Connecting to PC stream...")
            setTextViewText(R.id.nc_pnl, "—")
        }
        val big = RemoteViews(packageName, R.layout.notif_trade_big).apply {
            setTextViewText(R.id.nb_header, if (BuildConfig.ALERTS_ONLY) "Trade Alerts Connecting..." else "MT5 Connecting...")
            setTextViewText(R.id.nb_account, "Waiting for live snapshot")
            setTextViewText(R.id.nb_float, "—")
            setTextViewText(R.id.nb_today, if (BuildConfig.ALERTS_ONLY) "Sync Ready" else "Today $0.00")
            setTextViewText(R.id.nb_footer, if (BuildConfig.ALERTS_ONLY) "Trade Alerts Monitor Active" else "Trade Bridge Monitor Active")
        }
        val initial = buildCustomOngoingNotification(
            if (BuildConfig.ALERTS_ONLY) "Trade Alerts Connecting" else "Trade Bridge Connecting",
            compact,
            big,
            false
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(
                NOTIF_ID_ONGOING,
                initial,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(NOTIF_ID_ONGOING, initial)
        }
    }

    private fun closeSocket() {
        try {
            ws?.close(1000, "Service stopped")
        } catch (_: Exception) {
        }
        ws = null
    }

    private fun connectWebSocket() {
        closeSocket()
        if (!running || baseUrl.isBlank() || token.isBlank()) return

        val wsUrl = baseUrl
            .replaceFirst("https://", "wss://")
            .replaceFirst("http://", "ws://")
            .trimEnd('/') + "/ws/stream?token=${android.net.Uri.encode(token)}"

        val req = Request.Builder().url(wsUrl).build()
        ws = PcWakeClient.sharedWsClient.newWebSocket(req, object : WebSocketListener() {
            override fun onMessage(webSocket: WebSocket, text: String) {
                try {
                    handleSnapshot(JSONObject(text))
                } catch (_: Exception) {
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                scheduleReconnect()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (code == 4401) {
                    running = false
                    stopSelf()
                } else {
                    scheduleReconnect()
                }
            }
        })
    }

    private val reconnectRunnable = Runnable {
        if (running) connectWebSocket()
    }

    private fun scheduleReconnect() {
        if (!running) return
        mainHandler.removeCallbacks(reconnectRunnable)
        mainHandler.postDelayed(reconnectRunnable, 2500L)
    }

    private fun wakeScreenBriefly() {
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            @Suppress("DEPRECATION")
            val wl = pm.newWakeLock(
                PowerManager.FULL_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP or PowerManager.ON_AFTER_RELEASE,
                "tradebridge:alert_wake"
            )
            wl.acquire(4500L)
        } catch (_: Exception) {
        }
    }

    private fun handleSnapshot(snap: JSONObject) {
        val prefs = getSharedPreferences(MainActivity.PREFS_NAME, Context.MODE_PRIVATE)
        val liveBarOn = prefs.getBoolean(MainActivity.KEY_LIVE_BAR, true)
        val alertRingOn = prefs.getBoolean(MainActivity.KEY_ALERT_RING, true)
        val alertPopupOn = prefs.getBoolean(MainActivity.KEY_ALERT_POPUP, true)
        val tradeSoundOn = prefs.getBoolean(MainActivity.KEY_TRADE_SOUND, true)

        val acc = snap.optJSONObject("account") ?: return
        val connected = acc.optBoolean("connected", false)
        val login = acc.optLong("login", 0L)
        val server = acc.optString("server", "")
        val isCent = acc.optBoolean("is_cent_account", false)
        val dispCur = acc.optString("display_currency", "USD")
        val curSym = when (dispCur.uppercase(Locale.US)) {
            "EUR", "EURC" -> "€"
            "GBP", "GBPC" -> "£"
            else -> "$"
        }
        val balance = acc.optDouble("balance", 0.0)
        val equity = acc.optDouble("equity", 0.0)
        val freeMargin = acc.optDouble("margin_free", 0.0)
        val floating = acc.optDouble("floating_profit", 0.0)
        val todayPl = acc.optDouble("today_realized_profit", 0.0)

        val positions = snap.optJSONArray("positions")
        val posCount = positions?.length() ?: 0

        val trailEvents = snap.optJSONArray("trail_events")
        var maxTrailId = 0
        if (trailEvents != null) {
            for (i in 0 until trailEvents.length()) {
                maxTrailId = maxOf(maxTrailId, trailEvents.getJSONObject(i).optInt("id", 0))
            }
        }

        val alertEvents = snap.optJSONArray("alert_events")
        var maxAlertEvId = 0
        if (alertEvents != null) {
            for (i in 0 until alertEvents.length()) {
                maxAlertEvId = maxOf(maxAlertEvId, alertEvents.getJSONObject(i).optInt("id", 0))
            }
        }

        if (!baselineLoaded) {
            baselineLoaded = true
            lastTrailId = maxTrailId
            lastAlertEventId = maxAlertEvId
            prevConnected = connected
            prevPositions.clear()
            if (positions != null) {
                for (i in 0 until positions.length()) {
                    val p = positions.getJSONObject(i)
                    prevPositions[p.optLong("ticket")] = p.optDouble("sl", 0.0) to p.optDouble("net_profit", 0.0)
                }
            }
        } else {
            // 1. Price Alerts — fires modern System Overlay Popup + Loud Alarm Ring + Heads-Up Notification,
            // AND auto-silences across all apps when acknowledged remotely.
            if (alertEvents != null) {
                if (activeRingingEventId > 0) {
                    for (i in 0 until alertEvents.length()) {
                        val ev = alertEvents.getJSONObject(i)
                        if (ev.optInt("id", 0) == activeRingingEventId && ev.optBoolean("acknowledged", false)) {
                            stopRingLocally(activeRingingEventId)
                            break
                        }
                    }
                }
                for (i in alertEvents.length() - 1 downTo 0) {
                    val ev = alertEvents.getJSONObject(i)
                    val evId = ev.optInt("id", 0)
                    val acked = ev.optBoolean("acknowledged", false)
                    if (!acked && evId > lastAlertEventId) {
                        val sym = ev.optString("symbol", "")
                        val cond = ev.optString("condition", "above")
                        val target = ev.optDouble("target_price", 0.0)
                        val trigger = ev.optDouble("trigger_price", 0.0)
                        val note = ev.optString("note", "")

                        activeRingingEventId = evId
                        wakeScreenBriefly()
                        if (alertRingOn) {
                            soundEngine.startAlertRing()
                        }
                        if (alertPopupOn) {
                            val showedOverlay = AlertOverlayController.showSystemOverlay(
                                context = applicationContext,
                                eventId = evId,
                                symbol = sym,
                                condition = cond,
                                target = target,
                                trigger = trigger,
                                note = note,
                                onDismissAction = { id -> dismissAlertAndStopRing(id) }
                            )
                            showPriceAlertNotification(evId, sym, cond, target, trigger, note)
                            if (!showedOverlay && isForegroundUiVisible) {
                                sendBroadcast(Intent(BROADCAST_PRICE_ALERT).apply {
                                    setPackage(packageName)
                                    putExtra(EXTRA_EVENT_ID, evId)
                                    putExtra("symbol", sym)
                                    putExtra("condition", cond)
                                    putExtra("target_price", target)
                                    putExtra("trigger_price", trigger)
                                    putExtra("note", note)
                                })
                            }
                        }
                    }
                }
                lastAlertEventId = maxOf(lastAlertEventId, maxAlertEvId)
            }

            // 2. Background Trade Event Sound Cues (Trade Bridge flavor only)
            if (!isForegroundUiVisible && tradeSoundOn) {
                if (connected && !prevConnected) {
                    soundEngine.play("connected")
                }
                if (!BuildConfig.ALERTS_ONLY) {
                    var firedTrail = false
                    if (trailEvents != null && maxTrailId > lastTrailId) {
                        val newest = trailEvents.getJSONObject(0)
                        val phase = newest.optString("phase", "")
                        soundEngine.play(if (phase == "BREAKEVEN") "breakeven_locked" else "trailing_step")
                        firedTrail = true
                    }
                    if (!firedTrail && positions != null) {
                        val curIds = HashSet<Long>()
                        var played = false
                        for (i in 0 until positions.length()) {
                            val p = positions.getJSONObject(i)
                            val ticket = p.optLong("ticket")
                            curIds.add(ticket)
                            if (prevPositions[ticket] == null) {
                                soundEngine.play("order_placed")
                                played = true
                                break
                            }
                        }
                        if (!played) {
                            for ((t, prevPair) in prevPositions) {
                                if (!curIds.contains(t)) {
                                    soundEngine.play(if (prevPair.second >= 0.0) "profit_close" else "loss_close")
                                    break
                                }
                            }
                        }
                    }
                }
            }

            lastTrailId = maxOf(lastTrailId, maxTrailId)
            prevConnected = connected
            prevPositions.clear()
            if (positions != null) {
                for (i in 0 until positions.length()) {
                    val p = positions.getJSONObject(i)
                    prevPositions[p.optLong("ticket")] = p.optDouble("sl", 0.0) to p.optDouble("net_profit", 0.0)
                }
            }
        }

        // 3. Optimized Samsung Big Notification Card (Alerts Monitor OR Running Trades)
        val nowMs = System.currentTimeMillis()
        if (liveBarOn && (nowMs - lastNotifUpdateMs >= 850L)) {
            lastNotifUpdateMs = nowMs
            if (BuildConfig.ALERTS_ONLY) {
                renderAlertsOngoingNotification(snap, connected, server, alertRingOn, alertPopupOn)
                return
            }
            val floatSign = if (floating > 0) "+" else if (floating < 0) "-" else ""
            val todaySign = if (todayPl > 0) "+" else if (todayPl < 0) "-" else ""
            val floatText = String.format(Locale.US, "%s%s%.2f", floatSign, curSym, kotlin.math.abs(floating))
            val todayText = String.format(Locale.US, "Today %s%s%.2f", todaySign, curSym, kotlin.math.abs(todayPl))
            val pnlColor = Color.parseColor(
                if (floating > 0) "#34d399" else if (floating < 0) "#f87171" else "#e2e8f0"
            )

            val centTag = if (isCent) " [CENT]" else ""
            val compactTitle = if (posCount > 0) "MT5$centTag • $posCount Open" else "MT5 #$login$centTag • Ready"
            val compactSub = String.format(Locale.US, "Eq %s%.2f • Free %s%.2f • %s", curSym, equity, curSym, freeMargin, todayText)

            val compactRv = RemoteViews(packageName, R.layout.notif_trade_compact).apply {
                setTextViewText(R.id.nc_title, compactTitle)
                setTextViewText(R.id.nc_sub, compactSub)
                setTextViewText(R.id.nc_pnl, floatText)
                setTextColor(R.id.nc_pnl, pnlColor)
            }

            val bigHeader = if (posCount > 0) "MT5 #$login$centTag • $posCount Open Position(s)" else "MT5 #$login$centTag • Standby"
            val bigAccount = String.format(
                Locale.US,
                "Bal %s%.2f  •  Eq %s%.2f  •  Free %s%.2f",
                curSym,
                balance,
                curSym,
                equity,
                curSym,
                freeMargin
            )

            val bigRv = RemoteViews(packageName, R.layout.notif_trade_big).apply {
                setTextViewText(R.id.nb_header, bigHeader)
                setTextViewText(R.id.nb_account, bigAccount)
                setTextViewText(R.id.nb_float, floatText)
                setTextColor(R.id.nb_float, pnlColor)
                setTextViewText(R.id.nb_today, todayText)

                data class DetailRowIds(val row: Int, val left: Int, val right: Int, val sub: Int?)
                val rowIds = arrayOf(
                    DetailRowIds(R.id.nb_row_1, R.id.nb_row_1_left, R.id.nb_row_1_right, R.id.nb_row_1_sub),
                    DetailRowIds(R.id.nb_row_2, R.id.nb_row_2_left, R.id.nb_row_2_right, R.id.nb_row_2_sub),
                    DetailRowIds(R.id.nb_row_3, R.id.nb_row_3_left, R.id.nb_row_3_right, R.id.nb_row_3_sub),
                    DetailRowIds(R.id.nb_row_4, R.id.nb_row_4_left, R.id.nb_row_4_right, null)
                )

                if (positions != null && posCount > 0) {
                    for (idx in rowIds.indices) {
                        val ids = rowIds[idx]
                        if (idx < posCount) {
                            val p = positions.getJSONObject(idx)
                            val sym = p.optString("symbol", "")
                            val side = p.optString("side", "buy").uppercase(Locale.US)
                            val vol = p.optDouble("volume", 0.0)
                            val entry = p.optDouble("open_price", 0.0)
                            val cur = p.optDouble("current_price", 0.0)
                            val sl = p.optDouble("sl", 0.0)
                            val tp = p.optDouble("tp", 0.0)
                            val net = p.optDouble("net_profit", 0.0)
                            val rMult = p.optDouble("r_multiple", 0.0)
                            val trail = p.optJSONObject("trailing")
                            val phase = if (trail?.optBoolean("enabled") == true) {
                                trail.optString("phase", "ON")
                            } else {
                                "OFF"
                            }
                            val pSign = if (net >= 0) "+" else "-"
                            val slStr = if (sl > 0.0) String.format(Locale.US, "%.2f", sl) else "--"
                            val tpStr = if (tp > 0.0) String.format(Locale.US, "%.2f", tp) else "--"

                            val volStr = String.format(Locale.US, "%.4f", vol)
                                .trimEnd('0')
                                .trimEnd('.')
                                .let { if (!it.contains('.')) "$it.00" else if (it.substringAfter('.').length == 1) "${it}0" else it }
                            val rightStr = String.format(
                                Locale.US,
                                "%s%s%.2f (%+.1fR)",
                                pSign,
                                curSym,
                                kotlin.math.abs(net),
                                rMult
                            )
                            setViewVisibility(ids.row, View.VISIBLE)
                            if (ids.sub != null) {
                                val titleLeft = "$side $volStr $sym"
                                val subLine = String.format(
                                    Locale.US,
                                    "%.2f → %.2f  •  SL %s  •  TP %s  [%s]",
                                    entry,
                                    cur,
                                    slStr,
                                    tpStr,
                                    phase
                                )
                                setTextViewText(ids.left, titleLeft)
                                setTextViewText(ids.sub, subLine)
                                setViewVisibility(ids.sub, View.VISIBLE)
                            } else {
                                val compactLine = String.format(
                                    Locale.US,
                                    "%s %s %s • %.2f→%.2f • SL %s [%s]",
                                    side,
                                    volStr,
                                    sym,
                                    entry,
                                    cur,
                                    slStr,
                                    phase
                                )
                                setTextViewText(ids.left, compactLine)
                            }
                            setTextViewText(ids.right, rightStr)
                            setTextColor(ids.right, Color.parseColor(if (net >= 0) "#34d399" else "#f87171"))
                        } else {
                            setViewVisibility(ids.row, View.GONE)
                        }
                    }
                } else {
                    setViewVisibility(rowIds[0].row, View.VISIBLE)
                    setTextViewText(rowIds[0].left, "No running trades • Ready for quick execution")
                    setTextViewText(rowIds[0].right, "$0.00")
                    setTextColor(rowIds[0].right, Color.parseColor("#94a3b8"))
                    rowIds[0].sub?.let { setViewVisibility(it, View.GONE) }
                    for (idx in 1 until rowIds.size) {
                        setViewVisibility(rowIds[idx].row, View.GONE)
                    }
                }

                val alerts = snap.optJSONArray("alerts")
                var activeAlerts = 0
                if (alerts != null) {
                    for (i in 0 until alerts.length()) {
                        if (alerts.getJSONObject(i).optBoolean("enabled")) activeAlerts++
                    }
                }
                val extra = if (posCount > 4) " (+${posCount - 4} more)" else ""
                val statusWord = if (connected) server else "MT5 Offline"
                setTextViewText(
                    R.id.nb_footer,
                    "$statusWord • Active Alerts: $activeAlerts$extra"
                )
            }

            val statusBarSummary = if (posCount > 0) {
                "$floatText • $posCount Open"
            } else {
                String.format(Locale.US, "MT5 Live • Eq $%.2f", equity)
            }
            val notif = buildCustomOngoingNotification(
                statusBarSummary,
                compactRv,
                bigRv,
                soundEngine.isRinging()
            )
            nm.notify(NOTIF_ID_ONGOING, notif)
        }
    }

    private fun buildCustomOngoingNotification(
        statusBarText: String,
        compactRv: RemoteViews,
        bigRv: RemoteViews,
        isRinging: Boolean
    ): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, TradeMonitorService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val dismissRingIntent = PendingIntent.getService(
            this,
            2,
            Intent(this, TradeMonitorService::class.java).apply { action = ACTION_DISMISS_RING },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        return Notification.Builder(this, CHANNEL_ONGOING)
            .setSmallIcon(R.drawable.ic_notif_trade)
            .setColor(Color.parseColor(if (BuildConfig.ALERTS_ONLY) "#f59e0b" else "#10b981"))
            .setContentTitle(statusBarText)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setShowWhen(false)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setStyle(Notification.DecoratedCustomViewStyle())
            .setCustomContentView(compactRv)
            .setCustomBigContentView(bigRv)
            .addAction(Notification.Action.Builder(null, if (BuildConfig.ALERTS_ONLY) "Open Alerts" else "Open App", openIntent).build())
            .addAction(
                Notification.Action.Builder(
                    null,
                    if (isRinging) "Stop Ring" else "Silence",
                    dismissRingIntent
                ).build()
            )
            .addAction(Notification.Action.Builder(null, "Stop Monitor", stopIntent).build())
            .build()
    }

    private fun showPriceAlertNotification(
        eventId: Int,
        symbol: String,
        condition: String,
        target: Double,
        trigger: Double,
        note: String
    ) {
        val openIntent = PendingIntent.getActivity(
            this,
            10 + eventId,
            Intent(this, MainActivity::class.java).apply {
                putExtra("alert_event_id", eventId)
                putExtra("alert_symbol", symbol)
                putExtra("alert_cond", condition)
                putExtra("alert_target", target)
                putExtra("alert_trigger", trigger)
                putExtra("alert_note", note)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val dismissIntent = PendingIntent.getService(
            this,
            100 + eventId,
            Intent(this, TradeMonitorService::class.java).apply {
                action = ACTION_DISMISS_RING
                putExtra(EXTRA_EVENT_ID, eventId)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val op = if (condition == "above") "≥" else "≤"
        val title = "🔔 PRICE ALERT: $symbol $op $target"
        val body = "Triggered @ $trigger" + if (note.isNotBlank()) " • $note" else ""

        val notif = Notification.Builder(this, CHANNEL_PRICE_ALERT)
            .setSmallIcon(R.drawable.ic_notif_trade)
            .setContentTitle(title)
            .setContentText(body)
            .setContentIntent(openIntent)
            .setFullScreenIntent(openIntent, true)
            .setDeleteIntent(dismissIntent)
            .setAutoCancel(true)
            .setColor(Color.parseColor("#f59e0b"))
            .setCategory(Notification.CATEGORY_ALARM)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setStyle(Notification.BigTextStyle().bigText("$body\nTap 'Stop Ring' to silence alarm."))
            .addAction(Notification.Action.Builder(null, "Stop Ring / Dismiss", dismissIntent).build())
            .build()

        nm.notify(NOTIF_ID_PRICE_ALERT + (eventId % 50), notif)
    }

    private fun renderAlertsOngoingNotification(
        snap: JSONObject,
        connected: Boolean,
        server: String,
        alertRingOn: Boolean,
        alertPopupOn: Boolean
    ) {
        val alerts = snap.optJSONArray("alerts")
        val quotes = snap.optJSONObject("watched_quotes")
        val watchlistArr = snap.optJSONArray("alert_watchlist")

        val totalAlerts = alerts?.length() ?: 0
        var activeAlerts = 0
        val alertRows = ArrayList<JSONObject>()
        if (alerts != null) {
            for (i in 0 until totalAlerts) {
                val a = alerts.getJSONObject(i)
                if (a.optBoolean("enabled", false)) {
                    activeAlerts++
                    alertRows.add(a)
                }
            }
            // Fill remaining alert slots with paused alerts if needed
            for (i in 0 until totalAlerts) {
                val a = alerts.getJSONObject(i)
                if (!a.optBoolean("enabled", false)) {
                    alertRows.add(a)
                }
            }
        }
        val pausedAlerts = totalAlerts - activeAlerts

        val watchedSymbols = ArrayList<String>()
        val seenSyms = HashSet<String>()
        if (watchlistArr != null) {
            for (i in 0 until watchlistArr.length()) {
                val s = watchlistArr.optString(i, "")
                if (s.isNotBlank() && seenSyms.add(s)) watchedSymbols.add(s)
            }
        }
        if (quotes != null) {
            val keys = quotes.keys()
            while (keys.hasNext()) {
                val s = keys.next()
                if (s.isNotBlank() && seenSyms.add(s)) watchedSymbols.add(s)
            }
        }

        val statusWord = if (connected && server.isNotBlank()) server else if (connected) "Connected" else "MT5 Offline"
        val badgeText = "$activeAlerts ON"
        val badgeColor = Color.parseColor(
            if (activeAlerts > 0) "#fbbf24" else "#94a3b8"
        )

        var firstQuoteStr = "Watching ${watchedSymbols.size} instrument(s)"
        if (watchedSymbols.isNotEmpty() && quotes != null) {
            val sb = StringBuilder()
            val maxPairs = minOf(2, watchedSymbols.size)
            for (i in 0 until maxPairs) {
                val sym = watchedSymbols[i]
                val q = quotes.optJSONObject(sym)
                if (q != null) {
                    val d = q.optInt("digits", 2).coerceIn(0, 5)
                    val bid = q.optDouble("bid", 0.0)
                    if (sb.isNotEmpty()) sb.append(" • ")
                    sb.append(sym).append(" ").append(String.format(Locale.US, "%.${d}f", bid))
                }
            }
            if (sb.isNotEmpty()) firstQuoteStr = sb.toString()
        }

        val compactRv = RemoteViews(packageName, R.layout.notif_trade_compact).apply {
            setTextViewText(R.id.nc_title, "Trade Alerts • $activeAlerts Active")
            setTextViewText(R.id.nc_sub, "$statusWord • $firstQuoteStr")
            setTextViewText(R.id.nc_pnl, badgeText)
            setTextColor(R.id.nc_pnl, badgeColor)
        }

        val bigRv = RemoteViews(packageName, R.layout.notif_trade_big).apply {
            setTextViewText(R.id.nb_header, "Trade Alerts • $activeAlerts Active / $totalAlerts Total")
            setTextViewText(R.id.nb_account, "$statusWord • Watching ${watchedSymbols.size} Instrument(s)")
            setTextViewText(R.id.nb_float, badgeText)
            setTextColor(R.id.nb_float, badgeColor)
            setTextViewText(R.id.nb_today, "Paused: $pausedAlerts")

            data class DetailRowIds(val row: Int, val left: Int, val right: Int, val sub: Int?)
            val rowIds = arrayOf(
                DetailRowIds(R.id.nb_row_1, R.id.nb_row_1_left, R.id.nb_row_1_right, R.id.nb_row_1_sub),
                DetailRowIds(R.id.nb_row_2, R.id.nb_row_2_left, R.id.nb_row_2_right, R.id.nb_row_2_sub),
                DetailRowIds(R.id.nb_row_3, R.id.nb_row_3_left, R.id.nb_row_3_right, R.id.nb_row_3_sub),
                DetailRowIds(R.id.nb_row_4, R.id.nb_row_4_left, R.id.nb_row_4_right, null)
            )

            var filledRows = 0
            // 1) Show active/paused alerts with live distance to target
            for (idx in alertRows.indices) {
                if (filledRows >= rowIds.size) break
                val ids = rowIds[filledRows]
                val al = alertRows[idx]
                val sym = al.optString("symbol", "")
                val cond = al.optString("condition", "above")
                val target = al.optDouble("target_price", 0.0)
                val enabled = al.optBoolean("enabled", false)
                val repeat = al.optBoolean("repeat", false)
                val note = al.optString("note", "")
                val q = quotes?.optJSONObject(sym)
                val digits = (q?.optInt("digits", 2) ?: 2).coerceIn(0, 5)
                val cur = q?.optDouble("bid", al.optDouble("last_price", 0.0)) ?: al.optDouble("last_price", 0.0)
                val op = if (cond == "above") "≥" else "≤"

                val targetStr = String.format(Locale.US, "%.${digits}f", target)
                val curStr = if (cur > 0.0) String.format(Locale.US, "%.${digits}f", cur) else "—"
                val diff = if (cur > 0.0) target - cur else 0.0
                val distStr = when {
                    !enabled -> "PAUSED"
                    cur <= 0.0 -> "ACTIVE"
                    else -> String.format(Locale.US, "%+.${digits}f", diff)
                }
                val rightColor = Color.parseColor(
                    if (!enabled) "#94a3b8" else if (cond == "above") "#34d399" else "#f87171"
                )

                setViewVisibility(ids.row, View.VISIBLE)
                if (ids.sub != null) {
                    setTextViewText(ids.left, "$sym  $op  $targetStr")
                    val extraNote = if (note.isNotBlank()) " • $note" else if (repeat) " • Repeat ON" else ""
                    setTextViewText(ids.sub, "Live Bid: $curStr$extraNote")
                    setViewVisibility(ids.sub, View.VISIBLE)
                } else {
                    setTextViewText(ids.left, "$sym $op $targetStr (Now $curStr)")
                }
                setTextViewText(ids.right, distStr)
                setTextColor(ids.right, rightColor)
                filledRows++
            }

            // 2) Fill remaining slots with watched instruments' live quotes
            val alertSymSet = alertRows.map { it.optString("symbol", "") }.toHashSet()
            for (sym in watchedSymbols) {
                if (filledRows >= rowIds.size) break
                if (alertSymSet.contains(sym)) continue
                val q = quotes?.optJSONObject(sym) ?: continue
                val ids = rowIds[filledRows]
                val digits = q.optInt("digits", 2).coerceIn(0, 5)
                val bid = q.optDouble("bid", 0.0)
                val ask = q.optDouble("ask", 0.0)
                val spreadPts = q.optInt("spread_points", 0)
                val bidStr = String.format(Locale.US, "%.${digits}f", bid)
                val askStr = String.format(Locale.US, "%.${digits}f", ask)

                setViewVisibility(ids.row, View.VISIBLE)
                if (ids.sub != null) {
                    setTextViewText(ids.left, "$sym (Watching)")
                    setTextViewText(ids.sub, "Ask: $askStr • Spread: $spreadPts pts • Ready")
                    setViewVisibility(ids.sub, View.VISIBLE)
                } else {
                    setTextViewText(ids.left, "$sym • Ask $askStr")
                }
                setTextViewText(ids.right, bidStr)
                setTextColor(ids.right, Color.parseColor("#38bdf8"))
                filledRows++
            }

            if (filledRows == 0) {
                setViewVisibility(rowIds[0].row, View.VISIBLE)
                setTextViewText(rowIds[0].left, "No price alerts set yet")
                setTextViewText(rowIds[0].right, "READY")
                setTextColor(rowIds[0].right, Color.parseColor("#94a3b8"))
                rowIds[0].sub?.let {
                    setTextViewText(it, "Open Trade Alerts to watch symbols & set price alerts")
                    setViewVisibility(it, View.VISIBLE)
                }
                filledRows = 1
            }
            for (idx in filledRows until rowIds.size) {
                setViewVisibility(rowIds[idx].row, View.GONE)
            }

            val extra = if (alertRows.size > 4) " (+${alertRows.size - 4} more)" else ""
            val ringTag = if (alertRingOn) "ON" else "OFF"
            val popTag = if (alertPopupOn) "ON" else "OFF"
            setTextViewText(R.id.nb_footer, "Ring: $ringTag • Popup: $popTag • 2-Way Synced$extra")
        }

        val statusBarSummary = if (activeAlerts > 0) "Alerts • $activeAlerts Active" else "Trade Alerts • Ready"
        val notif = buildCustomOngoingNotification(
            statusBarSummary,
            compactRv,
            bigRv,
            soundEngine.isRinging()
        )
        nm.notify(NOTIF_ID_ONGOING, notif)
    }
}
