package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Build
import android.view.Gravity
import android.view.MotionEvent
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView
import kotlin.math.min

/**
 * Layout comune delle schede popup: sotto l'header A-TEAM FC MARKET, titolo custom,
 * tastiera utilizzabile sui campi di testo.
 */
object AppDialog {
    private val NAME_GOLD = Color.parseColor("#E8C76B")

    /** ScrollView che non supera lo spazio sotto l'header (titolo dialog + bottoni esclusi). */
    class CapScroll(ctx: Context) : ScrollView(ctx) {
        var maxH = Int.MAX_VALUE
            set(v) { if (field != v) { field = v; requestLayout() } }
        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            val size = MeasureSpec.getSize(heightMeasureSpec)
            val mode = MeasureSpec.getMode(heightMeasureSpec)
            val capped = if (maxH == Int.MAX_VALUE) heightMeasureSpec
            else MeasureSpec.makeMeasureSpec(
                if (mode == MeasureSpec.UNSPECIFIED) maxH else min(size, maxH),
                MeasureSpec.AT_MOST)
            super.onMeasure(widthMeasureSpec, capped)
        }
    }

    fun titleView(a: Activity, text: String, px: (Int) -> Int) = TextView(a).apply {
        this.text = text
        gravity = Gravity.CENTER
        setTextColor(NAME_GOLD)
        typeface = Typeface.create("sans-serif-medium", Typeface.BOLD)
        textSize = 17f
        setPadding(px(12), px(12), px(12), px(4))
    }

    /** Ancora la scheda sotto l'intestazione A-TEAM FC MARKET, senza coprirla. */
    fun fitBelowHeader(a: Activity, dialog: AlertDialog, scroll: CapScroll) {
        val w = dialog.window ?: return
        val dens = a.resources.displayMetrics.density
        val gap = (8 * dens).toInt()
        val top = appHeaderBottom(a) + gap
        val bottomInset = systemBottom(a)
        val maxDialogH = a.resources.displayMetrics.heightPixels - top - gap - bottomInset
        val lp = w.attributes
        lp.gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
        lp.y = top
        lp.width = (a.resources.displayMetrics.widthPixels - 24 * dens).toInt()
        lp.height = WindowManager.LayoutParams.WRAP_CONTENT
        w.attributes = lp
        // titolo + bottoni del dialog: il resto è per lo scroll
        scroll.maxH = (maxDialogH - (120 * dens).toInt()).coerceAtLeast((120 * dens).toInt())
        enableIme(dialog)
    }

    /** Consente alla tastiera di aprirsi sui campi EditText del dialog. */
    fun enableIme(dialog: AlertDialog) {
        val w = dialog.window ?: return
        w.clearFlags(WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        w.clearFlags(WindowManager.LayoutParams.FLAG_ALT_FOCUSABLE_IM)
        w.setSoftInputMode(
            WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE or
                WindowManager.LayoutParams.SOFT_INPUT_STATE_HIDDEN
        )
    }

    /** Su tap/focus forza l'IME (alcuni OEM non la aprono da soli nei dialog riposizionati). */
    fun wireIme(field: EditText) {
        field.isFocusable = true
        field.isFocusableInTouchMode = true
        field.setOnFocusChangeListener { v, hasFocus ->
            if (!hasFocus) return@setOnFocusChangeListener
            val imm = v.context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
                ?: return@setOnFocusChangeListener
            v.post { imm.showSoftInput(v, InputMethodManager.SHOW_IMPLICIT) }
        }
        // non consumare il touch: altrimenti selezione/cursore si rompono
        field.setOnTouchListener { v, event ->
            if (event.action == MotionEvent.ACTION_UP) {
                v.requestFocus()
                val imm = v.context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
                imm?.showSoftInput(v, InputMethodManager.SHOW_IMPLICIT)
            }
            false
        }
    }

    private fun appHeaderBottom(a: Activity): Int {
        val root = (a.findViewById<ViewGroup>(android.R.id.content)?.getChildAt(0) as? ViewGroup) ?: return 0
        val header = root.getChildAt(0) ?: return root.paddingTop
        val loc = IntArray(2)
        header.getLocationOnScreen(loc)
        return loc[1] + header.height
    }

    @Suppress("DEPRECATION")
    private fun systemBottom(a: Activity): Int {
        val insets = a.window.decorView.rootWindowInsets ?: return 0
        return if (Build.VERSION.SDK_INT >= 30) {
            insets.getInsets(WindowInsets.Type.systemBars()).bottom
        } else insets.systemWindowInsetBottom
    }
}
