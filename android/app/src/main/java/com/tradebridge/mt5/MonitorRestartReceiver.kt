package com.tradebridge.mt5

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

class MonitorRestartReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val prefs = context.getSharedPreferences(MainActivity.PREFS_NAME, Context.MODE_PRIVATE)
        val enabled = prefs.getBoolean(MainActivity.KEY_LIVE_BAR, true)
        val token = prefs.getString(MainActivity.KEY_TOKEN, "") ?: ""
        val baseUrl = prefs.getString(MainActivity.KEY_ACTIVE_BASE_URL, "") ?: ""
        if (enabled && token.isNotBlank() && baseUrl.isNotBlank()) {
            try {
                TradeMonitorService.start(context.applicationContext, baseUrl, token)
            } catch (_: Exception) {
                // On Android 12+ if battery exemption isn't granted, background FGS restart may throw
            }
        }
    }
}
