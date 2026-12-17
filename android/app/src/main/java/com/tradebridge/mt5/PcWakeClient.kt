package com.tradebridge.mt5

import android.content.Context
import android.net.wifi.WifiManager
import okhttp3.Dns
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.util.concurrent.TimeUnit

data class DiscoveredHost(
    val pcName: String,
    val ip: String,
    val remoteUrl: String,
    val agentPort: Int,
    val bridgePort: Int
)

data class WakeResult(
    val ok: Boolean,
    val unauthorized: Boolean = false,
    val baseUrl: String = "",
    val viaRemote: Boolean = false,
    val mt5Connected: Boolean = false,
    val statusMessage: String = "",
    val discoveredLanIp: String = ""
)

object PcWakeClient {

    const val DEFAULT_REMOTE_URL = "https://trade.dilulabs.space"

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()

    private val ipv4FirstDns = object : Dns {
        override fun lookup(hostname: String): List<InetAddress> {
            return Dns.SYSTEM.lookup(hostname).sortedBy { if (it is Inet4Address) 0 else 1 }
        }
    }

    private val fastClient = OkHttpClient.Builder()
        .dns(ipv4FirstDns)
        .connectTimeout(1200, TimeUnit.MILLISECONDS)
        .readTimeout(2500, TimeUnit.MILLISECONDS)
        .build()

    private val wakeClient = OkHttpClient.Builder()
        .dns(ipv4FirstDns)
        .connectTimeout(5000, TimeUnit.MILLISECONDS)
        .readTimeout(22000, TimeUnit.MILLISECONDS)
        .writeTimeout(5000, TimeUnit.MILLISECONDS)
        .build()

    val sharedWsClient = OkHttpClient.Builder()
        .dns(ipv4FirstDns)
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(15, TimeUnit.SECONDS)
        .build()

    fun normalizeBaseUrl(raw: String, defaultPort: Int = 8766): String {
        val trimmed = raw.trim().trimEnd('/')
        if (trimmed.isBlank()) return ""
        return if (trimmed.startsWith("http://") || trimmed.startsWith("https://")) {
            trimmed
        } else if (trimmed.contains(":")) {
            "http://$trimmed"
        } else if (trimmed.any { it.isLetter() }) {
            "https://$trimmed"
        } else {
            "http://$trimmed:$defaultPort"
        }
    }

    fun discoverPcOnWifi(context: Context, discoveryPort: Int = 8767, timeoutMs: Int = 1100): DiscoveredHost? {
        val wifi = context.applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager
        val lock = wifi?.createMulticastLock("tradebridge_discover")
        try {
            lock?.setReferenceCounted(false)
            lock?.acquire()
            DatagramSocket().use { socket ->
                socket.broadcast = true
                socket.soTimeout = timeoutMs
                val payload = "TRADE_BRIDGE_DISCOVER".toByteArray(Charsets.UTF_8)

                val targets = mutableListOf(InetAddress.getByName("255.255.255.255"))
                @Suppress("DEPRECATION")
                val dhcpIp = wifi?.connectionInfo?.ipAddress ?: 0
                if (dhcpIp != 0) {
                    val b0 = dhcpIp and 0xFF
                    val b1 = (dhcpIp shr 8) and 0xFF
                    val b2 = (dhcpIp shr 16) and 0xFF
                    targets.add(InetAddress.getByName("$b0.$b1.$b2.255"))
                }

                for (target in targets) {
                    try {
                        val packet = DatagramPacket(payload, payload.size, target, discoveryPort)
                        socket.send(packet)
                    } catch (_: Exception) {
                    }
                }

                val buf = ByteArray(1024)
                val reply = DatagramPacket(buf, buf.size)
                socket.receive(reply)
                val text = String(reply.data, 0, reply.length, Charsets.UTF_8)
                val json = JSONObject(text)
                if (json.optString("service") == "trade-bridge-host") {
                    val ip = json.optString("ip").ifBlank { reply.address.hostAddress ?: "" }
                    if (ip.isNotBlank()) {
                        return DiscoveredHost(
                            pcName = json.optString("pc_name", "Trading PC"),
                            ip = ip,
                            remoteUrl = json.optString("remote_url", DEFAULT_REMOTE_URL),
                            agentPort = json.optInt("agent_port", 8766),
                            bridgePort = json.optInt("bridge_port", 8765)
                        )
                    }
                }
            }
        } catch (_: Exception) {
        } finally {
            try {
                if (lock?.isHeld == true) lock.release()
            } catch (_: Exception) {
            }
        }
        return null
    }

    fun authenticatePin(
        lanHost: String,
        remoteUrl: String,
        agentPort: Int,
        bridgePort: Int,
        pin: String
    ): Pair<String?, String> {
        val candidates = mutableListOf<String>()
        if (lanHost.isNotBlank()) {
            val baseLan = normalizeBaseUrl(lanHost, agentPort)
            candidates.add("$baseLan/agent/auth")
            if (!lanHost.contains(":")) {
                candidates.add("http://$lanHost:$bridgePort/api/auth/verify")
            }
        }
        val normRemote = normalizeBaseUrl(remoteUrl, 443)
        if (normRemote.isNotBlank()) {
            candidates.add("$normRemote/agent/auth")
        }

        val body = JSONObject().put("pin", pin).toString()
        for (url in candidates) {
            try {
                val (code, text) = postJson(wakeClient, url, body, null)
                if (code == 200) {
                    val token = JSONObject(text).optString("token")
                    if (token.isNotBlank()) {
                        return token to "Authenticated"
                    }
                } else if (code == 401 || code == 429) {
                    val detail = runCatching { JSONObject(text).optString("detail") }.getOrDefault("")
                    return null to (detail.ifBlank { "Wrong PIN" })
                }
            } catch (_: Exception) {
            }
        }
        return null to "Cannot reach PC over Wi-Fi or $normRemote"
    }

    fun wakeBestPath(
        context: Context,
        lanHost: String,
        remoteUrl: String,
        agentPort: Int,
        token: String
    ): WakeResult {
        // 1. Try saved LAN IP first (~1ms ping on Wi-Fi)
        var resolvedLan = lanHost
        if (resolvedLan.isNotBlank()) {
            val lanBase = normalizeBaseUrl(resolvedLan, agentPort)
            if (isPingAlive(lanBase)) {
                val r = wakeTarget(lanBase, token, viaRemote = false)
                if (r.ok || r.unauthorized) return r
            }
        }

        // 2. Try UDP Wi-Fi Auto-Discovery in case PC's local IP changed
        val disc = discoverPcOnWifi(context)
        if (disc != null) {
            resolvedLan = disc.ip
            val discBase = "http://${disc.ip}:${disc.agentPort}"
            val r = wakeTarget(discBase, token, viaRemote = false)
            if (r.ok || r.unauthorized) return r.copy(discoveredLanIp = disc.ip)
        }

        // 3. Fallback seamlessly to Cloudflare Tunnel domain (e.g. https://trade.dilulabs.space)
        val normRemote = normalizeBaseUrl(remoteUrl, 443)
        if (normRemote.isNotBlank()) {
            val r = wakeTarget(normRemote, token, viaRemote = true)
            if (r.ok || r.unauthorized) return r
            return r
        }

        return WakeResult(
            ok = false,
            statusMessage = "Could not reach PC on Wi-Fi ($resolvedLan) or $remoteUrl"
        )
    }

    private fun isPingAlive(baseUrl: String): Boolean {
        return try {
            val req = Request.Builder().url("$baseUrl/agent/ping").get().build()
            fastClient.newCall(req).execute().use { it.code == 200 }
        } catch (_: Exception) {
            false
        }
    }

    private fun wakeTarget(baseUrl: String, token: String, viaRemote: Boolean): WakeResult {
        try {
            val (code, text) = postJson(wakeClient, "$baseUrl/agent/wake", "{}", token)
            if (code == 200) {
                val json = JSONObject(text)
                val ok = json.optBoolean("ok", false)
                return WakeResult(
                    ok = ok,
                    baseUrl = baseUrl,
                    viaRemote = viaRemote,
                    mt5Connected = json.optBoolean("mt5_connected", false),
                    statusMessage = json.optString("status_message", "Trade Bridge Ready")
                )
            } else if (code == 401) {
                return WakeResult(ok = false, unauthorized = true, statusMessage = "PIN / Token rejected")
            } else {
                return WakeResult(ok = false, statusMessage = "Wake failed (HTTP $code) at $baseUrl")
            }
        } catch (e: Exception) {
            return WakeResult(
                ok = false,
                statusMessage = "Unreachable at $baseUrl (${e.javaClass.simpleName})"
            )
        }
    }

    fun isBridgeHealthy(baseUrl: String, token: String): Boolean {
        if (baseUrl.isBlank()) return false
        return try {
            val req = Request.Builder()
                .url("$baseUrl/api/health")
                .header("X-Bridge-Token", token)
                .get()
                .build()
            fastClient.newCall(req).execute().use { it.code == 200 }
        } catch (_: Exception) {
            false
        }
    }

    fun acknowledgeAlert(baseUrl: String, token: String, eventId: Int) {
        if (baseUrl.isBlank()) return
        try {
            postJson(fastClient, "$baseUrl/api/alerts/events/$eventId/ack", "{}", token)
        } catch (_: Exception) {
        }
    }

    private fun postJson(
        client: OkHttpClient,
        url: String,
        body: String,
        token: String?
    ): Pair<Int, String> {
        val builder = Request.Builder()
            .url(url)
            .post(body.toRequestBody(jsonMedia))
        if (!token.isNullOrBlank()) {
            builder.header("X-Bridge-Token", token)
        }
        client.newCall(builder.build()).execute().use { resp ->
            val text = resp.body?.string() ?: ""
            return resp.code to text
        }
    }
}
