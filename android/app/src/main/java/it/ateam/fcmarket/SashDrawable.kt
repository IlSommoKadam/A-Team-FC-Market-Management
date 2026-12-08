package it.ateam.fcmarket

import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.graphics.RectF
import android.graphics.Typeface
import android.graphics.drawable.Drawable

/**
 * Fascia obliqua nell'angolo in alto a destra (es. "COMPRATO" sulle carte comprate da qui),
 * da mettere nell'overlay del riquadro: non intercetta i tocchi. Si ritaglia sugli angoli arrotondati.
 */
class SashDrawable(
    private val label: String,
    private val sub: String?,
    private val color: Int,
    private val textColor: Int,
    private val dp: Float,
    private val corner: Float,
) : Drawable() {
    private val band = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = this@SashDrawable.color }
    private val shadow = Paint(Paint.ANTI_ALIAS_FLAG).apply { this.color = 0x66000000 }
    private val main = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        this.color = textColor; textSize = 10.5f * dp; typeface = Typeface.DEFAULT_BOLD
        textAlign = Paint.Align.CENTER; letterSpacing = 0.08f
    }
    private val small = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        this.color = textColor; textSize = 8.5f * dp; textAlign = Paint.Align.CENTER
    }

    override fun draw(canvas: Canvas) {
        val b = bounds
        if (b.width() <= 0 || b.height() <= 0) return
        canvas.save()
        canvas.clipPath(Path().apply { addRoundRect(RectF(b), corner, corner, Path.Direction.CW) })
        // centro della fascia calcolato dalla larghezza vera della scritta: il rettangolo del testo ruotato
        // di 35 gradi resta dentro il bordo destro e quello in alto (con un margine), qualunque sia il telefono
        val h = (if (sub != null) 24 else 18) * dp
        val w = maxOf(main.measureText(label), sub?.let { small.measureText(it) } ?: 0f) + 8 * dp
        val rad = Math.toRadians(35.0)
        val cos = Math.cos(rad).toFloat()
        val sin = Math.sin(rad).toFloat()
        val margin = 4 * dp
        canvas.translate(b.right - (w / 2 * cos + h / 2 * sin + margin), b.top + (w / 2 * sin + h / 2 * cos + margin))
        canvas.rotate(35f)
        val half = w / 2 + 60 * dp  // la fascia continua oltre i bordi e viene ritagliata
        canvas.drawRect(-half, -h / 2 + 2 * dp, half, h / 2 + 2 * dp, shadow)
        canvas.drawRect(-half, -h / 2, half, h / 2, band)
        if (sub != null) {
            canvas.drawText(label, 0f, -1 * dp, main)
            canvas.drawText(sub, 0f, 9 * dp, small)
        } else canvas.drawText(label, 0f, 4 * dp, main)
        canvas.restore()
    }

    override fun setAlpha(alpha: Int) { band.alpha = alpha; main.alpha = alpha; small.alpha = alpha }
    override fun setColorFilter(colorFilter: ColorFilter?) { band.colorFilter = colorFilter }
    @Deprecated("Deprecated in Java")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}
