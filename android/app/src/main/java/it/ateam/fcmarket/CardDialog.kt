package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.os.Build
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.ImageSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import org.json.JSONObject
import kotlin.math.min

/** Scheda del giocatore come nel gioco: carta, playstyle (prima) e caratteristiche per gruppo. */
object CardDialog {
    private val CONDENSED_BOLD: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)
    // colori delle icone ufficiali: argento per PlayStyle, oro per PlayStyle+
    val PS = Color.parseColor("#C0CBD8")
    val PS_PLUS = Color.parseColor("#E0C080")

    fun show(a: Activity, playerId: Long, title: String? = null) {
        val dp = a.resources.displayMetrics.density
        val px = { v: Int -> (v * dp).toInt() }
        val titleView = AppDialog.titleView(a, title ?: "Scheda giocatore", px)
        val content = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(14), px(2), px(14), px(6))
        }
        content.addView(TextView(a).apply { text = "⏳ Scarico la scheda…"; alpha = .7f })
        val scroll = AppDialog.CapScroll(a).apply { addView(content) }
        val dialog = AlertDialog.Builder(a)
            .setCustomTitle(titleView)
            .setView(scroll)
            .setPositiveButton("Chiudi", null)
            .setNeutralButton("Aggiorna", null)
            .show()
        // sotto l'header dell'app, così logo e titolo restano visibili
        AppDialog.fitBelowHeader(a, dialog, scroll)
        fun load(refresh: Boolean) {
            content.removeAllViews()
            content.addView(TextView(a).apply { text = "⏳ Scarico la scheda…"; alpha = .7f })
            Thread {
                try {
                    val c = Api.card(a, playerId, refresh)
                    val err = c.optString("error").let {
                        if (it == "endpoint sconosciuto") "il server non è aggiornato. Aggiornalo dalla dashboard " +
                            "(Aggiornamenti → Aggiorna ora)" else it
                    }
                    val bmp = if (err.isEmpty() && !c.isNull("image")) try {
                        Api.bytes(a, c.optString("image")).let { BitmapFactory.decodeByteArray(it, 0, it.size) }
                    } catch (e: Exception) { null } else null
                    // prezzi e target sono un extra: server vecchio o errore = sezione assente
                    val market = if (err.isEmpty()) try {
                        Api.market(a, playerId).takeIf { !it.has("error") }
                    } catch (e: Exception) { null } else null
                    a.runOnUiThread {
                        if (!dialog.isShowing) return@runOnUiThread
                        content.removeAllViews()
                        if (err.isNotEmpty()) {
                            content.addView(TextView(a).apply { text = "❌ Scheda non disponibile: $err" })
                        } else {
                            titleView.text = c.optString("name")
                            content.addView(addListButton(a, playerId, c.optString("name")))
                            market?.let { market(a, content, it, px) }
                            build(a, content, c, bmp, px)
                            fitCardInView(scroll, content, px)
                        }
                        AppDialog.fitBelowHeader(a, dialog, scroll)
                    }
                } catch (e: Exception) {
                    a.runOnUiThread {
                        content.removeAllViews()
                        content.addView(TextView(a).apply { text = "❌ ${e.message ?: e.javaClass.simpleName}" })
                    }
                }
            }.start()
        }
        // "Aggiorna" non chiude la finestra: riscarica la scheda da fut.gg
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener { load(true) }
        load(false)
    }

    /** Add List: mette il giocatore in watchlist (se c'e' gia' il server la lascia com'e'). */
    private fun addListButton(a: Activity, playerId: Long, name: String) = android.widget.Button(a).apply {
        text = "Add List"; isAllCaps = false
        styleAsButton(); addListIcon()
        layoutParams = LinearLayout.LayoutParams(-2, -2).apply { bottomMargin = (6 * a.resources.displayMetrics.density).toInt() }
        setOnClickListener {
            isEnabled = false
            Thread {
                val msg = try {
                    val r = Api.addPlayer(a, playerId, name, null)
                    if (r.optBoolean("ok")) "$name in watchlist" else r.optString("error").ifEmpty { "Non aggiunto" }
                } catch (e: Exception) { e.message ?: e.javaClass.simpleName }
                a.runOnUiThread { isEnabled = true; android.widget.Toast.makeText(a, msg, android.widget.Toast.LENGTH_SHORT).show() }
            }.start()
        }
    }

    /**
     * Riduce grafico e carta finché il bordo inferiore della carta resta nello spazio
     * visibile dello scroll (niente scroll obbligatorio per vedere tutta la scheda).
     */
    private fun fitCardInView(scroll: AppDialog.CapScroll, content: LinearLayout, px: (Int) -> Int) {
        scroll.post {
            val card = (0 until content.childCount)
                .map { content.getChildAt(it) }
                .filterIsInstance<ImageView>()
                .firstOrNull() ?: return@post
            val chart = (0 until content.childCount)
                .map { content.getChildAt(it) }
                .filterIsInstance<PriceChart>()
                .firstOrNull()
            val maxVisible = scroll.maxH
            if (maxVisible == Int.MAX_VALUE || card.bottom <= maxVisible) return@post

            var overflow = card.bottom - maxVisible
            chart?.let { ch ->
                val lp = ch.layoutParams
                val minChart = px(88)
                val cut = min(overflow, (lp.height - minChart).coerceAtLeast(0))
                if (cut > 0) {
                    lp.height -= cut
                    ch.layoutParams = lp
                    overflow -= cut
                }
            }
            if (overflow > 0) {
                val lp = card.layoutParams as LinearLayout.LayoutParams
                val minW = px(110)
                // altezza carta ≈ larghezza * aspect; riducendo la larghezza scende anche l'altezza
                val aspect = if (card.width > 0) card.height.toFloat() / card.width else 1.4f
                val cutH = overflow
                val newW = (lp.width - (cutH / aspect).toInt()).coerceAtLeast(minW)
                if (newW < lp.width) {
                    lp.width = newW
                    card.layoutParams = lp
                }
            }
            content.requestLayout()
        }
    }

    private fun color(v: Int) = when {
        v >= 80 -> Color.parseColor("#34D399")
        v >= 70 -> Color.parseColor("#A3E635")
        v >= 50 -> Color.parseColor("#FBBF24")
        else -> Color.parseColor("#F87171")
    }

    /** In cima alla scheda: grafico del prezzo con le linee di compra/vendi e il target proposto. */
    private fun market(a: Activity, root: LinearLayout, m: JSONObject, px: (Int) -> Int) {
        val arr = m.optJSONArray("points")
        val points = (0 until (arr?.length() ?: 0)).mapNotNull { i ->
            arr!!.optJSONArray(i)?.let { it.optDouble(0) to it.optLong(1) }
        }.filter { it.second > 0 }
        val num = { k: String -> if (m.isNull(k)) null else m.optLong(k).takeIf { it > 0 } }
        val buy = num("buy"); val sell = num("sell"); val profit = if (m.isNull("profit")) null else m.optLong("profit")

        root.addView(TextView(a).apply {
            text = "PREZZO"; typeface = CONDENSED_BOLD; textSize = 13f; letterSpacing = .06f
            setPadding(0, px(2), 0, px(1))
        })
        if (points.size >= 2) {
            val chart = PriceChart(a, points, buy, sell)
            val summary = TextView(a).apply { textSize = 11f; alpha = .7f }
            val sum = { pts: List<Pair<Double, Long>> ->
                val ps = pts.map { it.second }
                summary.text = if (ps.isEmpty()) "(${m.optString("source")})"
                else "Ultimo ${Api.coins(ps.last())} · min ${Api.coins(ps.min())} · max ${Api.coins(ps.max())}" +
                    " (${m.optString("source")})"
            }
            sum(chart.points)
            root.addView(PriceChart.rangeBar(chart, sum))
            root.addView(chart, LinearLayout.LayoutParams(-1, px(120)))
            root.addView(summary)
        } else {
            root.addView(TextView(a).apply {
                text = "Nessuno storico prezzi su Futbin né dalla Web App"
                textSize = 12f; alpha = .7f
            })
        }
        root.addView(TextView(a).apply {
            text = if (buy == null && sell == null) "Nessun target proposto"
            else SpannableStringBuilder().apply {
                append("Target: ")
                buy?.let {
                    val s = length; append("compra ≤ ${Api.coins(it)}")
                    setSpan(ForegroundColorSpan(Color.parseColor("#34D399")), s, length, 0)
                }
                sell?.let {
                    if (buy != null) append(" → ")
                    val s = length; append("vendi ${Api.coins(it)}")
                    setSpan(ForegroundColorSpan(Color.parseColor("#FBBF24")), s, length, 0)
                }
                profit?.let { append(" · profitto ~${Api.coins(it)}") }
                setSpan(StyleSpan(Typeface.BOLD), 0, length, 0)
                append("\nda ${m.optString("target_from")}")
            }
            textSize = 12.5f
            setPadding(0, px(2), 0, px(1))
        })
        // orari: Futbin (fascia) e/o stima dalle vendite di questa carta
        val timingLines = ArrayList<String>()
        if (!m.isNull("cheapest_hour")) {
            timingLines += "Futbin: compra %02d:00 (%s), vendi %02d:00".format(
                m.optInt("cheapest_hour"), m.optString("cheapest_day"), m.optInt("dearest_hour"))
        }
        if (!m.isNull("personal_cheapest_hour")) {
            val day = m.optString("personal_cheapest_day").ifEmpty { "–" }
            timingLines += "Carta: compra %02d:00 (%s), vendi %02d:00".format(
                m.optInt("personal_cheapest_hour"), day, m.optInt("personal_dearest_hour"))
        } else if (m.optString("personal_note").isNotEmpty()) {
            timingLines += m.optString("personal_note")
        }
        if (timingLines.isNotEmpty()) {
            root.addView(TextView(a).apply {
                text = timingLines.joinToString("\n")
                textSize = 12f
                setTextColor(Color.parseColor("#93C5FD"))
                setPadding(0, px(1), 0, px(4))
            })
        } else {
            (root.getChildAt(root.childCount - 1) as? TextView)?.setPadding(0, px(2), 0, px(4))
        }
    }

    private fun build(a: Activity, root: LinearLayout, c: JSONObject, bmp: android.graphics.Bitmap?, px: (Int) -> Int) {
        if (bmp != null) root.addView(ImageView(a).apply {
            setImageBitmap(bmp)
            adjustViewBounds = true
        }, LinearLayout.LayoutParams(px(150), -2).apply { gravity = Gravity.CENTER_HORIZONTAL })

        val pos = listOf(c.optString("position")) +
            (0 until (c.optJSONArray("alt_positions")?.length() ?: 0)).map { c.optJSONArray("alt_positions")!!.optString(it) }
        root.addView(TextView(a).apply {
            text = "${c.optInt("rating")} · ${pos.filter { it.isNotEmpty() }.map(RoleLabels::position).joinToString(" / ")} · ${str(c, "version") ?: ""}"
            typeface = CONDENSED_BOLD; textSize = 15f; gravity = Gravity.CENTER
            setPadding(0, px(4), 0, px(2))
        })
        val stars = { k: String -> c.optInt(k).let { n -> if (n in 1..5) "★".repeat(n) + "☆".repeat(5 - n) else "–" } }
        val info = listOfNotNull(
            str(c, "club"), str(c, "league"), str(c, "nation"),
            str(c, "foot")?.let { "Piede $it" }, "Piede debole ${stars("weak_foot")}", "Skill ${stars("skill_moves")}",
            if (c.optInt("height") > 0) "${c.optInt("height")} cm" else null,
            if (c.optInt("weight") > 0) "${c.optInt("weight")} kg" else null,
            str(c, "accelerate")?.let { "AcceleRATE $it" },
        )
        root.addView(TextView(a).apply {
            text = info.joinToString(" · "); alpha = .8f; textSize = 12f; gravity = Gravity.CENTER
            setPadding(0, 0, 0, px(2))
        })

        // playstyle prima delle tabelle valori; colori come le icone ufficiali (argento / oro+)
        root.addView(TextView(a).apply {
            text = "PLAYSTYLE"; typeface = CONDENSED_BOLD; textSize = 13f; letterSpacing = .06f
            setPadding(0, px(4), 0, px(2))
        })
        val ps = c.optJSONArray("playstyles")
        when {
            !c.optBoolean("has_playstyles") ->
                root.addView(TextView(a).apply { text = "Non disponibili (fonte ${c.optString("source")})"; textSize = 14f })
            ps == null || ps.length() == 0 -> root.addView(TextView(a).apply { text = "Nessuno"; textSize = 14f })
            else -> root.addView(TextView(a).apply {
                text = playstyleSpans(a, ps, px(20)); textSize = 14f; setLineSpacing(0f, 1.25f)
                setPadding(0, 0, 0, px(2))
            })
        }

        // gruppi di caratteristiche su due colonne, come nella schermata del gioco
        val groups = c.optJSONArray("groups")
        var line: LinearLayout? = null
        for (i in 0 until (groups?.length() ?: 0)) {
            val g = groups!!.optJSONObject(i) ?: continue
            if (i % 2 == 0) line = LinearLayout(a).also { root.addView(it) }
            line!!.addView(group(a, g, px), LinearLayout.LayoutParams(0, -2, 1f).apply {
                val top = if (i < 2) px(10) else px(4)
                setMargins(if (i % 2 == 0) 0 else px(4), top, if (i % 2 == 0) px(4) else 0, px(4))
            })
        }
        if (groups != null && groups.length() % 2 == 1) line?.addView(View(a), LinearLayout.LayoutParams(0, 0, 1f))

        root.addView(TextView(a).apply {
            text = "Fonte ${c.optString("source")}"; alpha = .5f; textSize = 11f
            setPadding(0, px(10), 0, 0)
        })
    }

    /** Elenco PlayStyle con icone (argento / oro+), usato anche nella ricerca giocatore. */
    fun playstyleSpans(a: Activity, ps: org.json.JSONArray, iconPx: Int): CharSequence {
        val sb = SpannableStringBuilder()
        for (i in 0 until ps.length()) {
            val p = ps.optJSONObject(i) ?: continue
            if (sb.isNotEmpty()) sb.append(" · ")
            val plus = p.optBoolean("plus")
            val name = p.optString("name")
            psIcon(a, name, plus)?.let { icon ->
                val scaled = if (icon.width == iconPx && icon.height == iconPx) icon
                else Bitmap.createScaledBitmap(icon, iconPx, iconPx, true)
                val start = sb.length
                sb.append("￼")
                val align = if (Build.VERSION.SDK_INT >= 29) ImageSpan.ALIGN_CENTER else ImageSpan.ALIGN_BOTTOM
                sb.setSpan(ImageSpan(a, scaled, align), start, start + 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                sb.append(' ')
            }
            val nameStart = sb.length
            sb.append(if (plus) "$name+" else name)
            sb.setSpan(ForegroundColorSpan(if (plus) PS_PLUS else PS), nameStart, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (plus) sb.setSpan(StyleSpan(Typeface.BOLD), nameStart, sb.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        return sb
    }

    private fun group(a: Activity, g: JSONObject, px: (Int) -> Int) = LinearLayout(a).apply {
        orientation = LinearLayout.VERTICAL
        setBackgroundResource(R.drawable.bg_card)
        setPadding(px(8), px(6), px(8), px(8))
        val value = g.optInt("value")
        addView(TextView(a).apply {
            text = SpannableStringBuilder().apply {
                append("$value")
                setSpan(ForegroundColorSpan(color(value)), 0, length, 0)
                append("  ${g.optString("key")} ${g.optString("label")}")
            }
            typeface = CONDENSED_BOLD; textSize = 15f
        })
        val attrs = g.optJSONArray("attrs")
        for (i in 0 until (attrs?.length() ?: 0)) {
            val at = attrs!!.optJSONObject(i) ?: continue
            if (at.optString("label") == g.optString("label")) continue  // portieri: il gruppo è già la caratteristica
            addView(LinearLayout(a).apply {
                addView(TextView(a).apply { text = at.optString("label"); textSize = 12.5f; alpha = .85f },
                    LinearLayout.LayoutParams(0, -2, 1f))
                // colonna del valore a larghezza fissa: le etichette lunghe vanno a capo invece di finirci sotto
                addView(TextView(a).apply {
                    val v = at.optInt("value")
                    text = "$v"; textSize = 12.5f; typeface = CONDENSED_BOLD; setTextColor(color(v))
                    gravity = Gravity.END
                }, LinearLayout.LayoutParams(px(22), -2).apply { marginStart = px(4) })
            })
        }
    }

    // icone dei PlayStyle (da Futbin) negli asset: ps/<nome>.png e ps/plus/<nome>.png, nome senza spazi né simboli
    private val PS_ALIAS = mapOf("Long Ball" to "Long Ball Pass", "Low Driven" to "Low Driven Shot")

    fun psIcon(a: Activity, name: String, plus: Boolean): android.graphics.Bitmap? = try {
        val file = (PS_ALIAS[name] ?: name).lowercase().replace(Regex("[^a-z0-9]"), "")
        a.assets.open("ps/${if (plus) "plus/" else ""}$file.png").use { BitmapFactory.decodeStream(it) }
    } catch (e: Exception) { null }  // PlayStyle senza icona su Futbin: resta lo spazio vuoto, allineato agli altri

    private fun str(c: JSONObject, k: String): String? =
        if (c.isNull(k)) null else c.optString(k).takeIf { it.isNotEmpty() && it != "null" }
}
