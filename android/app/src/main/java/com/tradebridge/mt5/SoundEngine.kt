package com.tradebridge.mt5

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.VibrationAttributes
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import java.util.concurrent.Executors
import kotlin.math.PI
import kotlin.math.roundToInt
import kotlin.math.sin

class SoundEngine private constructor(private val context: Context) {

    companion object {
        @Volatile
        private var instance: SoundEngine? = null

        fun shared(context: Context): SoundEngine {
            return instance ?: synchronized(this) {
                instance ?: SoundEngine(context.applicationContext).also { instance = it }
            }
        }
    }

    private data class Note(
        val freqHz: Double,
        val startMs: Int,
        val durMs: Int,
        val amplitude: Double = 0.65,
        val harmonicMix: Double = 0.25
    )

    private val executor = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val audioManager = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager
    private val sampleRate = 44100

    @Volatile
    private var mediaPlayer: MediaPlayer? = null

    @Volatile
    private var audioFocusRequest: AudioFocusRequest? = null

    @Volatile
    private var ringLoopActive = false
    private var ringLoopCount = 0
    private var savedAlarmVol: Int? = null

    private val ringVibrationRunnable = object : Runnable {
        override fun run() {
            if (!ringLoopActive) return
            ringLoopCount += 1
            if (ringLoopCount > 24) {
                stopAlertRing()
                return
            }
            vibratePattern(longArrayOf(0, 400, 180, 400))
            // Fallback loud synthesized chime only if MediaPlayer could not load system ringtone/alarm
            if (mediaPlayer == null) {
                executor.execute {
                    playSynthesized(
                        listOf(
                            Note(1046.50, 0, 145, 0.85, 0.35),
                            Note(1318.51, 135, 145, 0.85, 0.35),
                            Note(1046.50, 290, 145, 0.85, 0.35),
                            Note(1567.98, 430, 280, 0.90, 0.35)
                        ),
                        bypassSilent = true
                    )
                }
            }
            mainHandler.postDelayed(this, 1400L)
        }
    }

    private fun resolveSystemAlertUri(): Uri? {
        return try {
            RingtoneManager.getActualDefaultRingtoneUri(context, RingtoneManager.TYPE_ALARM)
        } catch (_: Exception) {
            null
        }
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)
    }

    private fun streamRatio(streamType: Int): Float {
        return try {
            val max = audioManager.getStreamMaxVolume(streamType)
            if (max <= 0) 0f else audioManager.getStreamVolume(streamType).toFloat() / max.toFloat()
        } catch (_: Exception) {
            0f
        }
    }

    private fun ensureAlarmAudible() {
        try {
            val cur = audioManager.getStreamVolume(AudioManager.STREAM_ALARM)
            val max = audioManager.getStreamMaxVolume(AudioManager.STREAM_ALARM)
            if (max > 0) {
                // Match the highest active system sound intensity (alarm, ring, media,
                // notification, system) using normalized ratios, and enforce an 85%
                // audible floor so Price Alerts ring loudly even in Silent/Vibrate mode.
                val highestRatio = maxOf(
                    0.85f,
                    streamRatio(AudioManager.STREAM_ALARM),
                    streamRatio(AudioManager.STREAM_RING),
                    streamRatio(AudioManager.STREAM_MUSIC),
                    streamRatio(AudioManager.STREAM_NOTIFICATION),
                    streamRatio(AudioManager.STREAM_SYSTEM)
                ).coerceIn(0.85f, 1.0f)
                val targetVol = maxOf(1, (max * highestRatio).roundToInt()).coerceAtMost(max)
                if (targetVol > cur) {
                    if (savedAlarmVol == null) savedAlarmVol = cur
                    audioManager.setStreamVolume(AudioManager.STREAM_ALARM, targetVol, 0)
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun restoreAlarmVolume() {
        val prev = savedAlarmVol ?: return
        savedAlarmVol = null
        try {
            audioManager.setStreamVolume(AudioManager.STREAM_ALARM, prev, 0)
        } catch (_: Exception) {
        }
    }

    private fun requestAlarmFocus(attrs: AudioAttributes) {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                val req = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                    .setAudioAttributes(attrs)
                    .build()
                audioManager.requestAudioFocus(req)
                audioFocusRequest = req
            }
        } catch (_: Exception) {
        }
    }

    private fun abandonAlarmFocus() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                audioFocusRequest?.let { audioManager.abandonAudioFocusRequest(it) }
                audioFocusRequest = null
            }
        } catch (_: Exception) {
        }
    }

    fun startAlertRing() {
        mainHandler.post {
            if (ringLoopActive) return@post
            ringLoopActive = true
            ringLoopCount = 0

            val attrs = AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_ALARM)
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()

            ensureAlarmAudible()
            requestAlarmFocus(attrs)

            val uri = resolveSystemAlertUri()
            if (uri != null) {
                try {
                    val mp = MediaPlayer().apply {
                        setAudioAttributes(attrs)
                        setDataSource(context, uri)
                        isLooping = true
                        setVolume(1.0f, 1.0f)
                        setOnErrorListener { failedPlayer, _, _ ->
                            try {
                                failedPlayer.release()
                            } catch (_: Exception) {
                            }
                            if (mediaPlayer === failedPlayer) {
                                mediaPlayer = null
                            }
                            true
                        }
                        prepare()
                        start()
                    }
                    mediaPlayer = mp
                } catch (_: Exception) {
                    mediaPlayer = null
                }
            }

            mainHandler.removeCallbacks(ringVibrationRunnable)
            mainHandler.post(ringVibrationRunnable)
        }
    }

    fun stopAlertRing() {
        mainHandler.post {
            ringLoopActive = false
            mainHandler.removeCallbacks(ringVibrationRunnable)
            try {
                mediaPlayer?.let {
                    if (it.isPlaying) it.stop()
                    it.release()
                }
            } catch (_: Exception) {
            }
            mediaPlayer = null
            abandonAlarmFocus()
            restoreAlarmVolume()
        }
    }

    fun isRinging(): Boolean = ringLoopActive

    fun play(eventType: String) {
        val (notes, vibMs) = when (eventType) {
            "connected" -> listOf(
                Note(587.33, 0, 95, 0.52),
                Note(880.00, 80, 175, 0.60)
            ) to 30L
            "order_placed" -> listOf(
                Note(523.25, 0, 80, 0.62),
                Note(659.25, 65, 80, 0.66),
                Note(783.99, 130, 155, 0.72)
            ) to 45L
            "order_error" -> listOf(
                Note(220.00, 0, 120, 0.75, 0.45),
                Note(164.81, 125, 170, 0.78, 0.45)
            ) to 95L
            "position_updated" -> listOf(
                Note(880.00, 0, 85, 0.56)
            ) to 20L
            "breakeven_locked" -> listOf(
                Note(698.46, 0, 85, 0.65),
                Note(880.00, 75, 150, 0.72)
            ) to 40L
            "trailing_step" -> listOf(
                Note(659.25, 0, 70, 0.52),
                Note(987.77, 60, 130, 0.60)
            ) to 25L
            "profit_close" -> listOf(
                Note(783.99, 0, 85, 0.68),
                Note(1046.50, 75, 190, 0.74)
            ) to 50L
            "loss_close" -> listOf(
                Note(329.63, 0, 100, 0.58),
                Note(261.63, 90, 150, 0.58)
            ) to 45L
            else -> listOf(
                Note(740.00, 0, 85, 0.52)
            ) to 20L
        }

        vibrate(vibMs)
        executor.execute {
            playSynthesized(notes, bypassSilent = true)
        }
    }

    fun vibrate(ms: Long) {
        if (ms <= 0) return
        try {
            val vib = getVibrator()
            if (vib != null && vib.hasVibrator()) {
                vib.vibrate(VibrationEffect.createOneShot(ms, VibrationEffect.DEFAULT_AMPLITUDE))
            }
        } catch (_: Exception) {
        }
    }

    private fun vibratePattern(pattern: LongArray) {
        try {
            val vib = getVibrator()
            if (vib != null && vib.hasVibrator()) {
                val effect = VibrationEffect.createWaveform(pattern, -1)
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    val va = VibrationAttributes.Builder()
                        .setUsage(VibrationAttributes.USAGE_ALARM)
                        .build()
                    vib.vibrate(effect, va)
                } else {
                    @Suppress("DEPRECATION")
                    val attrs = AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_ALARM)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                        .build()
                    @Suppress("DEPRECATION")
                    vib.vibrate(effect, attrs)
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun getVibrator(): Vibrator? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val vm = context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
            vm?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
        }
    }

    private fun playSynthesized(notes: List<Note>, bypassSilent: Boolean) {
        if (notes.isEmpty()) return
        val totalMs = notes.maxOf { it.startMs + it.durMs } + 25
        val totalSamples = (totalMs * sampleRate) / 1000
        val mix = DoubleArray(totalSamples)

        for (note in notes) {
            val startSample = (note.startMs * sampleRate) / 1000
            val durSamples = (note.durMs * sampleRate) / 1000
            val attackSamples = (0.010 * sampleRate).toInt().coerceAtLeast(1)
            for (i in 0 until durSamples) {
                val idx = startSample + i
                if (idx >= totalSamples) break
                val t = i.toDouble() / sampleRate
                val env = when {
                    i < attackSamples -> i.toDouble() / attackSamples
                    else -> {
                        val rem = (durSamples - i).toDouble() / (durSamples - attackSamples).coerceAtLeast(1)
                        rem * rem
                    }
                }
                val fundamental = sin(2.0 * PI * note.freqHz * t)
                val overtone = sin(2.0 * PI * (note.freqHz * 2.0) * t) * note.harmonicMix
                mix[idx] += (fundamental + overtone) * note.amplitude * env
            }
        }

        val pcm = ShortArray(totalSamples)
        for (i in 0 until totalSamples) {
            val clamped = mix[i].coerceIn(-0.98, 0.98)
            pcm[i] = (clamped * Short.MAX_VALUE).toInt().toShort()
        }

        try {
            val attrs = AudioAttributes.Builder()
                .setUsage(
                    if (bypassSilent) AudioAttributes.USAGE_ALARM
                    else AudioAttributes.USAGE_ASSISTANCE_SONIFICATION
                )
                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                .build()
            val format = AudioFormat.Builder()
                .setSampleRate(sampleRate)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .build()
            val track = AudioTrack.Builder()
                .setAudioAttributes(attrs)
                .setAudioFormat(format)
                .setBufferSizeInBytes(pcm.size * 2)
                .setTransferMode(AudioTrack.MODE_STATIC)
                .build()
            track.write(pcm, 0, pcm.size)
            track.play()
            mainHandler.postDelayed({
                try {
                    track.stop()
                    track.release()
                } catch (_: Exception) {
                }
            }, totalMs.toLong() + 120L)
        } catch (_: Exception) {
        }
    }
}
