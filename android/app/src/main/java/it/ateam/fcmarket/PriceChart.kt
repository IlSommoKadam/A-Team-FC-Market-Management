package it.ateam.fcmarket

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow

/** Grafico del prezzo con griglia, settori colorati e linee target compra/vendi.
 *  Toccando (o trascinando) mostra data e prezzo del punto più vicino. */
class PriceChart(
    ctx: Context,
    private val allPoints: List<Pair<Double, Long>>,
    private val buy: Long?,
    private val sell: Long?,
) : View(ctx) {
    companion object {
        /** Periodi dei bottoni sopra il grafico (secondi, etichetta). Il server manda 7 giorni. */
        val RANGES = listOf(86400L to "24h", 3 * 86400L to "3gg", 7 * 86400L to "7gg")
        const val DEFAULT_RANGE = 7 * 86400L

        /** Riga di bottoni 24h / 3gg / 7gg che cambia il periodo del grafico; [onChange] riceve i punti mostrati. */
        fun rangeBar(chart: PriceChart, onChange: (List<Pair<Double, Long>>) -> Unit = {}): LinearLayout {
            val ctx = chart.context
            val dp = ctx.resources.displayMetrics.density
            val bar = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(0, (2 * dp).toInt(), 0, (4 * dp).toInt())
            }
            val btns = RANGES.map { (sec, label) ->
                TextView(ctx).apply {
                    text = label; textSize = 12.5f; gravity = Gravity.CENTER
                    typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
                    setPadding((14 * dp).toInt(), (5 * dp).toInt(), (14 * dp).toInt(), (5 * dp).toInt())
                    tag = sec
                }
            }
            fun mark() = btns.forEach { b ->
                if (b.tag == chart.range) b.styleAsButton()
                else {
                    b.background = GradientDrawable().apply {
                        setColor(ctx.getColor(R.color.chip)); cornerRadius = 10 * dp
                        setStroke(dp.toInt().coerceAtLeast(1), Color.argb(0x29, 255, 255, 255))
                    }
                    b.setTextColor(ctx.getColor(R.color.muted))
                }
            }
            btns.forEachIndexed { i, b ->
                b.setOnClickListener {
                    chart.range = b.tag as Long
                    mark()
                    onChange(chart.points)
                }
                bar.addView(b, LinearLayout.LayoutParams(-2, -2).apply { if (i > 0) marginStart = (6 * dp).toInt() })
            }
            mark()
            return bar
        }
    }

    /** Punti del periodo scelto; 7gg senza punti recenti (Futbin) = gli ultimi disponibili. */
    var points: List<Pair<Double, Long>> = inRange(DEFAULT_RANGE)
        private set

    /** Periodo mostrato in secondi (ultime 24h, 3gg, 7gg). */
    var range = DEFAULT_RANGE
        set(v) {
            field = v
            points = inRange(v)
            selected = -1
            invalidate()
        }

    private fun inRange(sec: Long): List<Pair<Double, Long>> {
        val since = System.currentTimeMillis() / 1000.0 - sec
        return allPoints.filter { it.first >= since }.let { if (it.size < 2 && sec >= DEFAULT_RANGE) allPoints else it }
    }

    private val dp = ctx.resources.displayMetrics.density
    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = ctx.getColor(R.color.accent_light)
        style = Paint.Style.STROKE
        strokeWidth = 2.5f * dp
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val gridH = Paint().apply {
        color = Color.argb(55, 255, 255, 255)
        strokeWidth = dp
    }
    private val gridV = Paint().apply {
        color = Color.argb(40, 255, 255, 255)
        strokeWidth = dp
    }
    private val axisText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(200, 220, 230, 240)
        textSize = 10 * dp
    }
    private val labelText = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        textSize = 11.5f * dp
        typeface = android.graphics.Typeface.DEFAULT_BOLD
    }
    private val labelBg = Paint(Paint.ANTI_ALIAS_FLAG)
    private val labelBorder = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.2f * dp
    }
    private val sectorBuy = Paint().apply { color = Color.argb(38, 52, 211, 153) }
    private val sectorMid = Paint().apply { color = Color.argb(22, 96, 165, 250) }
    private val sectorSell = Paint().apply { color = Color.argb(38, 251, 191, 36) }
    private val buyColor = Color.parseColor("#34D399")
    private val sellColor = Color.parseColor("#FBBF24")

    private val cross = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.argb(170, 255, 255, 255)
        strokeWidth = dp
        pathEffect = DashPathEffect(floatArrayOf(4 * dp, 3 * dp), 0f)
    }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = ctx.getColor(R.color.accent_light) }
    private val dotRing = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE
        style = Paint.Style.STROKE
        strokeWidth = 1.5f * dp
    }

    /** Punto selezionato col dito (indice in points), -1 = nessuno. */
    private var selected = -1
    private var plotLeft = 0f
    private var plotRight = 0f

    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (points.size < 2) return false
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN, MotionEvent.ACTION_MOVE -> {
                // il dialogo scorre in verticale: finché il dito è sul grafico lo teniamo noi
                parent?.requestDisallowInterceptTouchEvent(true)
                val t0 = points.first().first
                val t1 = points.last().first
                val f = ((e.x - plotLeft) / maxOf(plotRight - plotLeft, 1f)).coerceIn(0f, 1f)
                val t = t0 + (t1 - t0) * f
                val i = points.indices.minBy { abs(points[it].first - t) }
                if (i != selected) {
                    selected = i
                    invalidate()
                }
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                parent?.requestDisallowInterceptTouchEvent(false)
                if (e.actionMasked == MotionEvent.ACTION_UP) performClick()
                return true // il tooltip resta: si sposta al prossimo tocco
            }
        }
        return super.onTouchEvent(e)
    }

    override fun performClick(): Boolean = super.performClick()

    private fun dashed(c: Int) = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = c
        style = Paint.Style.STROKE
        strokeWidth = 1.8f * dp
        pathEffect = DashPathEffect(floatArrayOf(7 * dp, 4 * dp), 0f)
    }

    override fun onDraw(canvas: Canvas) {
        if (points.size < 2) {
            val msg = if (range <= 86400) "Nessun prezzo nelle ultime 24 ore" else "Nessun prezzo negli ultimi ${range / 86400} giorni"
            val p = Paint(axisText).apply { textAlign = Paint.Align.CENTER; textSize = 12 * dp }
            canvas.drawText(msg, width / 2f, height / 2f, p)
            return
        }
        val values = points.map { it.second } + listOfNotNull(buy, sell)

        var lo = values.min().toDouble()
        var hi = values.max().toDouble()
        val pad = maxOf((hi - lo) * .08, hi * .01, 1.0)
        lo -= pad
        hi += pad

        // spazio per ordinate a sinistra e date in basso
        val left = 48 * dp
        val right = width - 6 * dp
        val top = 8 * dp
        val bottom = height - 18 * dp
        if (right <= left || bottom <= top) return
        plotLeft = left
        plotRight = right

        val t0 = points.first().first
        val t1 = points.last().first
        val x = { t: Double -> (left + (t - t0) / maxOf(t1 - t0, 1.0) * (right - left)).toFloat() }
        val y = { v: Double -> (bottom - (v - lo) / (hi - lo) * (bottom - top)).toFloat() }

        drawSectors(canvas, left, right, top, bottom, y)
        drawOrdinateGrid(canvas, left, right, top, bottom, lo, hi, y)
        drawAbscissaGrid(canvas, top, bottom, t0, t1, x)

        val path = Path()
        points.forEachIndexed { i, (t, v) ->
            if (i == 0) path.moveTo(x(t), y(v.toDouble())) else path.lineTo(x(t), y(v.toDouble()))
        }
        canvas.drawPath(path, line)

        drawTargets(canvas, left, right, top, bottom, y)
        if (selected in points.indices) drawSelection(canvas, left, right, top, bottom, x, y)
    }

    /** Linea verticale sul punto toccato + fumetto con data/ora e prezzo. */
    private fun drawSelection(
        canvas: Canvas,
        left: Float,
        right: Float,
        top: Float,
        bottom: Float,
        x: (Double) -> Float,
        y: (Double) -> Float,
    ) {
        val (t, v) = points[selected]
        val px = x(t)
        val py = y(v.toDouble())
        canvas.drawLine(px, top, px, bottom, cross)
        canvas.drawCircle(px, py, 4.5f * dp, dot)
        canvas.drawCircle(px, py, 4.5f * dp, dotRing)

        val date = SimpleDateFormat("EEE dd/MM HH:mm", Locale.ITALY).format(Date((t * 1000).toLong()))
        val price = Api.coins(v)
        val small = Paint(axisText).apply { textSize = 10.5f * dp; color = Color.argb(220, 220, 230, 240) }
        val big = Paint(labelText).apply { textSize = 13f * dp; color = Color.WHITE }
        val padH = 7 * dp
        val padV = 5 * dp
        val w = maxOf(small.measureText(date), big.measureText(price)) + padH * 2
        val h = small.textSize + big.textSize + padV * 2 + 2 * dp
        // fumetto sopra il punto se c'è posto, altrimenti sotto; sempre dentro il grafico
        val rl = (px - w / 2).coerceIn(left + 2 * dp, maxOf(left + 2 * dp, right - w - 2 * dp))
        val above = py - h - 10 * dp >= top
        val rt = if (above) py - h - 10 * dp else minOf(py + 10 * dp, bottom - h)
        val rect = RectF(rl, rt, rl + w, rt + h)
        labelBg.color = Color.argb(240, 18, 24, 34)
        labelBorder.color = dot.color
        canvas.drawRoundRect(rect, 6 * dp, 6 * dp, labelBg)
        canvas.drawRoundRect(rect, 6 * dp, 6 * dp, labelBorder)
        small.textAlign = Paint.Align.LEFT
        big.textAlign = Paint.Align.LEFT
        canvas.drawText(date, rect.left + padH, rect.top + padV + small.textSize * .85f, small)
        canvas.drawText(price, rect.left + padH, rect.bottom - padV - 1 * dp, big)
    }

    /** Fasce colorate: zona compra (verde), intermedia (blu), zona vendi (ambra). */
    private fun drawSectors(
        canvas: Canvas,
        left: Float,
        right: Float,
        top: Float,
        bottom: Float,
        y: (Double) -> Float,
    ) {
        val buyY = buy?.let { y(it.toDouble()).coerceIn(top, bottom) }
        val sellY = sell?.let { y(it.toDouble()).coerceIn(top, bottom) }
        when {
            buyY != null && sellY != null -> {
                val loY = maxOf(buyY, sellY) // prezzo più basso = y più alto
                val hiY = minOf(buyY, sellY)
                canvas.drawRect(left, loY, right, bottom, sectorBuy)
                canvas.drawRect(left, hiY, right, loY, sectorMid)
                canvas.drawRect(left, top, right, hiY, sectorSell)
            }
            buyY != null -> {
                canvas.drawRect(left, buyY, right, bottom, sectorBuy)
                canvas.drawRect(left, top, right, buyY, sectorMid)
            }
            sellY != null -> {
                canvas.drawRect(left, top, right, sellY, sectorSell)
                canvas.drawRect(left, sellY, right, bottom, sectorMid)
            }
            else -> canvas.drawRect(left, top, right, bottom, sectorMid)
        }
    }

    /** Orizzontali (ordinate) + etichette prezzo a sinistra. */
    private fun drawOrdinateGrid(
        canvas: Canvas,
        left: Float,
        right: Float,
        top: Float,
        bottom: Float,
        lo: Double,
        hi: Double,
        y: (Double) -> Float,
    ) {
        val ticks = niceTicks(lo, hi, 4)
        val label = Paint(axisText).apply { textAlign = Paint.Align.RIGHT }
        for (v in ticks) {
            val yy = y(v)
            if (yy < top - 1 || yy > bottom + 1) continue
            canvas.drawLine(left, yy, right, yy, gridH)
            canvas.drawText(shortCoins(v.toLong()), left - 4 * dp, yy + label.textSize * .35f, label)
        }
        canvas.drawLine(left, top, left, bottom, gridH)
        canvas.drawLine(left, bottom, right, bottom, gridH)
    }

    /** Verticali (ascisse) + date sotto. */
    private fun drawAbscissaGrid(
        canvas: Canvas,
        top: Float,
        bottom: Float,
        t0: Double,
        t1: Double,
        x: (Double) -> Float,
    ) {
        val n = 4
        val fmt = SimpleDateFormat(if (t1 - t0 > 86400) "dd/MM" else "HH:mm", Locale.ITALY)
        for (i in 0..n) {
            val t = t0 + (t1 - t0) * i / n
            val xx = x(t)
            canvas.drawLine(xx, top, xx, bottom, gridV)
            val align = when (i) {
                0 -> Paint.Align.LEFT
                n -> Paint.Align.RIGHT
                else -> Paint.Align.CENTER
            }
            val p = Paint(axisText).apply { textAlign = align }
            canvas.drawText(fmt.format(Date((t * 1000).toLong())), xx, height - 3 * dp, p)
        }
    }

    /** Linee tratteggiate + badge compra/vendi, separati se troppo vicini. */
    private fun drawTargets(
        canvas: Canvas,
        left: Float,
        right: Float,
        top: Float,
        bottom: Float,
        y: (Double) -> Float,
    ) {
        data class Tag(val v: Long, val color: Int, val label: String, var yy: Float)

        val tags = buildList {
            buy?.let { add(Tag(it, buyColor, "compra ≤ ${Api.coins(it)}", y(it.toDouble()))) }
            sell?.let { add(Tag(it, sellColor, "vendi ${Api.coins(it)}", y(it.toDouble()))) }
        }
        if (tags.isEmpty()) return

        // se le due linee sono vicine, sposta i badge in verticale per non sovrapporsi
        if (tags.size == 2) {
            val minGap = 20 * dp
            val a = tags[0]
            val b = tags[1]
            if (abs(a.yy - b.yy) < minGap) {
                val mid = (a.yy + b.yy) / 2
                if (a.yy <= b.yy) {
                    a.yy = (mid - minGap / 2).coerceAtLeast(top + 12 * dp)
                    b.yy = (mid + minGap / 2).coerceAtMost(bottom - 4 * dp)
                } else {
                    b.yy = (mid - minGap / 2).coerceAtLeast(top + 12 * dp)
                    a.yy = (mid + minGap / 2).coerceAtMost(bottom - 4 * dp)
                }
            }
        }

        for (tag in tags) {
            val lineY = y(tag.v.toDouble()).coerceIn(top, bottom)
            canvas.drawLine(left, lineY, right, lineY, dashed(tag.color))
            drawBadge(canvas, left, right, tag.yy, tag.label, tag.color)
        }
    }

    private fun drawBadge(canvas: Canvas, left: Float, right: Float, yy: Float, msg: String, color: Int) {
        val t = Paint(labelText).apply {
            this.color = color
            textAlign = Paint.Align.RIGHT
        }
        val tw = t.measureText(msg)
        val padH = 6 * dp
        val padV = 3.5f * dp
        val rect = RectF(
            right - tw - padH * 2,
            yy - t.textSize - padV,
            right - 2 * dp,
            yy + padV,
        )
        // se il badge uscirebbe a sinistra del plot, ancoralo a sinistra
        if (rect.left < left + 4 * dp) {
            val w = rect.width()
            rect.left = left + 4 * dp
            rect.right = rect.left + w
            t.textAlign = Paint.Align.LEFT
        }
        labelBg.color = Color.argb(235, 18, 24, 34)
        labelBorder.color = color
        canvas.drawRoundRect(rect, 5 * dp, 5 * dp, labelBg)
        canvas.drawRoundRect(rect, 5 * dp, 5 * dp, labelBorder)
        val tx = if (t.textAlign == Paint.Align.RIGHT) rect.right - padH else rect.left + padH
        canvas.drawText(msg, tx, yy - 1.5f * dp, t)
    }

    /** Tick "tondi" tra lo e hi (es. 40k, 50k, …). */
    private fun niceTicks(lo: Double, hi: Double, count: Int): List<Double> {
        val span = (hi - lo).coerceAtLeast(1.0)
        val rough = span / count
        val mag = 10.0.pow(floor(log10(rough)))
        val norm = rough / mag
        val step = when {
            norm <= 1.5 -> 1.0
            norm <= 3.0 -> 2.0
            norm <= 7.0 -> 5.0
            else -> 10.0
        } * mag
        val start = ceil(lo / step) * step
        val out = ArrayList<Double>()
        var v = start
        while (v <= hi + step * 1e-6) {
            out.add(v)
            v += step
        }
        return out.ifEmpty { listOf(lo, hi) }
    }

    /** Prezzi asse Y compatti: 42.5k / 225k. */
    private fun shortCoins(v: Long): String = when {
        v >= 1_000_000 -> String.format(Locale.ITALY, "%.1fM", v / 1_000_000.0)
        v >= 10_000 -> String.format(Locale.ITALY, "%.0fk", v / 1000.0)
        v >= 1000 -> String.format(Locale.ITALY, "%.1fk", v / 1000.0)
        else -> Api.coins(v)
    }
}
