package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.graphics.BitmapFactory
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.SpannableStringBuilder
import android.text.TextWatcher
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import org.json.JSONArray
import org.json.JSONObject

/**
 * Crea o modifica una ricerca specifica (stessi filtri della dashboard).
 * Campionati/nazioni/versioni arrivano da `/api/searches/options`.
 */
object SearchDialog {

    fun show(a: Activity, existing: JSONObject? = null, onDone: (() -> Unit)? = null) {
        val dp = a.resources.displayMetrics.density
        val px = { v: Int -> (v * dp).toInt() }
        val title = if (existing == null) "Nuova ricerca" else "Modifica ricerca"
        val titleView = AppDialog.titleView(a, title, px)
        val tip = TextView(a).apply { text = "⏳ Carico filtri da Futbin…"; alpha = .7f; setPadding(0, 0, 0, px(8)) }
        val form = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(16), px(8), px(16), px(8))
            addView(tip)
        }
        val scroll = AppDialog.CapScroll(a).apply { addView(form); isFillViewport = true }
        val dialog = AlertDialog.Builder(a)
            .setCustomTitle(titleView)
            .setView(scroll)
            .setNegativeButton("Annulla", null)
            .setNeutralButton("Salva", null)
            .setPositiveButton("Salva e avvia", null)
            .show()
        // come la scheda giocatore: sotto l'header app + tastiera sui campi
        AppDialog.fitBelowHeader(a, dialog, scroll)

        Thread {
            val opts = try {
                Api.searchOptions(a)
            } catch (e: Exception) {
                a.runOnUiThread {
                    tip.text = "❌ ${e.message ?: e.javaClass.simpleName}"
                    dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = false
                    dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
                }
                return@Thread
            }
            a.runOnUiThread {
                if (!dialog.isShowing) return@runOnUiThread
                buildForm(a, form, tip, opts, existing, px)
                AppDialog.fitBelowHeader(a, dialog, scroll)
                fun save(run: Boolean) {
                    val body = collect(form) ?: return
                    dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = false
                    dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
                    tip.text = "⏳ Salvataggio…"
                    Thread {
                        try {
                            val sid = existing?.optLong("id")?.takeIf { it > 0 }
                            val r = Api.saveSearch(a, body, sid)
                            val search = r.optJSONObject("search") ?: r
                            val id = search.optLong("id")
                            if (run && id > 0) {
                                val x = Api.runSearch(a, id)
                                a.runOnUiThread {
                                    if (!x.optBoolean("ok")) {
                                        Toast.makeText(a, x.optString("error").ifEmpty { "Salvata, avvio fallito" }, Toast.LENGTH_LONG).show()
                                    }
                                }
                            }
                            a.runOnUiThread {
                                if (dialog.isShowing) dialog.dismiss()
                                Toast.makeText(a, if (run) "Salvata e avviata" else "Salvata", Toast.LENGTH_SHORT).show()
                                onDone?.invoke()
                            }
                        } catch (e: Exception) {
                            a.runOnUiThread {
                                tip.text = "❌ ${e.message ?: e.javaClass.simpleName}"
                                dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = true
                                dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = true
                            }
                        }
                    }.start()
                }
                dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener { save(false) }
                dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener { save(true) }
            }
        }.start()
    }

    private fun buildForm(
        a: Activity, form: LinearLayout, tip: TextView, opts: JSONObject,
        existing: JSONObject?, px: (Int) -> Int,
    ) {
        form.removeAllViews()
        val f = existing?.optJSONObject("filters") ?: JSONObject()
        if (opts.optString("error").isNotEmpty()) {
            tip.text = "⚠ Futbin non raggiungibile: campionati/versioni possono mancare."
            form.addView(tip)
        }

        val name = field(a, "Nome ricerca", existing?.optString("name").orEmpty(), InputType.TYPE_CLASS_TEXT)
        form.addView(labeled(a, "Nome ricerca", name, px))
        val playerName = EditText(a).apply {
            hint = "Digita per cercare…"
            inputType = InputType.TYPE_CLASS_TEXT
            setText(f.optString("player_name").orEmpty())
            AppDialog.wireIme(this)
        }
        // giocatore scelto e valutato: i campi sotto si compilano da soli (definito dopo i campi)
        var prefill: (JSONObject) -> Unit = {}
        form.addView(labeled(a, "Nome giocatore", playerNameBlock(a, playerName, px) { prefill(it) }, px))

        form.addView(heading(a, "Carta", px))
        val minPrice = num(a, f, "min_price")
        val maxPrice = num(a, f, "max_price")
        form.addView(pair(a, "Prezzo min", minPrice, "Prezzo max", maxPrice, px))
        val ratMin = num(a, f, "rating_min")
        val ratMax = num(a, f, "rating_max")
        form.addView(pair(a, "Overall min", ratMin, "Overall max", ratMax, px))

        val positions = linkedSetOf<String>().also { set ->
            f.optJSONArray("positions")?.let { arr -> for (i in 0 until arr.length()) set.add(arr.optString(i)) }
        }
        val posOpts = stringList(opts.optJSONArray("positions")).ifEmpty {
            listOf("GK", "RB", "RWB", "CB", "LB", "LWB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST")
        }
        val posBtn = pickButton(a, "Ruolo in campo", positions, posOpts, posOpts.map(RoleLabels::position), px)
        form.addView(posBtn)

        val posType = choice(a, listOf("" to "Principale o alternativo", "main" to "Solo principale", "alt" to "Solo alternativo"),
            f.optString("pos_type"))
        form.addView(labeled(a, "Considera il ruolo", posType, px))

        val versions = idPick(f, "versions")
        val versionPairs = pairs(opts.optJSONArray("versions"))
        val versionBtn = pickButton(a, "Versione carta", versions, versionPairs.map { it.first }, versionPairs.map { it.second }, px)
        form.addView(versionBtn)

        val leagues = idPick(f, "leagues")
        val leaguePairs = pairs(opts.optJSONArray("leagues"))
        form.addView(pickButton(a, "Campionato", leagues, leaguePairs.map { it.first }, leaguePairs.map { it.second }, px))

        val nations = idPick(f, "nations")
        val nationPairs = pairs(opts.optJSONArray("nations"))
        form.addView(pickButton(a, "Nazione", nations, nationPairs.map { it.first }, nationPairs.map { it.second }, px))

        val foot = choice(a, listOf("" to "Qualsiasi", "Left" to "Sinistro", "Right" to "Destro"), f.optString("foot"))
        form.addView(labeled(a, "Piede preferito", foot, px))

        form.addView(heading(a, "Stile di gioco", px))
        val ps = idPick(f, "playstyles")
        val psPlus = idPick(f, "playstyles_plus")
        val psGroups = playstyleGroups(opts.optJSONObject("playstyles"))
        val psNames = psGroups.flatMap { it.second }
        val psBtn = playstyleButton(a, ps, psPlus, psGroups, px)
        form.addView(psBtn)

        val roles = idPick(f, "roles")
        val rolePairs = pairs(opts.optJSONArray("roles")).map { (v, lbl) ->
            v to RoleLabels.role(v, lbl)
        }
        form.addView(pickButton(a, "Ruoli EA", roles, rolePairs.map { it.first }, rolePairs.map { it.second }, px))
        val roleLevel = choice(a, listOf("" to "Qualsiasi", "+" to "Almeno +", "++" to "Solo ++"), f.optString("role_level"))
        form.addView(labeled(a, "Familiarità ruolo EA", roleLevel, px))
        val skills = choice(a, starChoices(), f.opt("skills_min")?.toString().orEmpty())
        val wf = choice(a, starChoices(), f.opt("wf_min")?.toString().orEmpty())
        form.addView(pairChoice(a, "Skill minime ★", skills, "Piede debole ★", wf, px))

        form.addView(heading(a, "Statistiche minime", px))
        val pace = num(a, f, "pace_min")
        val sho = num(a, f, "shooting_min")
        form.addView(pair(a, "PAC", pace, "SHO", sho, px))
        val pas = num(a, f, "passing_min")
        val dri = num(a, f, "dribbling_min")
        form.addView(pair(a, "PAS", pas, "DRI", dri, px))
        val def = num(a, f, "defending_min")
        val phy = num(a, f, "physical_min")
        form.addView(pair(a, "DEF", def, "PHY", phy, px))

        form.addView(heading(a, "Analisi", px))
        val minProfit = num(a, f, "min_profit")
        val minSales = num(a, f, "min_sales_per_hour")
        form.addView(pair(a, "Profitto min", minProfit, "Vendite/ora min", minSales, px))
        val top = num(a, f, "top").apply {
            if (text.isEmpty()) hint = "20"
        }
        val repeat = field(a, "Ripeti ogni (min)",
            existing?.optInt("repeat_min")?.takeIf { it > 0 }?.toString().orEmpty(),
            InputType.TYPE_CLASS_NUMBER)
        form.addView(pair(a, "Carte da analizzare", top, "Ripeti ogni (min)", repeat, px))
        form.addView(TextView(a).apply {
            text = "Ripeti: vuoto = solo a mano; minimo 30 minuti."
            alpha = .65f; textSize = 12f; setPadding(0, px(4), 0, px(8))
        })

        prefill = { p ->
            fun setNum(e: EditText, key: String) {
                if (p.has(key) && !p.isNull(key)) e.setText(p.opt(key).toString())
            }
            fun setPick(set: MutableSet<String>, btn: LinearLayout, key: String, allowed: List<String>) {
                val arr = p.optJSONArray(key) ?: return
                val vals = (0 until arr.length()).map { arr.optString(it) }.filter { it in allowed }
                if (vals.isEmpty()) return
                set.clear(); set.addAll(vals)
                (btn.tag as? Runnable)?.run()
            }
            if (name.text.isNullOrBlank()) p.optString("name").takeIf { it.isNotEmpty() }?.let { name.setText(it) }
            setNum(minPrice, "min_price"); setNum(maxPrice, "max_price")
            setNum(ratMin, "rating_min"); setNum(ratMax, "rating_max")
            setNum(minProfit, "min_profit")
            setPick(positions, posBtn, "positions", posOpts)
            setPick(versions, versionBtn, "versions", versionPairs.map { it.first })
            // PlayStyle del giocatore: sostituiscono la scelta solo se ne ha almeno uno
            if ((p.optJSONArray("playstyles")?.length() ?: 0) + (p.optJSONArray("playstyles_plus")?.length() ?: 0) > 0) {
                ps.clear(); psPlus.clear()
                setPick(ps, psBtn, "playstyles", psNames)
                setPick(psPlus, psBtn, "playstyles_plus", psNames)
                (psBtn.tag as? Runnable)?.run()
            }
        }

        // tag per raccogliere i valori al salvataggio
        form.tag = FormRefs(
            name, playerName, minPrice, maxPrice, ratMin, ratMax, posType, foot, roleLevel, skills, wf,
            pace, sho, pas, dri, def, phy, minProfit, minSales, top, repeat,
            positions, versions, leagues, nations, ps, psPlus, roles,
        )
    }

    private data class FormRefs(
        val name: EditText, val playerName: EditText,
        val minPrice: EditText, val maxPrice: EditText,
        val ratMin: EditText, val ratMax: EditText,
        val posType: TextView, val foot: TextView, val roleLevel: TextView,
        val skills: TextView, val wf: TextView,
        val pace: EditText, val sho: EditText, val pas: EditText,
        val dri: EditText, val def: EditText, val phy: EditText,
        val minProfit: EditText, val minSales: EditText, val top: EditText, val repeat: EditText,
        val positions: MutableSet<String>, val versions: MutableSet<String>,
        val leagues: MutableSet<String>, val nations: MutableSet<String>,
        val playstyles: MutableSet<String>, val playstylesPlus: MutableSet<String>,
        val roles: MutableSet<String>,
    )

    private fun collect(form: LinearLayout): JSONObject? {
        val r = form.tag as? FormRefs ?: return null
        val filters = JSONObject()
        fun putInt(key: String, e: EditText) {
            e.text.toString().trim().toIntOrNull()?.takeIf { it > 0 }?.let { filters.put(key, it) }
        }
        fun putChoice(key: String, v: TextView) {
            val c = (v.tag as? String).orEmpty()
            if (c.isNotEmpty()) filters.put(key, c)
        }
        fun putSet(key: String, set: Set<String>) {
            if (set.isNotEmpty()) filters.put(key, JSONArray(set.toList()))
        }
        r.playerName.text.toString().trim().takeIf { it.isNotEmpty() }?.let { filters.put("player_name", it.take(60)) }
        putInt("min_price", r.minPrice); putInt("max_price", r.maxPrice)
        putInt("rating_min", r.ratMin); putInt("rating_max", r.ratMax)
        putChoice("pos_type", r.posType); putChoice("foot", r.foot); putChoice("role_level", r.roleLevel)
        (r.skills.tag as? String)?.toIntOrNull()?.takeIf { it > 0 }?.let { filters.put("skills_min", it) }
        (r.wf.tag as? String)?.toIntOrNull()?.takeIf { it > 0 }?.let { filters.put("wf_min", it) }
        putInt("pace_min", r.pace); putInt("shooting_min", r.sho); putInt("passing_min", r.pas)
        putInt("dribbling_min", r.dri); putInt("defending_min", r.def); putInt("physical_min", r.phy)
        putInt("min_profit", r.minProfit); putInt("min_sales_per_hour", r.minSales); putInt("top", r.top)
        putSet("positions", r.positions); putSet("versions", r.versions)
        putSet("leagues", r.leagues); putSet("nations", r.nations)
        putSet("playstyles", r.playstyles); putSet("playstyles_plus", r.playstylesPlus)
        putSet("roles", r.roles)

        var name = r.name.text.toString().trim()
        if (name.isEmpty()) name = "Ricerca"
        return JSONObject()
            .put("name", name.take(60))
            .put("filters", filters)
            .put("repeat_min", r.repeat.text.toString().trim().toIntOrNull() ?: 0)
    }

    // ---- UI helpers
    private fun heading(a: Activity, t: String, px: (Int) -> Int) = TextView(a).apply {
        text = t.uppercase(); setTypeface(typeface, android.graphics.Typeface.BOLD)
        setPadding(0, px(12), 0, px(4)); alpha = .9f
    }

    private fun labeled(a: Activity, label: String, v: android.view.View, px: (Int) -> Int) =
        LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, px(4), 0, px(4))
            addView(TextView(a).apply { text = label; textSize = 12f; alpha = .7f })
            addView(v)
        }

    private fun field(a: Activity, hint: String, value: String, type: Int) = EditText(a).apply {
        this.hint = hint; inputType = type; setText(value)
        AppDialog.wireIme(this)
    }

    /**
     * Campo nome + lista suggerimenti inline (Futbin via /api/searches/suggest).
     * Non usa AutoCompleteTextView: il dropdown dentro ScrollView spesso non compare.
     */
    private class Suggestion(
        val name: String, val label: String, val futbinId: Long, val slug: String, val revision: String,
    )

    private fun playerNameBlock(
        a: Activity, input: EditText, px: (Int) -> Int, onEvaluated: (JSONObject) -> Unit,
    ): LinearLayout {
        val handler = Handler(Looper.getMainLooper())
        var pending: Runnable? = null
        var suppress = false
        val suggestions = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            visibility = android.view.View.GONE
        }
        // giocatore scelto: scheda (immagine + playstyle), prezzo attuale, ultima settimana con
        // minimo e massimo, prezzi di compravendita stimati; poi compila i campi sotto
        val priceBox = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        var priceFor = 0L
        fun showPrice(sg: Suggestion) {
            priceFor = sg.futbinId
            priceBox.removeAllViews()
            priceBox.addView(TextView(a).apply { text = "⏳ Scheda e valutazione di ${sg.label}…"; alpha = .7f })
            Thread {
                val m = try { Api.playerPriceWeek(a, sg.futbinId, sg.slug, sg.name, sg.revision) } catch (e: Exception) {
                    JSONObject().put("error", e.message ?: "errore di rete")
                }
                val card = m.optJSONObject("card")
                val bmp = card?.takeIf { !it.isNull("image") }?.let {
                    try {
                        Api.bytes(a, it.optString("image")).let { b -> BitmapFactory.decodeByteArray(b, 0, b.size) }
                    } catch (_: Exception) { null }
                }
                a.runOnUiThread {
                    if (priceFor != sg.futbinId) return@runOnUiThread
                    priceBox.removeAllViews()
                    if (!m.optBoolean("ok")) {
                        priceBox.addView(TextView(a).apply {
                            text = "⚠ " + m.optString("error").ifEmpty { "prezzo non disponibile" }
                        })
                        return@runOnUiThread
                    }
                    priceBox.addView(cardHeader(a, sg, m, card, bmp, px))
                    val v = m.optJSONObject("valuation")
                    priceBox.addView(valuationView(a, v, px))
                    val arr = m.optJSONArray("points") ?: JSONArray()
                    val points = (0 until arr.length()).mapNotNull { i ->
                        arr.optJSONArray(i)?.let { it.optDouble(0) to it.optLong(1) }
                    }.filter { it.second > 0 }
                    if (points.size >= 2) {
                        val trade = v?.takeIf { !it.optBoolean("no_trade") }
                        val buy = trade?.optLong("buy_target")?.takeIf { it > 0 }
                        val sell = trade?.optLong("sell_target")?.takeIf { it > 0 }
                        priceBox.addView(PriceChart(a, points, buy, sell), LinearLayout.LayoutParams(-1, px(150)).apply {
                            topMargin = px(8)
                        })
                        priceBox.addView(TextView(a).apply {
                            text = "Tocca o trascina sul grafico per vedere data e prezzo"; textSize = 11f; alpha = .6f
                        })
                    }
                    priceBox.addView(TextView(a).apply {
                        text = "Fonte: ${m.optString("source")}" +
                            (card?.optString("source")?.takeIf { it.isNotEmpty() }?.let { " · scheda $it" } ?: "")
                        textSize = 11f; alpha = .6f
                    })
                    m.optJSONObject("prefill")?.let {
                        onEvaluated(it)
                        priceBox.addView(TextView(a).apply {
                            text = "✔ Campi sotto compilati con i dati del giocatore: controllali prima di salvare."
                            textSize = 12f; alpha = .8f; setPadding(0, px(4), 0, px(4))
                        })
                    }
                }
            }.start()
        }
        fun showRows(rows: List<Suggestion>) {
            suggestions.removeAllViews()
            if (rows.isEmpty()) {
                suggestions.visibility = android.view.View.GONE
                return
            }
            for (sg in rows) {
                suggestions.addView(TextView(a).apply {
                    text = sg.label
                    setPadding(px(8), px(8), px(8), px(8))
                    setOnClickListener {
                        suppress = true
                        input.setText(sg.name)
                        input.setSelection(sg.name.length)
                        suppress = false
                        suggestions.removeAllViews()
                        suggestions.visibility = android.view.View.GONE
                        if (sg.futbinId > 0) showPrice(sg)
                    }
                })
            }
            suggestions.visibility = android.view.View.VISIBLE
        }
        input.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                if (suppress) return
                pending?.let { handler.removeCallbacks(it) }
                priceFor = 0L
                priceBox.removeAllViews()
                val q = s?.toString()?.trim().orEmpty()
                if (q.length < 2) {
                    showRows(emptyList())
                    return
                }
                pending = Runnable {
                    Thread {
                        try {
                            val r = Api.searchSuggest(a, q)
                            val arr = r.optJSONArray("results") ?: JSONArray()
                            val next = (0 until arr.length()).mapNotNull { i ->
                                val o = arr.optJSONObject(i) ?: return@mapNotNull null
                                val n = o.optString("name").takeIf { it.isNotEmpty() } ?: return@mapNotNull null
                                val rating = if (o.isNull("rating")) "" else o.opt("rating").toString()
                                val rev = o.optString("revision").ifEmpty { o.optString("position") }
                                Suggestion(n, listOf(n, rating, rev).filter { it.isNotEmpty() }.joinToString("  "),
                                    o.optLong("futbin_id"), o.optString("slug"), o.optString("revision"))
                            }.distinctBy { if (it.futbinId > 0) it.futbinId.toString() else it.label }
                            a.runOnUiThread {
                                if (input.text?.toString()?.trim() == q) showRows(next)
                            }
                        } catch (_: Exception) {
                            a.runOnUiThread { showRows(emptyList()) }
                        }
                    }.start()
                }.also { handler.postDelayed(it, 250) }
            }
        })
        return LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(input)
            addView(suggestions)
            addView(priceBox)
        }
    }

    /** Immagine carta a sinistra; a destra nome, prezzi della settimana e playstyle. */
    private fun cardHeader(
        a: Activity, sg: Suggestion, m: JSONObject, card: JSONObject?, bmp: android.graphics.Bitmap?, px: (Int) -> Int,
    ) = LinearLayout(a).apply {
        orientation = LinearLayout.HORIZONTAL
        setPadding(0, px(6), 0, px(6))
        if (bmp != null) addView(ImageView(a).apply {
            setImageBitmap(bmp); adjustViewBounds = true
        }, LinearLayout.LayoutParams(px(96), -2).apply { marginEnd = px(10); gravity = Gravity.TOP })
        addView(LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(TextView(a).apply {
                text = sg.label; setTypeface(typeface, android.graphics.Typeface.BOLD); textSize = 15f
            })
            addView(TextView(a).apply {
                text = "Prezzo attuale ${Api.coins(m.opt("current"))}\n" +
                    "Ultima settimana: min ${Api.coins(m.opt("min"))} · max ${Api.coins(m.opt("max"))}"
                setPadding(0, px(2), 0, px(4))
            })
            val ps = card?.optJSONArray("playstyles")
            val note = when {
                // server vecchio: non manda la scheda (chiave assente)
                !m.has("card") -> "Scheda non disponibile: aggiorna il server (serve 1.8.28 o successiva)"
                card == null -> "Scheda non disponibile" +
                    (m.optString("card_error").takeIf { it.isNotEmpty() }?.let { ": $it" } ?: "")
                !card.optBoolean("has_playstyles") -> "PlayStyle non disponibili"
                ps == null || ps.length() == 0 -> "Nessun PlayStyle"
                else -> null
            }
            addView(TextView(a).apply {
                if (note != null) {
                    text = note; alpha = .6f; textSize = 12f
                } else {
                    text = CardDialog.playstyleSpans(a, ps!!, px(18)); textSize = 13f; setLineSpacing(0f, 1.2f)
                }
            })
        }, LinearLayout.LayoutParams(0, -2, 1f))
    }

    /** Prezzi di compravendita stimati (percentili vendite Futbin, rivendita corretta del calo atteso). */
    private fun valuationView(a: Activity, v: JSONObject?, px: (Int) -> Int) = TextView(a).apply {
        setPadding(px(10), px(8), px(10), px(8))
        setBackgroundResource(R.drawable.bg_card)
        textSize = 13.5f
        if (v == null) {
            text = "Valutazione non disponibile: poche vendite recenti su Futbin."
            alpha = .7f
            return@apply
        }
        val buy = v.optLong("buy_target")
        val sell = v.optLong("sell_target")
        val profit = v.optLong("profit")
        val roi = v.optDouble("roi_pct", Double.NaN)
        val trend = v.optDouble("trend_7d_pct", Double.NaN)
        val sign = { d: Double -> String.format(java.util.Locale.ITALY, "%+.1f%%", d) }
        val nf = { d: Double -> String.format(java.util.Locale.ITALY, "%.0f", d) }
        val tr = if (trend.isNaN()) "" else " · trend 7 giorni ${sign(trend)}"
        val adjusted = v.optBoolean("adjusted")
        val lines = mutableListOf(
            "VALUTAZIONE COMPRAVENDITA" +
                (v.optString("source").takeIf { it.isNotEmpty() }?.let { " · ${v.optInt("samples")} $it" } ?: ""),
        )
        if (v.optBoolean("no_trade")) {
            // nessun prezzo con guadagno si è visto nelle vendite recenti: niente compravendita da proporre
            lines += "Nessuna compravendita con guadagno possibile ora."
            lines += "Rivendita stimata ${Api.coins(sell)}: per guadagnare almeno il profitto minimo " +
                "servirebbe comprare a ≤ ${Api.coins(buy)}, prezzo mai visto nelle vendite recenti.$tr"
            lines += "⛔ Non comprare: aspetta che il prezzo si stabilizzi"
        } else if (adjusted) {
            // ai prezzi di mercato si perde: il prezzo da usare è quello che lascia il profitto minimo
            val share = v.optDouble("buy_share_pct")
            lines += "Ai prezzi di oggi: compri a ~${Api.coins(v.optLong("market_buy"))}, rivendi a " +
                "${Api.coins(sell)} → ${Api.coins(v.optLong("market_profit"))} (in perdita)"
            lines += "Per guadagnare: compra a ≤ ${Api.coins(buy)} e rivendi a ${Api.coins(sell)}"
            lines += "Guadagno netto (tassa 5%): +${Api.coins(profit)}" + (if (roi.isNaN()) "" else " (${sign(roi)})")
            lines += (if (share > 0) "Vendite recenti a ≤ ${Api.coins(buy)}: ${nf(share)}% (~${nf(v.optDouble("buys_per_hour"))}/ora)"
            else "Nessuna vendita recente a quel prezzo") + tr
            lines += if (share > 0) "⛔ Ora non conviene: compra solo con un'offerta a ≤ ${Api.coins(buy)}"
            else "⛔ Ora non conviene: lascia stare finché il prezzo non si stabilizza"
        } else {
            lines += "Compra a ≤ ${Api.coins(buy)}  ·  rivendi a ${Api.coins(sell)}"
            lines += "Guadagno netto (tassa 5%): ${if (profit > 0) "+" else ""}${Api.coins(profit)}" +
                (if (roi.isNaN()) "" else " (${sign(roi)})")
            lines += "${nf(v.optDouble("sales_per_hour"))} vendite/ora$tr"
            lines += if (profit > 0) "✅ Conviene: margine positivo ai prezzi attuali"
            else "⛔ Ora non conviene: per non perderci compra a ≤ ${Api.coins(v.optLong("break_even_buy"))}"
        }
        val ok = !adjusted && profit > 0
        text = SpannableStringBuilder(lines.joinToString("\n")).apply {
            setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, lines[0].length, 0)
            val last = length - lines.last().length
            setSpan(ForegroundColorSpan(android.graphics.Color.parseColor(if (ok) "#34D399" else "#F87171")),
                last, length, 0)
        }
    }

    private fun num(a: Activity, f: JSONObject, key: String) = EditText(a).apply {
        inputType = InputType.TYPE_CLASS_NUMBER
        if (!f.isNull(key)) setText(f.opt(key).toString())
        AppDialog.wireIme(this)
    }

    private fun pair(a: Activity, l1: String, v1: android.view.View, l2: String, v2: android.view.View, px: (Int) -> Int) =
        LinearLayout(a).apply {
            orientation = LinearLayout.HORIZONTAL
            addView(labeled(a, l1, v1, px), LinearLayout.LayoutParams(0, -2, 1f).apply { marginEnd = px(6) })
            addView(labeled(a, l2, v2, px), LinearLayout.LayoutParams(0, -2, 1f))
        }

    private fun pairChoice(a: Activity, l1: String, v1: TextView, l2: String, v2: TextView, px: (Int) -> Int) =
        pair(a, l1, v1, l2, v2, px)

    /** Pulsante a scelta singola: tag = valore API, testo = etichetta. */
    private fun choice(a: Activity, options: List<Pair<String, String>>, selected: String): TextView {
        val cur = options.firstOrNull { it.first == selected } ?: options.first()
        return TextView(a).apply {
            text = cur.second
            tag = cur.first
            setPadding(24, 28, 24, 28)
            styleAsButton()
            setOnClickListener {
                val labels = options.map { it.second }.toTypedArray()
                val checked = options.indexOfFirst { it.first == (tag as? String).orEmpty() }.coerceAtLeast(0)
                AlertDialog.Builder(a)
                    .setSingleChoiceItems(labels, checked) { d, which ->
                        tag = options[which].first
                        text = options[which].second
                        d.dismiss()
                    }
                    .setNegativeButton("Annulla", null)
                    .show()
            }
        }
    }

    private fun pickButton(
        a: Activity, title: String, selected: MutableSet<String>,
        values: List<String>, labels: List<String>, px: (Int) -> Int,
    ): LinearLayout {
        if (values.isEmpty()) {
            return LinearLayout(a).apply {
                orientation = LinearLayout.VERTICAL
                addView(TextView(a).apply {
                    text = "$title: elenco non disponibile"
                    alpha = .6f; setPadding(0, px(6), 0, px(6))
                })
            }
        }
        val summary = TextView(a).apply { textSize = 12f; alpha = .75f }
        fun refresh() {
            summary.text = when (selected.size) {
                0 -> "Qualsiasi"
                1 -> labels.getOrElse(values.indexOf(selected.first())) { selected.first() }
                else -> "${selected.size} selezionati"
            }
        }
        refresh()
        val btn = Button(a).apply {
            text = title
            isAllCaps = false
            styleAsButton()
            setOnClickListener {
                val checked = BooleanArray(values.size) { values[it] in selected }
                AlertDialog.Builder(a)
                    .setTitle(title)
                    .setMultiChoiceItems(labels.toTypedArray(), checked) { _, which, on ->
                        if (on) selected.add(values[which]) else selected.remove(values[which])
                    }
                    .setPositiveButton("OK") { _, _ -> refresh() }
                    .setNeutralButton("Nessuno") { _, _ -> selected.clear(); refresh() }
                    .show()
            }
        }
        return LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, px(4), 0, px(4))
            addView(btn)
            addView(summary)
            tag = Runnable { refresh() }  // per aggiornare il riepilogo se la selezione cambia da codice
        }
    }

    /**
     * Un solo elenco PlayStyle: per ogni riga l'icona base e l'icona +. Base e + insieme sulla
     * stessa riga = l'uno o l'altro (il server legge una lista Futbin per ciascuna combinazione).
     */
    private fun playstyleButton(
        a: Activity, base: MutableSet<String>, plus: MutableSet<String>,
        groups: List<Pair<String, List<String>>>, px: (Int) -> Int,
    ): LinearLayout {
        if (groups.isEmpty()) {
            return LinearLayout(a).apply {
                addView(TextView(a).apply { text = "PlayStyle: elenco non disponibile"; alpha = .6f; setPadding(0, px(6), 0, px(6)) })
            }
        }
        val summary = TextView(a).apply { textSize = 12f; alpha = .75f }
        fun refresh() {
            val names = groups.flatMap { it.second }.filter { it in base || it in plus }
            summary.text = if (names.isEmpty()) "Qualsiasi" else names.joinToString(", ") {
                when {
                    it in base && it in plus -> "$it o +"
                    it in plus -> "$it+"
                    else -> it
                }
            }
        }
        refresh()
        val btn = Button(a).apply {
            text = "PlayStyle"
            isAllCaps = false
            styleAsButton()
            setOnClickListener {
                val b = LinkedHashSet(base)
                val p = LinkedHashSet(plus)
                val list = LinearLayout(a).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(px(20), px(4), px(12), px(4))
                }
                list.addView(TextView(a).apply {
                    text = "Tocca l'icona base, la + o entrambe (= una o l'altra)."
                    textSize = 12f; alpha = .7f; setPadding(0, 0, 0, px(4))
                })
                for ((g, names) in groups) {
                    list.addView(TextView(a).apply {
                        text = g.uppercase(); textSize = 11f; alpha = .6f; letterSpacing = .06f
                        setTypeface(typeface, android.graphics.Typeface.BOLD)
                        setPadding(0, px(10), 0, px(2))
                    })
                    for (n in names) list.addView(LinearLayout(a).apply {
                        gravity = Gravity.CENTER_VERTICAL
                        addView(TextView(a).apply { text = n; textSize = 15f }, LinearLayout.LayoutParams(0, -2, 1f))
                        addView(psToggle(a, n, false, b, px))
                        addView(psToggle(a, n, true, p, px), LinearLayout.LayoutParams(-2, -2).apply { marginStart = px(6) })
                    })
                }
                AlertDialog.Builder(a)
                    .setTitle("PlayStyle")
                    .setView(android.widget.ScrollView(a).apply { addView(list) })
                    .setPositiveButton("OK") { _, _ ->
                        base.clear(); base.addAll(b); plus.clear(); plus.addAll(p); refresh()
                    }
                    .setNeutralButton("Nessuno") { _, _ -> base.clear(); plus.clear(); refresh() }
                    .setNegativeButton("Annulla", null)
                    .show()
            }
        }
        return LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, px(4), 0, px(4))
            addView(btn)
            addView(summary)
            tag = Runnable { refresh() }  // per aggiornare il riepilogo se la selezione cambia da codice
        }
    }

    /** Icona PlayStyle (base o +) che si accende e spegne: scelta piena e bordata, non scelta sbiadita. */
    private fun psToggle(a: Activity, name: String, plus: Boolean, set: MutableSet<String>, px: (Int) -> Int) =
        LinearLayout(a).apply {
            gravity = Gravity.CENTER
            setPadding(px(6), px(4), px(6), px(4))
            val color = if (plus) CardDialog.PS_PLUS else CardDialog.PS
            val icon = CardDialog.psIcon(a, name, plus)
            if (icon != null) addView(ImageView(a).apply { setImageBitmap(icon) }, LinearLayout.LayoutParams(px(30), px(30)))
            else addView(TextView(a).apply { text = "PS"; setTextColor(color); textSize = 12f })
            addView(TextView(a).apply {
                text = if (plus) "+" else ""; setTextColor(color); textSize = 14f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            }, LinearLayout.LayoutParams(px(10), -2))
            contentDescription = if (plus) "$name+" else name
            fun paint() {
                val on = name in set
                alpha = if (on) 1f else .3f
                background = if (on) android.graphics.drawable.GradientDrawable().apply {
                    cornerRadius = px(8).toFloat()
                    setStroke(px(2), color)
                    setColor((color and 0x00FFFFFF) or 0x33000000)
                } else null
            }
            paint()
            setOnClickListener { if (!set.remove(name)) set.add(name); paint() }
        }

    private fun starChoices() = listOf(
        "" to "Qualsiasi", "2" to "2+", "3" to "3+", "4" to "4+", "5" to "5"
    )

    private fun idPick(f: JSONObject, key: String) = linkedSetOf<String>().also { set ->
        f.optJSONArray(key)?.let { arr -> for (i in 0 until arr.length()) set.add(arr.optString(i)) }
    }

    private fun stringList(arr: JSONArray?): List<String> {
        if (arr == null) return emptyList()
        return (0 until arr.length()).map { arr.optString(it) }.filter { it.isNotEmpty() }
    }

    private fun pairs(arr: JSONArray?): List<Pair<String, String>> {
        if (arr == null) return emptyList()
        val out = ArrayList<Pair<String, String>>()
        for (i in 0 until arr.length()) {
            val row = arr.optJSONArray(i) ?: continue
            val v = row.optString(0)
            val l = row.optString(1).ifEmpty { v }
            if (v.isNotEmpty()) out.add(v to l)
        }
        return out
    }

    private fun playstyleGroups(obj: JSONObject?): List<Pair<String, List<String>>> {
        if (obj == null) return emptyList()
        val out = ArrayList<Pair<String, List<String>>>()
        val keys = obj.keys()
        while (keys.hasNext()) {
            val k = keys.next()
            val g = obj.optJSONArray(k) ?: continue
            out.add(k to (0 until g.length()).map { g.optString(it) }.filter { it.isNotEmpty() })
        }
        return out
    }

}
