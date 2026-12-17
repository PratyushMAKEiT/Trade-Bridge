package com.tradebridge.mt5

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.Dialog
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.util.Log
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.Window
import android.view.WindowInsets
import android.webkit.ConsoleMessage
import android.webkit.JavascriptInterface
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import java.util.concurrent.Executors

class MainActivity : Activity() {

    companion object {
        const val PREFS_NAME = "trade_bridge_prefs"
        const val KEY_HOST = "pc_host"
        const val KEY_REMOTE_URL = "remote_url"
        const val KEY_ACTIVE_BASE_URL = "active_base_url"
        const val KEY_TOKEN = "api_token"
        const val KEY_AGENT_PORT = "agent_port"
        const val KEY_BRIDGE_PORT = "bridge_port"

        const val KEY_LIVE_BAR = "notif_live_bar"
        const val KEY_ALERT_RING = "notif_alert_ring"
        const val KEY_ALERT_POPUP = "notif_alert_popup"
        const val KEY_TRADE_SOUND = "notif_trade_sound"
        const val KEY_PROMPTED_OVERLAY = "prompted_overlay_perm"

        private const val REQ_NOTIF_PERM = 901
    }

    private val ioExecutor = Executors.newSingleThreadExecutor()
    private lateinit var soundEngine: SoundEngine

    private lateinit var webView: WebView
    private lateinit var statusDot: View
    private lateinit var statusLabel: TextView
    private lateinit var overlayView: ScrollView
    private lateinit var overlayTitle: TextView
    private lateinit var overlaySubtitle: TextView
    private lateinit var spinner: ProgressBar
    private lateinit var setupForm: LinearLayout
    private lateinit var hostInput: EditText
    private lateinit var remoteUrlInput: EditText
    private lateinit var pinOrUrlInput: EditText
    private lateinit var errorText: TextView
    private lateinit var backBtn: Button

    private lateinit var liveBarCheck: CheckBox
    private lateinit var alertRingCheck: CheckBox
    private lateinit var alertPopupCheck: CheckBox
    private lateinit var tradeSoundCheck: CheckBox
    private lateinit var permOverlayBtn: Button
    private lateinit var permBatteryBtn: Button
    private lateinit var permNotifBtn: Button

    private var activeBaseUrl: String = ""
    private var isWaking = false
    private var activeAlertDialog: Dialog? = null
    private var mainFrameUrl: String = ""
    private var mainFrameRetries = 0

    private val alertBroadcastReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                TradeMonitorService.BROADCAST_PRICE_ALERT -> {
                    val evId = intent.getIntExtra(TradeMonitorService.EXTRA_EVENT_ID, 0)
                    val sym = intent.getStringExtra("symbol") ?: ""
                    val cond = intent.getStringExtra("condition") ?: "above"
                    val target = intent.getDoubleExtra("target_price", 0.0)
                    val trigger = intent.getDoubleExtra("trigger_price", 0.0)
                    val note = intent.getStringExtra("note") ?: ""
                    showModernPopupDialog(evId, sym, cond, target, trigger, note)
                }
                TradeMonitorService.BROADCAST_DISMISS_ALERT -> {
                    activeAlertDialog?.dismiss()
                    activeAlertDialog = null
                }
            }
        }
    }

    private inner class NativeJsBridge {
        @JavascriptInterface
        fun playSound(eventType: String) {
            if (BuildConfig.ALERTS_ONLY && eventType != "connected") return
            val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            if (prefs.getBoolean(KEY_TRADE_SOUND, true)) {
                soundEngine.play(eventType)
            }
        }

        @JavascriptInterface
        fun startAlertRing(symbol: String, target: Double, trigger: Double, note: String) {
            val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            if (prefs.getBoolean(KEY_ALERT_RING, true)) {
                soundEngine.startAlertRing()
            }
            if (prefs.getBoolean(KEY_ALERT_POPUP, true)) {
                val showedSystemOverlay = AlertOverlayController.showSystemOverlay(
                    context = applicationContext,
                    eventId = 0,
                    symbol = symbol,
                    condition = "hit",
                    target = target,
                    trigger = trigger,
                    note = note,
                    onDismissAction = { id ->
                        soundEngine.stopAlertRing()
                        startService(Intent(this@MainActivity, TradeMonitorService::class.java).apply {
                            action = TradeMonitorService.ACTION_DISMISS_RING
                            putExtra(TradeMonitorService.EXTRA_EVENT_ID, id)
                        })
                    }
                )
                if (!showedSystemOverlay) {
                    runOnUiThread {
                        showModernPopupDialog(0, symbol, "hit", target, trigger, note)
                    }
                }
            }
        }

        @JavascriptInterface
        fun stopAlertRing() {
            soundEngine.stopAlertRing()
            AlertOverlayController.dismissSystemOverlay(this@MainActivity)
            startService(Intent(this@MainActivity, TradeMonitorService::class.java).apply {
                action = TradeMonitorService.ACTION_DISMISS_RING
            })
        }

        @JavascriptInterface
        fun setNotificationPrefs(
            liveBar: Boolean,
            alertRing: Boolean,
            alertPopup: Boolean,
            tradeSound: Boolean
        ) {
            getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
                .putBoolean(KEY_LIVE_BAR, liveBar)
                .putBoolean(KEY_ALERT_RING, alertRing)
                .putBoolean(KEY_ALERT_POPUP, alertPopup)
                .putBoolean(KEY_TRADE_SOUND, tradeSound)
                .apply()

            runOnUiThread {
                if (::liveBarCheck.isInitialized) liveBarCheck.isChecked = liveBar
                if (::alertRingCheck.isInitialized) alertRingCheck.isChecked = alertRing
                if (::alertPopupCheck.isInitialized) alertPopupCheck.isChecked = alertPopup
                if (::tradeSoundCheck.isInitialized) tradeSoundCheck.isChecked = tradeSound
            }

            if (liveBar && activeBaseUrl.isNotBlank()) {
                val tok = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getString(KEY_TOKEN, "") ?: ""
                if (tok.isNotBlank()) {
                    TradeMonitorService.start(this@MainActivity, activeBaseUrl, tok)
                }
            } else {
                startService(Intent(this@MainActivity, TradeMonitorService::class.java).apply {
                    action = TradeMonitorService.ACTION_UPDATE_PREFS
                })
            }
        }

        @JavascriptInterface
        fun vibrate(ms: Long) {
            soundEngine.vibrate(ms)
        }

        @JavascriptInterface
        fun openSetup() {
            runOnUiThread { showSetupOverlay("PC Host, Permissions & Alert Setup") }
        }

        @JavascriptInterface
        fun reconnectWake() {
            runOnUiThread { startAutoConnectAndWake() }
        }
    }

    @SuppressLint("SetJavaScriptEnabled", "UnspecifiedRegisterReceiverFlag")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        soundEngine = SoundEngine.shared(applicationContext)

        val filter = IntentFilter().apply {
            addAction(TradeMonitorService.BROADCAST_PRICE_ALERT)
            addAction(TradeMonitorService.BROADCAST_DISMISS_ALERT)
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(alertBroadcastReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            registerReceiver(alertBroadcastReceiver, filter)
        }

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#090d16"))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
            setOnApplyWindowInsetsListener { v, insets ->
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val bars = insets.getInsets(
                        WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()
                    )
                    v.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    v.setPadding(
                        insets.systemWindowInsetLeft,
                        insets.systemWindowInsetTop,
                        insets.systemWindowInsetRight,
                        insets.systemWindowInsetBottom
                    )
                }
                insets
            }
        }

        val topBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#0b101c"))
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }

        statusDot = View(this).apply {
            layoutParams = LinearLayout.LayoutParams(dp(9), dp(9)).apply {
                rightMargin = dp(7)
            }
            background = circleDrawable("#f59e0b")
        }
        topBar.addView(statusDot)

        statusLabel = TextView(this).apply {
            text = if (BuildConfig.ALERTS_ONLY) "Trade Alerts Mobile" else "Trade Bridge Mobile"
            setTextColor(Color.parseColor("#f8fafc"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            typeface = Typeface.DEFAULT_BOLD
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        topBar.addView(statusLabel)

        val wakeBtn = miniHeaderBtn("Wake PC") { startAutoConnectAndWake() }
        val stopRingBtn = miniHeaderBtn("Stop Ring") {
            soundEngine.stopAlertRing()
            AlertOverlayController.dismissSystemOverlay(this)
            startService(Intent(this, TradeMonitorService::class.java).apply {
                action = TradeMonitorService.ACTION_DISMISS_RING
            })
        }
        val setupBtn = miniHeaderBtn("Setup") { showSetupOverlay("Host, Permissions & Alerts") }
        topBar.addView(wakeBtn)
        topBar.addView(spaceW(5))
        topBar.addView(stopRingBtn)
        topBar.addView(spaceW(5))
        topBar.addView(setupBtn)
        root.addView(topBar)

        val contentFrame = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                0,
                1f
            )
        }

        WebView.setWebContentsDebuggingEnabled(true)
        webView = WebView(this).apply {
            setBackgroundColor(Color.parseColor("#090d16"))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.mediaPlaybackRequiresUserGesture = false
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            settings.cacheMode = WebSettings.LOAD_DEFAULT
            val prefsCache = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            if (prefsCache.getInt("last_web_cache_ver", 0) != BuildConfig.VERSION_CODE) {
                clearCache(true)
                prefsCache.edit().putInt("last_web_cache_ver", BuildConfig.VERSION_CODE).apply()
            }
            addJavascriptInterface(NativeJsBridge(), "AndroidBridge")
            webChromeClient = object : WebChromeClient() {
                override fun onConsoleMessage(cm: ConsoleMessage?): Boolean {
                    if (cm != null && cm.messageLevel() == ConsoleMessage.MessageLevel.ERROR) {
                        Log.w("TradeWebView", "${cm.message()} (${cm.sourceId()}:${cm.lineNumber()})")
                    }
                    return super.onConsoleMessage(cm)
                }
            }
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                    super.onPageFinished(view, url)
                    if (!url.isNullOrBlank() && url.startsWith("http")) {
                        mainFrameRetries = 0
                        overlayView.visibility = View.GONE
                    }
                }

                override fun onReceivedHttpError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    errorResponse: WebResourceResponse?
                ) {
                    super.onReceivedHttpError(view, request, errorResponse)
                    if (request?.isForMainFrame == true) {
                        Log.w("TradeWebView", "HTTP ${errorResponse?.statusCode} for ${request.url}")
                    }
                }

                override fun onReceivedError(
                    view: WebView?,
                    request: WebResourceRequest?,
                    error: WebResourceError?
                ) {
                    super.onReceivedError(view, request, error)
                    if (request?.isForMainFrame == true) {
                        val desc = error?.description?.toString() ?: "network error"
                        Log.w("TradeWebView", "MainFrame error (${error?.errorCode}): $desc")
                        if (mainFrameRetries < 2 && mainFrameUrl.isNotBlank()) {
                            mainFrameRetries++
                            showWakingOverlay("Retrying connection ($mainFrameRetries/2)...")
                            view?.postDelayed({
                                if (!isFinishing && !isDestroyed && mainFrameUrl.isNotBlank()) {
                                    view.loadUrl(mainFrameUrl)
                                }
                            }, 1200)
                        } else {
                            statusDot.background = circleDrawable("#ef4444")
                            statusLabel.text = "PC Disconnected"
                            showSetupOverlay(
                                "Lost connection to PC ($desc). Tap 'Connect & Auto-Start MT5' to retry."
                            )
                        }
                    }
                }
            }
        }
        contentFrame.addView(
            webView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )

        overlayView = buildOverlayView()
        contentFrame.addView(
            overlayView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT
            )
        )

        root.addView(contentFrame)
        setContentView(root)

        requestAllRequiredPermissionsFirstTime()
        startAutoConnectAndWake()
        handleAlertIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleAlertIntent(intent)
    }

    private fun handleAlertIntent(alertIntent: Intent?) {
        val sym = alertIntent?.getStringExtra("alert_symbol") ?: return
        if (sym.isBlank()) return
        val evId = alertIntent.getIntExtra("alert_event_id", 0)
        val cond = alertIntent.getStringExtra("alert_cond") ?: "above"
        val target = alertIntent.getDoubleExtra("alert_target", 0.0)
        val trigger = alertIntent.getDoubleExtra("alert_trigger", 0.0)
        val note = alertIntent.getStringExtra("alert_note") ?: ""
        alertIntent.removeExtra("alert_symbol")
        showModernPopupDialog(evId, sym, cond, target, trigger, note)
    }

    override fun onDestroy() {
        try {
            unregisterReceiver(alertBroadcastReceiver)
        } catch (_: Exception) {
        }
        activeAlertDialog?.dismiss()
        super.onDestroy()
    }

    override fun onResume() {
        super.onResume()
        TradeMonitorService.isForegroundUiVisible = true
        refreshPermissionButtons()
        if (activeBaseUrl.isNotBlank() && overlayView.visibility == View.GONE) {
            val token = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getString(KEY_TOKEN, "") ?: ""
            ioExecutor.execute {
                val alive = PcWakeClient.isBridgeHealthy(activeBaseUrl, token)
                if (!alive) {
                    runOnUiThread { startAutoConnectAndWake() }
                }
            }
        }
    }

    override fun onPause() {
        TradeMonitorService.isForegroundUiVisible = false
        super.onPause()
    }

    @Deprecated("Deprecated in Java")
    @Suppress("DEPRECATION")
    override fun onBackPressed() {
        if (overlayView.visibility == View.GONE && webView.canGoBack()) {
            webView.goBack()
        } else {
            super.onBackPressed()
        }
    }

    private fun requestAllRequiredPermissionsFirstTime() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIF_PERM)
            }
        }
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (!Settings.canDrawOverlays(this) && !prefs.getBoolean(KEY_PROMPTED_OVERLAY, false)) {
            prefs.edit().putBoolean(KEY_PROMPTED_OVERLAY, true).apply()
            promptAppearOnTopDialog()
        }
    }

    private fun promptAppearOnTopDialog() {
        val dlg = Dialog(this)
        dlg.requestWindowFeature(Window.FEATURE_NO_TITLE)
        dlg.window?.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))

        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardDrawable("#111827", "#38bdf8")
            setPadding(dp(20), dp(20), dp(20), dp(18))
        }
        card.addView(TextView(this).apply {
            text = "Allow 'Appear on Top' Permission"
            setTextColor(Color.parseColor("#ffffff"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
            typeface = Typeface.DEFAULT_BOLD
        })
        card.addView(TextView(this).apply {
            text = "Enable 'Appear on top' for Trade Bridge so Price Alert popups appear immediately over any app or even when Trade Bridge is closed."
            setTextColor(Color.parseColor("#94a3b8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            setPadding(0, dp(10), 0, dp(16))
        })
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        row.addView(styledButton("Later", "#1e293b", "#cbd5e1") { dlg.dismiss() }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply {
                rightMargin = dp(8)
            }
        })
        row.addView(styledButton("Enable Now", "#10b981", "#ffffff") {
            dlg.dismiss()
            openOverlayPermissionSettings()
        }.apply {
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        })
        card.addView(row)
        dlg.setContentView(card)
        dlg.show()
    }

    private fun openOverlayPermissionSettings() {
        try {
            val intent = Intent(
                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                Uri.parse("package:$packageName")
            )
            startActivity(intent)
        } catch (_: Exception) {
        }
    }

    @SuppressLint("BatteryLife")
    private fun requestBatteryExemption() {
        try {
            val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
            if (!pm.isIgnoringBatteryOptimizations(packageName)) {
                val intent = Intent(
                    Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                    Uri.parse("package:$packageName")
                )
                startActivity(intent)
            }
        } catch (_: Exception) {
        }
    }

    private fun refreshPermissionButtons() {
        if (!::permOverlayBtn.isInitialized) return
        val notifOk = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        val overlayOk = Settings.canDrawOverlays(this)
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        val batteryOk = pm.isIgnoringBatteryOptimizations(packageName)

        permNotifBtn.text = if (notifOk) "Notifications: ON ✓" else "Enable Notifications"
        permNotifBtn.background = cardDrawable(if (notifOk) "#064e3b" else "#451a03", "#334155")

        permOverlayBtn.text = if (overlayOk) "Appear On Top: ON ✓" else "Enable Appear On Top"
        permOverlayBtn.background = cardDrawable(if (overlayOk) "#064e3b" else "#451a03", "#334155")

        permBatteryBtn.text = if (batteryOk) "Background Battery: Unrestricted ✓" else "Allow Background Run"
        permBatteryBtn.background = cardDrawable(if (batteryOk) "#064e3b" else "#1e293b", "#334155")
    }

    private fun showModernPopupDialog(
        eventId: Int,
        symbol: String,
        condition: String,
        target: Double,
        trigger: Double,
        note: String
    ) {
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (!prefs.getBoolean(KEY_ALERT_POPUP, true)) return
        if (isFinishing || isDestroyed) return
        activeAlertDialog?.dismiss()

        val dlg = Dialog(this, android.R.style.Theme_Black_NoTitleBar_Fullscreen)
        dlg.requestWindowFeature(Window.FEATURE_NO_TITLE)
        dlg.window?.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
        dlg.setCancelable(false)

        val view = AlertOverlayController.buildModernAlertCard(
            context = this,
            symbol = symbol,
            condition = condition,
            target = target,
            trigger = trigger,
            note = note,
            onOpenApp = {
                soundEngine.stopAlertRing()
                startService(Intent(this, TradeMonitorService::class.java).apply {
                    action = TradeMonitorService.ACTION_DISMISS_RING
                    putExtra(TradeMonitorService.EXTRA_EVENT_ID, eventId)
                })
                dlg.dismiss()
            },
            onDismiss = {
                soundEngine.stopAlertRing()
                startService(Intent(this, TradeMonitorService::class.java).apply {
                    action = TradeMonitorService.ACTION_DISMISS_RING
                    putExtra(TradeMonitorService.EXTRA_EVENT_ID, eventId)
                })
                dlg.dismiss()
            }
        )
        dlg.setContentView(view)
        dlg.show()
        activeAlertDialog = dlg
    }

    private fun startAutoConnectAndWake() {
        if (isWaking) return
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val savedHost = prefs.getString(KEY_HOST, "") ?: ""
        val savedRemote = prefs.getString(KEY_REMOTE_URL, PcWakeClient.DEFAULT_REMOTE_URL) ?: PcWakeClient.DEFAULT_REMOTE_URL
        val savedToken = prefs.getString(KEY_TOKEN, "") ?: ""
        val agentPort = prefs.getInt(KEY_AGENT_PORT, 8766)

        if (savedToken.isBlank()) {
            showSetupOverlay("Pair once with your PC (works on Wi-Fi and $savedRemote)")
            discoverAndFillHost()
            return
        }

        isWaking = true
        showWakingOverlay("Connecting via Wi-Fi or $savedRemote & waking MT5...")
        statusDot.background = circleDrawable("#f59e0b")
        statusLabel.text = "Waking PC..."

        ioExecutor.execute {
            val res = PcWakeClient.wakeBestPath(
                context = this,
                lanHost = savedHost,
                remoteUrl = savedRemote,
                agentPort = agentPort,
                token = savedToken
            )
            runOnUiThread {
                handleWakeOutcome(savedToken, res)
            }
        }
    }

    private fun handleWakeOutcome(token: String, res: WakeResult) {
        isWaking = false
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (res.ok) {
            activeBaseUrl = res.baseUrl
            prefs.edit().apply {
                putString(KEY_ACTIVE_BASE_URL, res.baseUrl)
                if (res.discoveredLanIp.isNotBlank()) {
                    putString(KEY_HOST, res.discoveredLanIp)
                }
                apply()
            }
            statusDot.background = circleDrawable("#10b981")
            statusLabel.text = if (res.viaRemote) "Cloudflare • Live" else "Wi-Fi • Live"
            if (prefs.getBoolean(KEY_TRADE_SOUND, true)) {
                soundEngine.play("connected")
            }

            if (prefs.getBoolean(KEY_LIVE_BAR, true)) {
                TradeMonitorService.start(this, res.baseUrl, token)
            }

            val targetUrl = if (BuildConfig.ALERTS_ONLY) {
                "${res.baseUrl}/alerts?token=${Uri.encode(token)}"
            } else {
                "${res.baseUrl}/?token=${Uri.encode(token)}"
            }
            mainFrameUrl = targetUrl
            mainFrameRetries = 0
            showWakingOverlay(
                if (BuildConfig.ALERTS_ONLY) "Loading Trade Alerts..." else "Loading Trade Bridge..."
            )
            webView.loadUrl(targetUrl)
        } else if (res.unauthorized) {
            statusDot.background = circleDrawable("#ef4444")
            statusLabel.text = "PIN Required"
            soundEngine.play("order_error")
            showSetupOverlay("PIN/token rejected by PC. Re-enter PIN below.")
        } else {
            statusDot.background = circleDrawable("#ef4444")
            statusLabel.text = "Offline"
            soundEngine.play("order_error")
            showSetupOverlay(res.statusMessage)
        }
    }

    private fun discoverAndFillHost() {
        ioExecutor.execute {
            val found = PcWakeClient.discoverPcOnWifi(this)
            if (found != null) {
                runOnUiThread {
                    hostInput.setText(found.ip)
                    if (found.remoteUrl.isNotBlank()) {
                        remoteUrlInput.setText(found.remoteUrl)
                    }
                    errorText.setTextColor(Color.parseColor("#6ee7b7"))
                    errorText.text = "Found PC '${found.pcName}' on Wi-Fi at ${found.ip}"
                }
            }
        }
    }

    private fun handlePairAndWake() {
        val rawInput = pinOrUrlInput.text.toString().trim()
        var lanHost = hostInput.text.toString().trim()
            .removePrefix("http://")
            .removePrefix("https://")
            .substringBefore(":")
            .substringBefore("/")
        var remoteUrl = remoteUrlInput.text.toString().trim()
        var tokenOrPin = rawInput
        val agentPort = 8766
        val bridgePort = 8765

        if (rawInput.startsWith("http://") || rawInput.startsWith("https://")) {
            try {
                val uri = Uri.parse(rawInput)
                val uHost = uri.host ?: ""
                if (uHost.contains("dilulabs.space") || uHost.any { it.isLetter() }) {
                    remoteUrl = "${uri.scheme}://$uHost"
                } else if (uHost.isNotBlank()) {
                    lanHost = uHost
                }
                val t = uri.getQueryParameter("token")
                if (!t.isNullOrBlank()) tokenOrPin = t
            } catch (_: Exception) {
            }
        }

        if (lanHost.isBlank() && remoteUrl.isBlank()) {
            errorText.setTextColor(Color.parseColor("#f87171"))
            errorText.text = "Enter PC Wi-Fi IP or Cloudflare URL (e.g. https://trade.dilulabs.space)"
            soundEngine.play("order_error")
            return
        }
        if (tokenOrPin.isBlank()) {
            errorText.setTextColor(Color.parseColor("#f87171"))
            errorText.text = "Enter the 6-digit PIN from Trade Bridge PC"
            soundEngine.play("order_error")
            return
        }

        showWakingOverlay("Authenticating & waking MT5 on PC...")
        ioExecutor.execute {
            val (token, authMsg) = if (tokenOrPin.length <= 8) {
                PcWakeClient.authenticatePin(lanHost, remoteUrl, agentPort, bridgePort, tokenOrPin)
            } else {
                tokenOrPin to "Using pairing token"
            }

            if (token.isNullOrBlank()) {
                runOnUiThread {
                    soundEngine.play("order_error")
                    showSetupOverlay(authMsg)
                }
                return@execute
            }

            getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
                .putString(KEY_HOST, lanHost)
                .putString(KEY_REMOTE_URL, remoteUrl.ifBlank { PcWakeClient.DEFAULT_REMOTE_URL })
                .putString(KEY_TOKEN, token)
                .putInt(KEY_AGENT_PORT, agentPort)
                .putInt(KEY_BRIDGE_PORT, bridgePort)
                .apply()

            val res = PcWakeClient.wakeBestPath(
                context = this,
                lanHost = lanHost,
                remoteUrl = remoteUrl,
                agentPort = agentPort,
                token = token
            )
            runOnUiThread {
                handleWakeOutcome(token, res)
            }
        }
    }

    private fun saveTogglePrefs() {
        getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
            .putBoolean(KEY_LIVE_BAR, liveBarCheck.isChecked)
            .putBoolean(KEY_ALERT_RING, alertRingCheck.isChecked)
            .putBoolean(KEY_ALERT_POPUP, alertPopupCheck.isChecked)
            .putBoolean(KEY_TRADE_SOUND, tradeSoundCheck.isChecked)
            .apply()

        if (liveBarCheck.isChecked && activeBaseUrl.isNotBlank()) {
            val tok = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getString(KEY_TOKEN, "") ?: ""
            if (tok.isNotBlank()) TradeMonitorService.start(this, activeBaseUrl, tok)
        } else {
            startService(Intent(this, TradeMonitorService::class.java).apply {
                action = TradeMonitorService.ACTION_UPDATE_PREFS
            })
        }
    }

    private fun showWakingOverlay(message: String) {
        overlayView.visibility = View.VISIBLE
        overlayTitle.text = "Connecting to Trading PC"
        overlaySubtitle.text = message
        spinner.visibility = View.VISIBLE
        setupForm.visibility = View.GONE
    }

    private fun showSetupOverlay(subtitle: String) {
        isWaking = false
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        if (hostInput.text.isBlank()) {
            hostInput.setText(prefs.getString(KEY_HOST, "") ?: "")
        }
        if (remoteUrlInput.text.isBlank()) {
            remoteUrlInput.setText(
                prefs.getString(KEY_REMOTE_URL, PcWakeClient.DEFAULT_REMOTE_URL)
                    ?: PcWakeClient.DEFAULT_REMOTE_URL
            )
        }
        liveBarCheck.isChecked = prefs.getBoolean(KEY_LIVE_BAR, true)
        alertRingCheck.isChecked = prefs.getBoolean(KEY_ALERT_RING, true)
        alertPopupCheck.isChecked = prefs.getBoolean(KEY_ALERT_POPUP, true)
        tradeSoundCheck.isChecked = prefs.getBoolean(KEY_TRADE_SOUND, true)
        refreshPermissionButtons()

        overlayView.visibility = View.VISIBLE
        overlayTitle.text = "Trade Bridge Android Host"
        overlaySubtitle.text = subtitle
        spinner.visibility = View.GONE
        setupForm.visibility = View.VISIBLE
        backBtn.visibility = if (activeBaseUrl.isNotBlank()) View.VISIBLE else View.GONE
        errorText.text = ""
    }

    private fun buildOverlayView(): ScrollView {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.parseColor("#090d16"))
            isFillViewport = true
        }

        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(18), dp(22), dp(18), dp(28))
        }

        overlayTitle = TextView(this).apply {
            text = "Trade Bridge"
            setTextColor(Color.parseColor("#f8fafc"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 21f)
            typeface = Typeface.DEFAULT_BOLD
            gravity = Gravity.CENTER
        }
        container.addView(overlayTitle)

        overlaySubtitle = TextView(this).apply {
            text = "Starting..."
            setTextColor(Color.parseColor("#94a3b8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            gravity = Gravity.CENTER
            setPadding(0, dp(6), 0, dp(14))
        }
        container.addView(overlaySubtitle)

        spinner = ProgressBar(this).apply { visibility = View.GONE }
        container.addView(spinner)

        setupForm = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = cardDrawable("#111827", "#26334d")
            setPadding(dp(14), dp(14), dp(14), dp(14))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }

        val scanBtn = styledButton("Scan Wi-Fi for Trading PC", "#1e293b", "#38bdf8") {
            errorText.setTextColor(Color.parseColor("#94a3b8"))
            errorText.text = "Scanning Wi-Fi..."
            discoverAndFillHost()
        }
        setupForm.addView(scanBtn)
        setupForm.addView(spaceH(10))

        setupForm.addView(fieldLabel("Cloudflare Remote Domain (Works Everywhere)"))
        remoteUrlInput = styledInput("https://trade.dilulabs.space", InputType.TYPE_TEXT_VARIATION_URI)
        setupForm.addView(remoteUrlInput)
        setupForm.addView(spaceH(10))

        setupForm.addView(fieldLabel("Local Wi-Fi PC IP (Optional fast path)"))
        hostInput = styledInput("e.g. 192.168.1.3", InputType.TYPE_CLASS_TEXT)
        setupForm.addView(hostInput)
        setupForm.addView(spaceH(10))

        setupForm.addView(fieldLabel("6-Digit PIN (or paste QR URL)"))
        pinOrUrlInput = styledInput("e.g. 698306", InputType.TYPE_CLASS_TEXT)
        setupForm.addView(pinOrUrlInput)
        setupForm.addView(spaceH(6))

        errorText = TextView(this).apply {
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            setPadding(0, dp(4), 0, dp(6))
        }
        setupForm.addView(errorText)

        val connectBtn = styledButton("Connect & Auto-Start MT5", "#10b981", "#ffffff") {
            handlePairAndWake()
        }
        setupForm.addView(connectBtn)
        setupForm.addView(spaceH(8))

        backBtn = styledButton(
            if (BuildConfig.ALERTS_ONLY) "Back to Price Alerts" else "Back to Live Terminal",
            "#1e293b",
            "#f8fafc"
        ) {
            overlayView.visibility = View.GONE
        }.apply { visibility = View.GONE }
        setupForm.addView(backBtn)
        setupForm.addView(spaceH(12))

        // Samsung Background & Overlay Permissions Section
        setupForm.addView(fieldLabel("Android Permissions (Required When Closed)"))
        permNotifBtn = styledButton("Enable Notifications", "#451a03", "#f8fafc") {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQ_NOTIF_PERM)
            }
        }
        setupForm.addView(permNotifBtn)
        setupForm.addView(spaceH(6))

        permOverlayBtn = styledButton("Enable Appear On Top", "#451a03", "#f8fafc") {
            openOverlayPermissionSettings()
        }
        setupForm.addView(permOverlayBtn)
        setupForm.addView(spaceH(6))

        permBatteryBtn = styledButton("Allow Background Run", "#1e293b", "#f8fafc") {
            requestBatteryExemption()
        }
        setupForm.addView(permBatteryBtn)
        setupForm.addView(spaceH(12))

        setupForm.addView(fieldLabel("Notifications, Popup & Sound Toggles"))
        liveBarCheck = styledCheck(
            if (BuildConfig.ALERTS_ONLY) "Samsung Big Price Alerts Panel (Watchlist & Targets)"
            else "Samsung Big Trade Notification Bar (Ongoing Live P/L)"
        ) { saveTogglePrefs() }
        alertRingCheck = styledCheck("System Alarm Ringtone on Price Alert (Bypasses Silent)") { saveTogglePrefs() }
        alertPopupCheck = styledCheck("Modern Floating Popup & Heads-Up on Price Alert") { saveTogglePrefs() }
        tradeSoundCheck = styledCheck(
            if (BuildConfig.ALERTS_ONLY) "Connection Status Sound Chime"
            else "Order, Breakeven & Auto-Trail Sound Cues"
        ) { saveTogglePrefs() }
        setupForm.addView(liveBarCheck)
        setupForm.addView(alertRingCheck)
        setupForm.addView(alertPopupCheck)
        setupForm.addView(tradeSoundCheck)
        setupForm.addView(spaceH(10))

        setupForm.addView(fieldLabel("Test Sounds & Modern Popup"))
        val soundRow = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            )
        }
        if (!BuildConfig.ALERTS_ONLY) {
            soundRow.addView(
                styledButton("Order", "#161f32", "#6ee7b7") { soundEngine.play("order_placed") }.apply {
                    layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                }
            )
            soundRow.addView(spaceW(5))
            soundRow.addView(
                styledButton("Trail", "#161f32", "#7dd3fc") { soundEngine.play("trailing_step") }.apply {
                    layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                }
            )
            soundRow.addView(spaceW(5))
        }
        soundRow.addView(
            styledButton("Test Alert", "#161f32", "#fcd34d") {
                soundEngine.startAlertRing()
                val showedOverlay = AlertOverlayController.showSystemOverlay(
                    context = applicationContext,
                    eventId = 0,
                    symbol = "XAUUSDp",
                    condition = "above",
                    target = 3750.0,
                    trigger = 3750.25,
                    note = "Test Alert Popup",
                    onDismissAction = { soundEngine.stopAlertRing() }
                )
                if (!showedOverlay) {
                    showModernPopupDialog(0, "XAUUSDp", "above", 3750.0, 3750.25, "Test Alert Popup")
                }
            }.apply {
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
        )
        soundRow.addView(spaceW(5))
        soundRow.addView(
            styledButton("Stop Ring", "#161f32", "#fca5a5") {
                soundEngine.stopAlertRing()
                AlertOverlayController.dismissSystemOverlay(this)
            }.apply {
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
        )
        setupForm.addView(soundRow)

        container.addView(setupForm)
        scroll.addView(container)
        return scroll
    }

    private fun styledCheck(label: String, onChange: () -> Unit): CheckBox =
        CheckBox(this).apply {
            text = label
            setTextColor(Color.parseColor("#e2e8f0"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            setOnClickListener { onChange() }
        }

    private fun miniHeaderBtn(label: String, onClick: () -> Unit): Button =
        Button(this).apply {
            text = label
            isAllCaps = false
            setTextColor(Color.parseColor("#cbd5e1"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11f)
            background = cardDrawable("#161f32", "#26334d")
            setPadding(dp(8), dp(2), dp(8), dp(2))
            minHeight = 0
            minimumHeight = 0
            minWidth = 0
            minimumWidth = 0
            setOnClickListener { onClick() }
        }

    private fun styledButton(label: String, bgHex: String, textHex: String, onClick: () -> Unit): Button =
        Button(this).apply {
            text = label
            isAllCaps = false
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.parseColor(textHex))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
            background = cardDrawable(bgHex, "#334155")
            setPadding(dp(10), dp(9), dp(10), dp(9))
            setOnClickListener { onClick() }
        }

    private fun styledInput(hintText: String, inputTypeVal: Int): EditText =
        EditText(this).apply {
            hint = hintText
            inputType = inputTypeVal
            setTextColor(Color.parseColor("#f8fafc"))
            setHintTextColor(Color.parseColor("#64748b"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
            background = cardDrawable("#0d1320", "#26334d")
            setPadding(dp(11), dp(9), dp(11), dp(9))
        }

    private fun fieldLabel(textStr: String): TextView =
        TextView(this).apply {
            text = textStr
            setTextColor(Color.parseColor("#94a3b8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, 0, 0, dp(4))
        }

    private fun circleDrawable(hex: String) = GradientDrawable().apply {
        shape = GradientDrawable.OVAL
        setColor(Color.parseColor(hex))
    }

    private fun cardDrawable(bgHex: String, strokeHex: String) = GradientDrawable().apply {
        cornerRadius = dp(10).toFloat()
        setColor(Color.parseColor(bgHex))
        setStroke(dp(1), Color.parseColor(strokeHex))
    }

    private fun dp(v: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v.toFloat(), resources.displayMetrics).toInt()

    private fun spaceH(dpVal: Int) = View(this).apply {
        layoutParams = LinearLayout.LayoutParams(1, dp(dpVal))
    }

    private fun spaceW(dpVal: Int) = View(this).apply {
        layoutParams = LinearLayout.LayoutParams(dp(dpVal), 1)
    }
}
