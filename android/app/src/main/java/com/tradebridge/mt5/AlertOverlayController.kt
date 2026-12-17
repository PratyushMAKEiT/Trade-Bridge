package com.tradebridge.mt5

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

object AlertOverlayController {

    private val mainHandler = Handler(Looper.getMainLooper())
    private var currentOverlay: View? = null

    fun buildModernAlertCard(
        context: Context,
        symbol: String,
        condition: String,
        target: Double,
        trigger: Double,
        note: String,
        onOpenApp: () -> Unit,
        onDismiss: () -> Unit
    ): View {
        fun dp(v: Int): Int = TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            v.toFloat(),
            context.resources.displayMetrics
        ).toInt()

        fun rounded(bgHex: String, strokeHex: String?, radiusDp: Int, strokeDp: Int = 1): GradientDrawable =
            GradientDrawable().apply {
                cornerRadius = dp(radiusDp).toFloat()
                setColor(Color.parseColor(bgHex))
                if (strokeHex != null) {
                    setStroke(dp(strokeDp), Color.parseColor(strokeHex))
                }
            }

        val backdrop = FrameLayout(context).apply {
            setBackgroundColor(Color.parseColor("#CC020617"))
            setPadding(dp(20), dp(24), dp(20), dp(24))
        }

        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            background = rounded("#111827", "#f59e0b", 22, 2)
            setPadding(dp(20), dp(20), dp(20), dp(18))
            elevation = dp(16).toFloat()
        }

        // Top Pill Badge
        val badgeRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val badge = TextView(context).apply {
            text = "🔔  PRICE ALERT TRIGGERED"
            setTextColor(Color.parseColor("#fde68a"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 11.5f)
            typeface = Typeface.DEFAULT_BOLD
            letterSpacing = 0.06f
            background = rounded("#451a03", "#f59e0b", 999, 1)
            setPadding(dp(12), dp(5), dp(12), dp(5))
        }
        badgeRow.addView(badge)
        card.addView(badgeRow)

        // Symbol & Direction
        val isAbove = condition == "above"
        val symText = TextView(context).apply {
            text = symbol
            setTextColor(Color.parseColor("#ffffff"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 28f)
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, dp(12), 0, dp(2))
        }
        card.addView(symText)

        val condText = TextView(context).apply {
            text = when (condition) {
                "above" -> "Crossed ABOVE target price"
                "below" -> "Crossed BELOW target price"
                else -> "Target price reached"
            }
            setTextColor(Color.parseColor(if (isAbove) "#34d399" else "#f87171"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
            typeface = Typeface.DEFAULT_BOLD
        }
        card.addView(condText)

        // Price Comparison Box
        val priceGrid = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            background = rounded("#0b101c", "#26334d", 14, 1)
            setPadding(dp(14), dp(12), dp(14), dp(12))
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(14)
            }
        }

        val targetCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        targetCol.addView(TextView(context).apply {
            text = "TARGET"
            setTextColor(Color.parseColor("#94a3b8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
            typeface = Typeface.DEFAULT_BOLD
        })
        targetCol.addView(TextView(context).apply {
            text = target.toString()
            setTextColor(Color.parseColor("#f8fafc"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
            typeface = Typeface.DEFAULT_BOLD
        })
        priceGrid.addView(targetCol)

        val hitCol = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.END
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        hitCol.addView(TextView(context).apply {
            text = "TRIGGERED AT"
            setTextColor(Color.parseColor("#94a3b8"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 10.5f)
            typeface = Typeface.DEFAULT_BOLD
        })
        hitCol.addView(TextView(context).apply {
            text = trigger.toString()
            setTextColor(Color.parseColor("#fbbf24"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
            typeface = Typeface.DEFAULT_BOLD
        })
        priceGrid.addView(hitCol)
        card.addView(priceGrid)

        if (note.isNotBlank()) {
            val noteBox = TextView(context).apply {
                text = "Note: $note"
                setTextColor(Color.parseColor("#cbd5e1"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13f)
                background = rounded("#161f32", "#26334d", 10, 1)
                setPadding(dp(12), dp(9), dp(12), dp(9))
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply {
                    topMargin = dp(10)
                }
            }
            card.addView(noteBox)
        }

        // Action Buttons
        val btnRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(16)
            }
        }

        val openBtn = Button(context).apply {
            text = "Open Terminal"
            isAllCaps = false
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.parseColor("#e2e8f0"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
            background = rounded("#1e293b", "#3b4f75", 12, 1)
            setPadding(dp(10), dp(12), dp(10), dp(12))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 0.9f).apply {
                rightMargin = dp(8)
            }
            setOnClickListener { onOpenApp() }
        }

        val dismissBtn = Button(context).apply {
            text = "DISMISS & STOP"
            isAllCaps = false
            typeface = Typeface.DEFAULT_BOLD
            setTextColor(Color.parseColor("#090d16"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
            background = rounded("#f59e0b", "#fbbf24", 12, 1)
            setPadding(dp(10), dp(12), dp(10), dp(12))
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1.1f)
            setOnClickListener { onDismiss() }
        }

        btnRow.addView(openBtn)
        btnRow.addView(dismissBtn)
        card.addView(btnRow)

        val lp = FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.WRAP_CONTENT,
            Gravity.CENTER
        )
        backdrop.addView(card, lp)
        return backdrop
    }

    private fun removeCurrentOverlayNow(context: Context) {
        val view = currentOverlay ?: return
        try {
            val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
            wm.removeViewImmediate(view)
        } catch (_: Exception) {
        }
        currentOverlay = null
    }

    fun showSystemOverlay(
        context: Context,
        eventId: Int,
        symbol: String,
        condition: String,
        target: Double,
        trigger: Double,
        note: String,
        onDismissAction: (Int) -> Unit
    ): Boolean {
        if (!Settings.canDrawOverlays(context)) return false
        mainHandler.post {
            // Remove synchronously on mainHandler BEFORE adding the new view
            // so the new overlay is not torn down by a trailing dismiss runnable.
            removeCurrentOverlayNow(context)
            try {
                val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
                val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
                } else {
                    @Suppress("DEPRECATION")
                    WindowManager.LayoutParams.TYPE_PHONE
                }
                @Suppress("DEPRECATION")
                val overlayFlags = WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                    WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON or
                    WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON or
                    WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                val params = WindowManager.LayoutParams(
                    WindowManager.LayoutParams.MATCH_PARENT,
                    WindowManager.LayoutParams.MATCH_PARENT,
                    type,
                    overlayFlags,
                    PixelFormat.TRANSLUCENT
                ).apply {
                    gravity = Gravity.CENTER
                }

                val view = buildModernAlertCard(
                    context = context,
                    symbol = symbol,
                    condition = condition,
                    target = target,
                    trigger = trigger,
                    note = note,
                    onOpenApp = {
                        dismissSystemOverlay(context)
                        onDismissAction(eventId)
                        context.startActivity(
                            Intent(context, MainActivity::class.java).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                            }
                        )
                    },
                    onDismiss = {
                        dismissSystemOverlay(context)
                        onDismissAction(eventId)
                    }
                )
                wm.addView(view, params)
                currentOverlay = view
            } catch (_: Exception) {
                currentOverlay = null
            }
        }
        return true
    }

    fun dismissSystemOverlay(context: Context) {
        mainHandler.post {
            removeCurrentOverlayNow(context)
        }
    }
}
