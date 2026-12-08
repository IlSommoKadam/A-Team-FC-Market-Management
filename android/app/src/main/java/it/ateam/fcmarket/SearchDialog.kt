package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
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

    /** Elenchi dei filtri dell'ultima apertura del modulo: nazioni e campionati per i riepiloghi delle ricerche. */
    @Volatile private var lastOpts: JSONObject? = null

    /** Tipologie diverse dai giocatori: la Web App cerca sul mercato con i filtri EA e compra la prima inserzione
     *  al prezzo massimo o meno (come la dashboard). Futbin non ha le loro vendite. */
    object Market {
        val types = listOf("player" to "Giocatori", "staff" to "Allenatori", "clubInfo" to "Oggetti club",
            "development" to "Consumabili")
        private val levels = listOf("bronze" to "Bronzo", "silver" to "Argento", "gold" to "Oro", "SP" to "Speciale")
        /** Stili intesa: ID EA, nome come nella Web App, glifo del font di fut.gg (res/font/chemistry). */
        private val chemGlyphs = listOf(250 to ("Basic" to 0xe037), 251 to ("Sniper" to 0xe048),
            252 to ("Finisher" to 0xe03c), 253 to ("Deadeye" to 0xe03a), 254 to ("Marksman" to 0xe043),
            255 to ("Hawk" to 0xe040), 256 to ("Artist" to 0xe035), 257 to ("Architect" to 0xe034),
            258 to ("Powerhouse" to 0xe044), 259 to ("Maestro" to 0xe042), 260 to ("Engine" to 0xe03b),
            261 to ("Sentinel" to 0xe045), 262 to ("Guardian" to 0xe03f), 263 to ("Gladiator" to 0xe03d),
            264 to ("Backbone" to 0xe036), 265 to ("Anchor" to 0xe033), 266 to ("Hunter" to 0xe041),
            267 to ("Catalyst" to 0xe039), 268 to ("Shadow" to 0xe046), 269 to ("Wall" to 0xe049),
            270 to ("Shield" to 0xe047), 271 to ("Cat" to 0xe038), 272 to ("Glove" to 0xe03e),
            273 to ("GK Basic" to 0xe037))
        private val chemStyles = chemGlyphs.map { it.first.toString() to it.second.first }

        /** Nome dello stile con la sua icona davanti (per l'elenco di scelta e il pulsante). */
        fun chemLabel(a: Activity, id: String, name: String): CharSequence {
            val glyph = chemGlyphs.firstOrNull { it.first.toString() == id }?.second?.second ?: return name
            val tf = try { a.resources.getFont(R.font.chemistry) } catch (e: Exception) { return name }
            return SpannableStringBuilder().apply {
                append(String(Character.toChars(glyph)))
                setSpan(FontSpan(tf), 0, length, android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                setSpan(android.text.style.RelativeSizeSpan(1.35f), 0, length, android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                setSpan(ForegroundColorSpan(a.getColor(R.color.accent_light)), 0, length,
                    android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
                append("   ").append(name)
            }
        }

        fun isMarket(type: String) = type == "staff" || type == "clubInfo" || type == "development"
        fun label(type: String) = types.firstOrNull { it.first == type }?.second ?: type

        /** Campi della tipologia: chiave API, etichetta, opzioni (valore, etichetta). */
        fun fields(type: String, opts: JSONObject?): List<Triple<String, String, List<Pair<String, String>>>> =
            when (type) {
                "staff" -> listOf(Triple("level", "Qualità", levels),
                    Triple("nation", "Nazione", pairs(opts?.optJSONArray("nations"))),
                    Triple("league", "Campionato", pairs(opts?.optJSONArray("leagues"))))
                "clubInfo" -> listOf(Triple("category", "Tipo", listOf("kit" to "Divise", "badge" to "Stemmi",
                    "stadium" to "Stadi", "ball" to "Palloni", "tifo" to "Tifo")),
                    Triple("level", "Qualità", levels), Triple("rarity", "Rarità", listOf("0" to "Comune", "1" to "Raro")))
                "development" -> listOf(Triple("category", "Tipo", listOf("playStyle" to "Stili intesa")),
                    Triple("playStyle", "Stile intesa", chemStyles), Triple("level", "Qualità", levels))
                else -> emptyList()
            }

        /** Riepilogo dei filtri: tipologia e "Etichetta: valore" per quelli scelti. */
        fun summary(type: String, f: JSONObject): String {
            val out = mutableListOf(label(type))
            for ((k, l, list) in fields(type, lastOpts)) {
                val v = f.opt(k)?.toString().orEmpty()
                if (v.isNotEmpty()) out.add("$l: " + (list.firstOrNull { it.first == v }?.second ?: "#$v"))
            }
            f.optLong("min_buy").takeIf { it > 0 }?.let { out.add("da ${Api.coins(it)} crediti") }
            return out.joinToString(" · ")
        }
    }

    /** [club]: carta della scheda Club da vendere: modulo in Solo vendita con la carta gia' scelta nella lista del club. */
    fun show(a: Activity, existing: JSONObject? = null, club: JSONObject? = null, onDone: (() -> Unit)? = null) {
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
        // avviso o errore del salvataggio: in cima al modulo, anche se si era scesi in fondo
        tip.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) {
                if (!s.isNullOrEmpty()) scroll.post { scroll.smoothScrollTo(0, 0) }
            }
        })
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
                Api.searchOptions(a).also { lastOpts = it }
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
                buildForm(a, form, tip, opts, existing, px, club)
                AppDialog.fitBelowHeader(a, dialog, scroll)
                fun save(run: Boolean) {
                    val body = collect(form) ?: return
                    val market = Market.isMarket(body.optString("item_type"))
                    if (market && body.optInt("keep_price") < 150) {
                        tip.text = "⚠ Indica il prezzo massimo di acquisto (almeno 150)"; return
                    }
                    // isNull vale anche per la chiave assente: senza "player" nel corpo resta quello salvato
                    val noPlayer = if (body.has("player")) body.isNull("player") else existing?.optJSONObject("player") == null
                    if (!market && body.optString("mode") in listOf("keep", "now", "flip")) {
                        val flip = body.optString("mode") == "flip"
                        val now = body.optString("mode") == "now" || flip && body.optString("flip_buy") == "now"
                        val what = if (flip) "Compravendita" else if (now) "Acquista ora" else "Solo acquisto"
                        if (body.optInt("keep_price") < 150) {
                            tip.text = "⚠ $what: indica il prezzo ${if (now) "massimo" else "di partenza"} di acquisto"; return
                        }
                        if (flip && body.optString("flip_sell") == "value" && body.optInt("sell_price") < 150) {
                            tip.text = "⚠ Compravendita: indica il valore di vendita"; return
                        }
                        if (noPlayer) { tip.text = "⚠ $what: scegli il giocatore dai suggerimenti"; return }
                    }
                    // solo vendita: prezzo minimo vuoto = quello della valutazione al momento di Avvia
                    if (!market && body.optString("mode") == "sell" && noPlayer) {
                        tip.text = "⚠ Solo vendita: scegli il giocatore dai suggerimenti"; return
                    }
                    // dalla rosa: Avvia → watchlist diretta, niente riga in Ricerca manuale
                    val clubId = club?.optLong("def_id")?.takeIf { it > 0 }
                        ?: body.optJSONObject("player")?.optLong("ea_id")?.takeIf {
                            body.optString("mode") == "sell" && club != null && it > 0
                        }
                    if (run && clubId != null && body.optString("mode") == "sell") {
                        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = false
                        dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
                        tip.text = "⏳ Watchlist…"
                        Thread {
                            try {
                                val x = Api.clubSell(a, listOf(clubId))
                                a.runOnUiThread {
                                    if (!x.optBoolean("ok")) {
                                        tip.text = "❌ " + x.optString("error").ifEmpty { "avvio fallito" }
                                        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = true
                                        dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = true
                                    } else {
                                        if (dialog.isShowing) dialog.dismiss()
                                        Toast.makeText(a, "In watchlist (Solo vendita), niente ricerca manuale",
                                            Toast.LENGTH_SHORT).show()
                                        onDone?.invoke()
                                    }
                                }
                            } catch (e: Exception) {
                                a.runOnUiThread {
                                    tip.text = "❌ ${e.message ?: e.javaClass.simpleName}"
                                    dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = true
                                    dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = true
                                }
                            }
                        }.start()
                        return
                    }
                    dialog.getButton(AlertDialog.BUTTON_NEUTRAL).isEnabled = false
                    dialog.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled = false
                    tip.text = "⏳ Salvataggio…"
                    Thread {
                        try {
                            val sid = existing?.optLong("id")?.takeIf { it > 0 }
                            val r = Api.saveSearch(a, body, sid)
                            val search = r.optJSONObject("search") ?: r
                            val id = search.optLong("id")
                            if (!r.optBoolean("ok", true)) throw IllegalStateException(
                                "Salvata, ma " + r.optString("error").ifEmpty { "errore del server" })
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
                                Toast.makeText(a, when {
                                    run && market -> "Salvata: la Web App compra la prima inserzione al prezzo massimo"
                                    run && body.optString("mode") == "keep" -> "Salvata: giocatore in watchlist, solo acquisto"
                                    run && body.optString("mode") == "now" -> "Salvata: giocatore in watchlist, acquista ora"
                                    run && body.optString("mode") == "sell" -> "Salvata: solo vendita, verifico la rosa nella Web App"
                                    run && body.optString("mode") == "flip" -> "Salvata: giocatore in watchlist, compra e poi rivende"
                                    run -> "Salvata e avviata"
                                    else -> "Salvata"
                                }, Toast.LENGTH_SHORT).show()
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
        existing: JSONObject?, px: (Int) -> Int, club: JSONObject? = null,
    ) {
        form.removeAllViews()
        val f = existing?.optJSONObject("filters") ?: JSONObject()
        // resta nel modulo: ci finiscono anche avvisi ed errori del salvataggio
        tip.text = if (opts.optString("error").isNotEmpty())
            "⚠ Futbin non raggiungibile: campionati/versioni possono mancare." else ""

        val name = field(a, "Nome ricerca", existing?.optString("name").orEmpty(), InputType.TYPE_CLASS_TEXT)
        form.addView(labeled(a, "Nome ricerca", name, px))

        // tipologia: giocatori (Futbin) o allenatori, oggetti club, consumabili (ricerca Web App con i filtri EA)
        val itemType = existing?.optString("item_type").orEmpty().ifEmpty { "player" }
        val ef = existing?.optJSONObject("ea_filters") ?: JSONObject()
        val pl = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val mk = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val eaGrid = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val eaChoices = linkedMapOf<String, TextView>()
        val eaMax = field(a, "Prezzo massimo", existing?.optInt("keep_price")?.takeIf { it > 0 && Market.isMarket(itemType) }
            ?.toString().orEmpty(), InputType.TYPE_CLASS_NUMBER)
        val eaMin = field(a, "Prezzo minimo", ef.optInt("min_buy").takeIf { it > 0 }?.toString().orEmpty(),
            InputType.TYPE_CLASS_NUMBER)
        mk.addView(heading(a, "Filtri del mercato", px))
        mk.addView(eaGrid)
        mk.addView(heading(a, "Acquisto", px))
        mk.addView(pair(a, "Prezzo massimo", eaMax, "Prezzo minimo", eaMin, px))
        mk.addView(TextView(a).apply {
            text = "Futbin non ha le vendite di queste tipologie: con Add List la Web App cerca sul mercato con questi " +
                "filtri e compra la prima inserzione a questo prezzo o meno (proposta da approvare, o subito con Auto " +
                "compra). Un acquisto e la ricerca si ferma; l'oggetto resta nel club, niente vendita."
            alpha = .65f; textSize = 12f; setPadding(0, px(4), 0, px(8))
        })
        fun showType(t: String) {
            val m = Market.isMarket(t)
            pl.visibility = if (m) android.view.View.GONE else android.view.View.VISIBLE
            mk.visibility = if (m) android.view.View.VISIBLE else android.view.View.GONE
            eaGrid.removeAllViews()
            eaChoices.clear()
            for ((k, l, list) in Market.fields(t, opts)) {
                val labels: List<Pair<String, CharSequence>> =
                    if (k == "playStyle") list.map { (v, n) -> v to Market.chemLabel(a, v, n) } else list
                val c = choice(a, listOf("" to "Qualsiasi") + labels, if (t == itemType) ef.opt(k)?.toString().orEmpty() else "")
                eaChoices[k] = c
                eaGrid.addView(labeled(a, l, c, px))
            }
        }
        val type = choice(a, Market.types, itemType) { showType(it) }
        form.addView(labeled(a, "Tipologia", type, px), 0)
        form.addView(pl)
        form.addView(mk)
        showType(itemType)
        val playerName = EditText(a).apply {
            hint = "Digita per cercare…"
            inputType = InputType.TYPE_CLASS_TEXT
            setText(f.optString("player_name").orEmpty())
            AppDialog.wireIme(this)
        }
        // giocatore scelto e valutato: i campi sotto si compilano da soli (definito dopo i campi)
        var prefill: (JSONObject) -> Unit = {}
        var keepPrefill: (JSONObject) -> Unit = {}
        var sellPrefill: (JSONObject) -> Unit = {}
        val chosen = PlayerPick(existing?.optJSONObject("player"))
        pl.addView(labeled(a, "Nome giocatore", playerNameBlock(a, playerName, px, chosen,
            { prefill(it) }, { keepPrefill(it) }, { sellPrefill(it) }), px))

        // obiettivo: compravendita (filtri e analisi), solo acquisto del giocatore scelto (da tenere in squadra)
        // o solo vendita di una carta della rosa
        pl.addView(heading(a, "Obiettivo", px))
        val keepPrice = field(a, "Prezzo di partenza",
            existing?.optInt("keep_price")?.takeIf { it > 0 }?.toString().orEmpty(), InputType.TYPE_CLASS_NUMBER)
        val keepLabel = labeled(a, "Prezzo di partenza acquisto (crediti)", keepPrice, px)
        val keepHelp = TextView(a).apply { alpha = .65f; textSize = 12f; setPadding(0, px(2), 0, px(6)) }
        val keepBox = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(keepLabel)
            addView(keepHelp)
        }
        val sellPrice = field(a, "Prezzo minimo",
            existing?.optInt("sell_price")?.takeIf { it > 0 }?.toString().orEmpty(), InputType.TYPE_CLASS_NUMBER)
        val clubList = clubPicker(a, px, chosen, name, playerName, club, existing?.optJSONObject("player"))
        val sellLabel = labeled(a, "Prezzo minimo di vendita (crediti)", sellPrice, px)
        val sellHelp = TextView(a).apply { alpha = .65f; textSize = 12f; setPadding(0, px(2), 0, px(6)) }
        // compravendita manuale: come compra (solo acquisto / acquista ora) e come vende (come Vendi sulla carta)
        var curMode = ""
        var showModeBox: (String) -> Unit = {}
        val flipBuy = choice(a, listOf("trail" to "Segue il ribasso, compra alla risalita",
            "now" to "Subito: prima inserzione a ≤ prezzo"),
            existing?.optString("flip_buy").orEmpty()) { showModeBox(curMode) }
        val flipSell = choice(a, listOf("trail" to "Vendita automatica: dal minimo segue il rialzo",
            "value" to "Al valore: quando i siti arrivano al prezzo",
            "now" to "Subito al mercato"),
            existing?.optString("flip_sell").orEmpty()) { showModeBox(curMode) }
        val flipBuyL = labeled(a, "Come compra", flipBuy, px)
        val flipSellL = labeled(a, "Come vende", flipSell, px)
        keepBox.addView(flipBuyL, 0)
        val sellBox = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(flipSellL)
            addView(clubList.view)
            addView(sellLabel)
            addView(sellHelp)
        }
        fun vis(v: android.view.View, show: Boolean) {
            v.visibility = if (show) android.view.View.VISIBLE else android.view.View.GONE
        }
        showModeBox = { m ->
            curMode = m
            val flip = m == "flip"
            val now = m == "now" || flip && flipBuy.tag == "now"
            val fs = flipSell.tag as? String
            vis(keepBox, m == "keep" || m == "now" || flip)
            vis(sellBox, m == "sell" || flip)
            vis(flipBuyL, flip); vis(flipSellL, flip); vis(clubList.view, m == "sell")
            vis(sellLabel, m == "sell" || flip && fs != "now")
            if (m == "sell") clubList.load()
            // acquista ora: stesso prezzo, ma come massimo e senza seguire il ribasso
            (keepLabel.getChildAt(0) as TextView).text =
                if (now) "Prezzo massimo di acquisto (crediti)" else "Prezzo di partenza acquisto (crediti)"
            (sellLabel.getChildAt(0) as TextView).text =
                if (flip && fs == "value") "Valore di vendita (crediti)" else "Prezzo minimo di vendita (crediti)"
            keepHelp.text = when {
                flip && now -> "Niente attesa del ribasso: la Web App compra la prima inserzione a questo prezzo o meno."
                flip -> "Quando il mercato arriva a questo prezzo non compra subito: segue il ribasso e compra quando " +
                    "risale dal minimo toccato, mai sopra questo prezzo."
                now -> "Niente attesa del ribasso: con Add List il giocatore entra in watchlist e la Web App compra la prima " +
                    "inserzione a questo prezzo o meno. Dopo l'acquisto resta in squadra, niente vendita."
                else -> "Quando il mercato arriva a questo prezzo non compra subito: segue il ribasso e compra " +
                    "quando risale dal minimo toccato (come la vendita al massimo, al contrario), mai sopra " +
                    "questo prezzo. Il giocatore entra in watchlist con Add List; dopo l'acquisto resta in squadra, niente vendita."
            }
            sellHelp.text = if (flip)
                "Il giocatore va scelto dai suggerimenti ed entra in watchlist con Add List. Appena comprato parte da " +
                    "solo la vendita scelta, come 💸 Vendi sulla carta: Vendita automatica (dal minimo segue il rialzo e " +
                    "vende quando finisce, vuoto = minimo stimato all'acquisto), Al valore (in vendita quando i siti " +
                    "arrivano al prezzo) o Subito al mercato. Stop loss attivo."
            else
                "Con Add List lo script controlla nella Web App che la carta sia nella tua rosa (club, non " +
                    "assegnati, lista trasferimenti) e che sia trasferibile; se no la regola si spegne. Poi vende " +
                    "come la compravendita: arrivato al minimo segue il rialzo e vende quando scende dal massimo, " +
                    "un gradino sotto l'inserzione più bassa, mai sotto il minimo (col ciclo solo nella finestra di " +
                    "vendita). Vuoto = minimo stimato dalle vendite al momento di Add List."
        }
        val mode = choice(a, listOf("trade" to "Compravendita (compra e rivendi)",
            "keep" to "Solo acquisto (da tenere in squadra)",
            "now" to "Acquista ora (da tenere in squadra)",
            "sell" to "Solo vendita (dalla mia rosa)",
            "flip" to "Compravendita manuale (scegli come compra e come vende)"),
            existing?.optString("mode").orEmpty().ifEmpty { if (club != null) "sell" else "" }) { showModeBox(it) }
        showModeBox(mode.tag as String)
        pl.addView(labeled(a, "Modalità", mode, px))
        pl.addView(keepBox)
        pl.addView(sellBox)
        keepPrefill = { k ->
            if (keepPrice.text.isNullOrBlank() && k.optLong("start") > 0) keepPrice.setText(k.optLong("start").toString())
        }
        sellPrefill = { k ->
            if (sellPrice.text.isNullOrBlank() && k.optLong("start") > 0) sellPrice.setText(k.optLong("start").toString())
        }

        pl.addView(heading(a, "Carta", px))
        val minPrice = num(a, f, "min_price")
        val maxPrice = num(a, f, "max_price")
        pl.addView(pair(a, "Prezzo min", minPrice, "Prezzo max", maxPrice, px))
        val ratMin = num(a, f, "rating_min")
        val ratMax = num(a, f, "rating_max")
        pl.addView(pair(a, "Overall min", ratMin, "Overall max", ratMax, px))

        val positions = linkedSetOf<String>().also { set ->
            f.optJSONArray("positions")?.let { arr -> for (i in 0 until arr.length()) set.add(arr.optString(i)) }
        }
        val posOpts = stringList(opts.optJSONArray("positions")).ifEmpty {
            listOf("GK", "RB", "RWB", "CB", "LB", "LWB", "CDM", "CM", "CAM", "RM", "LM", "RW", "LW", "ST")
        }
        val posBtn = pickButton(a, "Ruolo in campo", positions, posOpts, posOpts.map(RoleLabels::position), px)
        pl.addView(posBtn)

        val posType = choice(a, listOf("" to "Principale o alternativo", "main" to "Solo principale", "alt" to "Solo alternativo"),
            f.optString("pos_type"))
        pl.addView(labeled(a, "Considera il ruolo", posType, px))

        val versions = idPick(f, "versions")
        val versionPairs = pairs(opts.optJSONArray("versions"))
        val versionBtn = pickButton(a, "Versione carta", versions, versionPairs.map { it.first }, versionPairs.map { it.second }, px)
        pl.addView(versionBtn)

        val leagues = idPick(f, "leagues")
        val leaguePairs = pairs(opts.optJSONArray("leagues"))
        pl.addView(pickButton(a, "Campionato", leagues, leaguePairs.map { it.first }, leaguePairs.map { it.second }, px))

        val nations = idPick(f, "nations")
        val nationPairs = pairs(opts.optJSONArray("nations"))
        pl.addView(pickButton(a, "Nazione", nations, nationPairs.map { it.first }, nationPairs.map { it.second }, px))

        val foot = choice(a, listOf("" to "Qualsiasi", "Left" to "Sinistro", "Right" to "Destro"), f.optString("foot"))
        pl.addView(labeled(a, "Piede preferito", foot, px))

        pl.addView(heading(a, "Stile di gioco", px))
        val ps = idPick(f, "playstyles")
        val psPlus = idPick(f, "playstyles_plus")
        val psGroups = playstyleGroups(opts.optJSONObject("playstyles"))
        val psNames = psGroups.flatMap { it.second }
        val psBtn = playstyleButton(a, ps, psPlus, psGroups, px)
        pl.addView(psBtn)

        val roles = idPick(f, "roles")
        val rolePairs = pairs(opts.optJSONArray("roles")).map { (v, lbl) ->
            v to RoleLabels.role(v, lbl)
        }
        pl.addView(pickButton(a, "Ruoli EA", roles, rolePairs.map { it.first }, rolePairs.map { it.second }, px))
        val roleLevel = choice(a, listOf("" to "Qualsiasi", "+" to "Almeno +", "++" to "Solo ++"), f.optString("role_level"))
        pl.addView(labeled(a, "Familiarità ruolo EA", roleLevel, px))
        val skills = choice(a, starChoices(), f.opt("skills_min")?.toString().orEmpty())
        val wf = choice(a, starChoices(), f.opt("wf_min")?.toString().orEmpty())
        pl.addView(pairChoice(a, "Skill minime ★", skills, "Piede debole ★", wf, px))

        pl.addView(heading(a, "Statistiche minime", px))
        val pace = num(a, f, "pace_min")
        val sho = num(a, f, "shooting_min")
        pl.addView(pair(a, "PAC", pace, "SHO", sho, px))
        val pas = num(a, f, "passing_min")
        val dri = num(a, f, "dribbling_min")
        pl.addView(pair(a, "PAS", pas, "DRI", dri, px))
        val def = num(a, f, "defending_min")
        val phy = num(a, f, "physical_min")
        pl.addView(pair(a, "DEF", def, "PHY", phy, px))

        pl.addView(heading(a, "Analisi", px))
        val minProfit = num(a, f, "min_profit")
        val minSales = num(a, f, "min_sales_per_hour")
        pl.addView(pair(a, "Profitto min", minProfit, "Vendite/ora min", minSales, px))
        val top = num(a, f, "top").apply {
            if (text.isEmpty()) hint = "20"
        }
        val repeat = field(a, "Ripeti ogni (min)",
            existing?.optInt("repeat_min")?.takeIf { it > 0 }?.toString().orEmpty(),
            InputType.TYPE_CLASS_NUMBER)
        pl.addView(pair(a, "Carte da analizzare", top, "Ripeti ogni (min)", repeat, px))
        pl.addView(TextView(a).apply {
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

        form.addView(tip, 0)

        // tag per raccogliere i valori al salvataggio
        form.tag = FormRefs(
            name, playerName, minPrice, maxPrice, ratMin, ratMax, posType, foot, roleLevel, skills, wf,
            pace, sho, pas, dri, def, phy, minProfit, minSales, top, repeat,
            positions, versions, leagues, nations, ps, psPlus, roles, mode, keepPrice, sellPrice, chosen,
            type, eaChoices, eaMax, eaMin, flipBuy, flipSell,
        )
    }

    /** Giocatore della ricerca: quello salvato (saved) e quello scelto ora dai suggerimenti (picked). */
    private class PlayerPick(val saved: JSONObject?) {
        var picked: JSONObject? = null
        var cleared = false
        /** giocatore scelto dai suggerimenti: la lista del club toglie la sua evidenziazione */
        var onPicked: () -> Unit = {}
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
        val mode: TextView, val keepPrice: EditText, val sellPrice: EditText, val player: PlayerPick,
        val type: TextView, val eaChoices: Map<String, TextView>, val eaMax: EditText, val eaMin: EditText,
        val flipBuy: TextView, val flipSell: TextView,
    )

    private fun collect(form: LinearLayout): JSONObject? {
        val r = form.tag as? FormRefs ?: return null
        val type = (r.type.tag as? String).orEmpty()
        if (Market.isMarket(type)) {
            val ea = JSONObject()
            for ((k, v) in r.eaChoices) (v.tag as? String)?.takeIf { it.isNotEmpty() }?.let { ea.put(k, it) }
            r.eaMin.text.toString().trim().toIntOrNull()?.takeIf { it > 0 }?.let { ea.put("min_buy", it) }
            val name = r.name.text.toString().trim().ifEmpty { Market.summary(type, ea) }
            return JSONObject().put("item_type", type).put("name", name.take(60)).put("ea_filters", ea)
                .put("keep_price", r.eaMax.text.toString().trim().toIntOrNull() ?: 0)
        }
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
            .put("item_type", "player")
            .put("name", name.take(60))
            .put("filters", filters)
            .put("repeat_min", r.repeat.text.toString().trim().toIntOrNull() ?: 0)
            .put("mode", (r.mode.tag as? String).orEmpty().ifEmpty { "trade" })
            .put("keep_price", r.keepPrice.text.toString().trim().toIntOrNull() ?: 0)
            .put("sell_price", r.sellPrice.text.toString().trim().toIntOrNull() ?: 0)
            .also { b ->
                if (b.optString("mode") == "flip") {
                    b.put("flip_buy", r.flipBuy.tag as? String ?: "trail").put("flip_sell", r.flipSell.tag as? String ?: "trail")
                    if (b.optString("flip_sell") == "now") b.put("sell_price", 0)
                }
                // giocatore scelto ora: si salva con la carta; nome cambiato senza sceglierlo: si toglie
                when {
                    r.player.picked != null -> b.put("player", r.player.picked)
                    r.player.cleared -> b.put("player", JSONObject.NULL)
                }
            }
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
    private class ClubList(val view: LinearLayout, val load: () -> Unit)

    private val clubThumbs = HashMap<Long, Bitmap?>()

    /**
     * Solo vendita: le carte vendibili di club, rosa e non assegnati (scheda Club), con carta, overall, miglior prezzo e netto,
     * come le righe della Watchlist. Un tocco (o una pressione lunga) sceglie la carta: si salva con il suo ID EA,
     * il server cerca da solo la carta Futbin. [club]: carta arrivata da Club → Vendi, gia' scelta.
     */
    private fun clubPicker(
        a: Activity, px: (Int) -> Int, pick: PlayerPick, searchName: EditText, playerName: EditText,
        club: JSONObject?, saved: JSONObject?,
    ): ClubList {
        val accent = a.getColor(R.color.accent_light)
        val info = TextView(a).apply { textSize = 12f; alpha = .75f; setPadding(0, px(4), 0, px(4)) }
        val filter = EditText(a).apply {
            hint = "Filtra le tue carte…"
            inputType = InputType.TYPE_CLASS_TEXT
            AppDialog.wireIme(this)
            visibility = android.view.View.GONE
        }
        val rows = LinearLayout(a).apply { orientation = LinearLayout.VERTICAL }
        val refresh = Button(a).apply {
            text = "↻ Leggi il club dalla Web App"; isAllCaps = false
            visibility = android.view.View.GONE
        }
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(TextView(a).apply {
                text = "Le tue carte vendibili (club, rosa e non assegnati)"
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setPadding(0, px(6), 0, 0)
            })
            addView(info)
            addView(filter)
            addView(rows)
            addView(refresh)
        }
        // carta gia' scelta: quella di Club → Vendi, oppure quella salvata nella ricerca
        var selected = club?.optLong("def_id")?.takeIf { it > 0 } ?: saved?.optLong("ea_id")?.takeIf { it > 0 } ?: 0L
        var cards = listOf<JSONObject>()
        var loaded = false
        val views = HashMap<Long, LinearLayout>()
        fun paint() {
            for ((id, v) in views) v.background = if (id != selected) null else GradientDrawable().apply {
                setColor(Color.argb(0x33, Color.red(accent), Color.green(accent), Color.blue(accent)))
                cornerRadius = px(10).toFloat()
                setStroke(px(2), accent)
            }
        }
        fun choose(o: JSONObject) {
            val id = o.optLong("def_id")
            val nm = o.optString("name")
            playerName.setText("")  // il nome scritto a mano non vale piu' (toglie anche i suggerimenti)
            pick.picked = JSONObject().put("ea_id", id).put("name", nm)
                .put("rating", if (o.isNull("rating")) JSONObject.NULL else o.optInt("rating"))
            pick.cleared = false
            selected = id
            val cur = searchName.text.toString().trim()
            if (cur.isEmpty() || cur.startsWith("Vendi ")) searchName.setText("Vendi $nm".take(60))
            paint()
        }
        pick.onPicked = { selected = 0L; paint() }
        fun thumb(id: Long, view: ImageView) {
            if (clubThumbs.containsKey(id)) { clubThumbs[id]?.let { view.setImageBitmap(it) }; return }
            clubThumbs[id] = null
            Thread {
                val bmp = try {
                    Api.bytes(a, "/api/card/$id/image").let { BitmapFactory.decodeByteArray(it, 0, it.size) }
                } catch (e: Exception) { null }
                a.runOnUiThread { if (bmp != null) { clubThumbs[id] = bmp; view.setImageBitmap(bmp) } else clubThumbs.remove(id) }
            }.start()
        }
        fun render() {
            rows.removeAllViews(); views.clear()
            val q = filter.text.toString().trim().lowercase()
            for (o in cards.filter { q.isEmpty() || it.optString("name").lowercase().contains(q) }) {
                val id = o.optLong("def_id")
                val price = o.optLong("price")
                val head = o.optString("name") + if (o.isNull("rating")) "" else "  ${o.optInt("rating")}"
                val selling = o.optBoolean("selling")
                val row = LinearLayout(a).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(px(6), px(6), px(6), px(6))
                    layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(4) }
                    addView(ImageView(a).apply {
                        setImageResource(R.drawable.logo)  // finché la carta non è scaricata
                        scaleType = ImageView.ScaleType.FIT_CENTER
                        thumb(id, this)
                    }, LinearLayout.LayoutParams(px(60), px(80)))
                    addView(TextView(a).apply {
                        text = SpannableStringBuilder(head).apply {
                            setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, head.length, 0)
                            append(if (price > 0) "\n💰 ${Api.coins(price)} (${o.optString("price_src")})" +
                                "\nNetto ${Api.coins(o.optLong("net"))}" else "\nprezzo non disponibile")
                            val where = o.optString("where").takeIf { it.isNotEmpty() && it != "club" }
                            if (o.optBoolean("listed")) {
                                val lp = o.optLong("list_price").takeIf { it > 0 }
                                append("\n🏷️ già in vendita" + (lp?.let { " ${Api.coins(it)}" } ?: ""))
                            }
                            if (o.optBoolean("in_squad")) append("\n⚽ in rosa") else if (where != null) append("\n📥 $where")
                            if (selling) append("\n💸 già in Solo vendita")
                        }
                        textSize = 14f
                        setPadding(px(10), 0, 0, 0)
                    }, LinearLayout.LayoutParams(0, -2, 1f))
                    setOnClickListener { choose(o) }
                    setOnLongClickListener { choose(o); true }
                }
                views[id] = row
                rows.addView(row)
            }
            paint()
        }
        filter.addTextChangedListener(object : TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
            override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
            override fun afterTextChanged(s: Editable?) = render()
        })
        val poll = Handler(Looper.getMainLooper())
        // [quiet]: ricarica automatica mentre la Web App legge il club (la lettura continua sul server anche
        // chiudendo la finestra o l'app: riaprendo si trovano le carte)
        fun load(quiet: Boolean = false) {
            if (!quiet) info.text = "⏳ Carico le carte del club…"
            Thread {
                val r = try { Api.club(a) } catch (e: Exception) { JSONObject().put("error", e.message ?: "errore") }
                a.runOnUiThread {
                    val arr = r.optJSONArray("cards")
                    if (arr == null) {
                        info.text = "❌ Club non disponibile: ${r.optString("error").ifEmpty { "aggiorna il server" }}. Puoi cercare il giocatore per nome qui sopra."
                        return@runOnUiThread
                    }
                    loaded = true
                    cards = (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }
                        .filter { it.optBoolean("tradable") && !it.optBoolean("loan") }
                        .sortedByDescending { it.optLong("price") }
                    val pending = r.optBoolean("pending")
                    info.text = listOfNotNull(
                        when {
                            pending -> r.optString("wait").ifEmpty { "Lettura del club nella Web App in corso…" }
                                .let { "⏳ $it (la pagina si aggiorna da sola)" }
                            r.isNull("ts") -> "Club mai letto dalla Web App."
                            cards.isEmpty() -> "Nessuna carta vendibile."
                            else -> "Tocca una carta per sceglierla (${cards.size}). Non c'è? Cercala per nome qui sopra."
                        },
                        r.optString("error").takeIf { it.isNotEmpty() && !pending }?.let { "❌ Ultima lettura non riuscita: $it" },
                    ).joinToString("\n")
                    filter.visibility = if (cards.size > 6) android.view.View.VISIBLE else android.view.View.GONE
                    refresh.visibility = if (pending) android.view.View.GONE else android.view.View.VISIBLE
                    refresh.text = if (r.isNull("ts")) "↻ Leggi il club dalla Web App" else "↻ Rileggi il club dalla Web App"
                    render()
                    // arrivata da Club → Vendi: la carta e' gia' scelta
                    if (club != null && pick.picked == null) cards.firstOrNull { it.optLong("def_id") == selected }?.let { choose(it) }
                    if (pending) poll.postDelayed({ if (box.isAttachedToWindow) load(quiet = true) }, 5000)
                }
            }.start()
        }
        refresh.setOnClickListener {
            refresh.isEnabled = false
            Thread {
                try { Api.clubRefresh(a) } catch (e: Exception) { }
                a.runOnUiThread {
                    refresh.isEnabled = true
                    load(quiet = true)
                }
            }.start()
        }
        return ClubList(box) { if (!loaded) load() }
    }

    private class Suggestion(
        val name: String, val label: String, val futbinId: Long, val slug: String, val revision: String,
    )

    private fun playerNameBlock(
        a: Activity, input: EditText, px: (Int) -> Int, pick: PlayerPick,
        onEvaluated: (JSONObject) -> Unit, onKeep: (JSONObject) -> Unit, onSell: (JSONObject) -> Unit,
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
        fun showPrice(sg: Suggestion, fill: Boolean) {
            priceFor = sg.futbinId
            loadEvaluation(a, priceBox, sg, px, { priceFor == sg.futbinId }) { m ->
                m.optJSONObject("keep")?.let(onKeep)
                m.optJSONObject("sell")?.let(onSell)
                if (fill) m.optJSONObject("prefill")?.let {
                    onEvaluated(it)
                    priceBox.addView(TextView(a).apply {
                        text = "✔ Campi sotto compilati con i dati del giocatore: controllali prima di salvare."
                        textSize = 12f; alpha = .8f; setPadding(0, px(4), 0, px(4))
                    })
                }
            }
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
                        if (sg.futbinId > 0) {
                            pick.picked = JSONObject().put("futbin_id", sg.futbinId).put("slug", sg.slug)
                                .put("name", sg.name).put("revision", sg.revision)
                            pick.cleared = false
                            pick.onPicked()
                            showPrice(sg, true)
                        }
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
                // nome cambiato a mano: il giocatore scelto (o salvato) non vale piu'
                pick.picked = null
                pick.cleared = pick.saved != null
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
        // ricerca salvata con un giocatore: scheda e valutazioni subito, senza toccare i campi
        pick.saved?.let { saved(it) }?.let { showPrice(it, false) }
        return LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            addView(input)
            addView(suggestions)
            addView(priceBox)
        }
    }

    private fun saved(p: JSONObject): Suggestion? {
        val fid = p.optLong("futbin_id").takeIf { it > 0 } ?: return null
        val name = p.optString("name")
        val rating = if (p.isNull("rating")) "" else p.opt("rating").toString()
        return Suggestion(name, listOf(name, rating, p.optString("revision")).filter { it.isNotEmpty() }.joinToString("  "),
            fid, p.optString("slug").ifEmpty { "x" }, p.optString("revision"))
    }

    /** Valutazioni di un giocatore salvato in una ricerca (lista Manuale): scheda, compravendita, da tenere.
     *  Con la ricerca: sotto le valutazioni si sceglie come comprarlo (o venderlo) e si avvia. */
    fun showValuations(a: Activity, player: JSONObject, search: JSONObject? = null, onDone: (() -> Unit)? = null) {
        val sg = saved(player) ?: return
        val dp = a.resources.displayMetrics.density
        val px = { v: Int -> (v * dp).toInt() }
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(16), px(4), px(16), px(8))
        }
        val scroll = AppDialog.CapScroll(a).apply { addView(box) }
        val dialog = AlertDialog.Builder(a)
            .setCustomTitle(AppDialog.titleView(a, "Valutazioni", px))
            .setView(scroll)
            .setPositiveButton("Chiudi", null)
            .show()
        AppDialog.fitBelowHeader(a, dialog, scroll)
        loadEvaluation(a, box, sg, px, { dialog.isShowing }) { m ->
            if (search != null) box.addView(modeChoice(a, search, m, px) {
                dialog.dismiss(); onDone?.invoke()
            })
            AppDialog.fitBelowHeader(a, dialog, scroll)
        }
    }

    /** Come procedere con il giocatore della ricerca: solo acquisto, acquista ora o solo vendita, col prezzo
     *  proposto dalla valutazione (modificabile). Salva la modalita' nella ricerca e la avvia. */
    private fun modeChoice(a: Activity, search: JSONObject, m: JSONObject, px: (Int) -> Int, done: () -> Unit) =
        LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, px(8), 0, 0)
            addView(heading(a, "Come vuoi procedere?", px))
            val keep = m.optJSONObject("keep")
            val sell = m.optJSONObject("sell")
            val cur = search.optString("mode")
            fun price(k: JSONObject?, vararg keys: String) =
                keys.firstNotNullOfOrNull { key -> k?.optLong(key)?.takeIf { it >= 150 } } ?: 0L
            val options = listOf(
                Triple("keep", "🛒 Solo acquisto: segue il ribasso, compra alla risalita",
                    if (cur == "keep") search.optLong("keep_price").takeIf { it >= 150 } ?: price(keep, "start")
                    else price(keep, "start")),
                Triple("now", "⚡ Acquista ora: compra la prima inserzione a ≤ prezzo",
                    if (cur == "now") search.optLong("keep_price").takeIf { it >= 150 } ?: price(keep, "best", "good")
                    else price(keep, "best", "good")),
                Triple("sell", "💸 Solo vendita dalla rosa: segue il rialzo",
                    if (cur == "sell") search.optLong("sell_price").takeIf { it >= 150 } ?: price(sell, "start")
                    else price(sell, "start")),
            )
            for ((mode, label, suggested) in options) addView(Button(a).apply {
                text = label + (if (mode == cur) " · attuale" else "")
                isAllCaps = false
                styleAsButton()
                setOnClickListener { confirmMode(a, search, mode, label, suggested, done) }
            }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(6) })
        }

    private fun confirmMode(a: Activity, search: JSONObject, mode: String, label: String, suggested: Long,
                            done: () -> Unit) {
        val field = EditText(a).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            hint = "crediti"
            if (suggested > 0) setText(suggested.toString())
            AppDialog.wireIme(this)
        }
        val what = when (mode) {
            "now" -> "Prezzo massimo di acquisto"
            "sell" -> "Prezzo minimo di vendita"
            else -> "Prezzo di partenza acquisto"
        }
        val dp = a.resources.displayMetrics.density
        val box = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((20 * dp).toInt(), (8 * dp).toInt(), (20 * dp).toInt(), 0)
            addView(TextView(a).apply { text = "$what (proposto dalla valutazione)"; textSize = 12f; alpha = .7f })
            addView(field)
        }
        AlertDialog.Builder(a)
            .setTitle(label.substringBefore(":"))
            .setView(box)
            .setPositiveButton("Add List") { _, _ ->
                val p = field.text.toString().trim().toIntOrNull() ?: 0
                if (p < 150 && mode != "sell") {
                    Toast.makeText(a, "Indica il prezzo (almeno 150)", Toast.LENGTH_LONG).show(); return@setPositiveButton
                }
                val body = JSONObject().put("mode", mode)
                    .put(if (mode == "sell") "sell_price" else "keep_price", p)
                Thread {
                    val msg = try {
                        Api.saveSearch(a, body, search.optLong("id"))
                        val r = Api.runSearch(a, search.optLong("id"))
                        r.optString("error").takeIf { !r.optBoolean("ok") && it.isNotEmpty() && it != "null" }
                            ?: when (mode) {
                                "keep" -> "In watchlist: solo acquisto da ${Api.coins(p)}"
                                "now" -> "In watchlist: acquista ora a ≤ ${Api.coins(p)}"
                                else -> "In watchlist: solo vendita, verifico la rosa nella Web App"
                            }
                    } catch (e: Exception) { "❌ ${e.message ?: e.javaClass.simpleName}" }
                    a.runOnUiThread {
                        Toast.makeText(a, msg, Toast.LENGTH_LONG).show()
                        done()
                    }
                }.start()
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    /** Scarica e mostra in box: carta, valutazione compravendita, valutazione da tenere, grafico della settimana. */
    private fun loadEvaluation(
        a: Activity, box: LinearLayout, sg: Suggestion, px: (Int) -> Int, still: () -> Boolean,
        then: (JSONObject) -> Unit,
    ) {
        box.removeAllViews()
        box.addView(TextView(a).apply { text = "⏳ Scheda e valutazione di ${sg.label}…"; alpha = .7f })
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
                if (!still()) return@runOnUiThread
                box.removeAllViews()
                if (!m.optBoolean("ok")) {
                    box.addView(TextView(a).apply {
                        text = "⚠ " + m.optString("error").ifEmpty { "prezzo non disponibile" }
                    })
                    return@runOnUiThread
                }
                box.addView(cardHeader(a, sg, m, card, bmp, px))
                val v = m.optJSONObject("valuation")
                box.addView(valuationView(a, v, px))
                if (m.has("keep")) box.addView(keepView(a, m.optJSONObject("keep"), m.optDouble("buy_trail_pct", 3.0), px),
                    LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
                if (m.has("sell")) box.addView(sellView(a, m.optJSONObject("sell"), m.optDouble("sell_trail_pct", 3.0), px),
                    LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
                val arr = m.optJSONArray("points") ?: JSONArray()
                val points = (0 until arr.length()).mapNotNull { i ->
                    arr.optJSONArray(i)?.let { it.optDouble(0) to it.optLong(1) }
                }.filter { it.second > 0 }
                if (points.size >= 2) {
                    val trade = v?.takeIf { !it.optBoolean("no_trade") }
                    val buy = trade?.optLong("buy_target")?.takeIf { it > 0 }
                    val sell = trade?.optLong("sell_target")?.takeIf { it > 0 }
                    val chart = PriceChart(a, points, buy, sell)
                    box.addView(PriceChart.rangeBar(chart).apply { setPadding(0, px(8), 0, px(4)) })
                    box.addView(chart, LinearLayout.LayoutParams(-1, px(150)))
                    box.addView(TextView(a).apply {
                        text = "Tocca o trascina sul grafico per vedere data e prezzo"; textSize = 11f; alpha = .6f
                    })
                }
                box.addView(TextView(a).apply {
                    text = "Fonte: ${m.optString("source")}" +
                        (card?.optString("source")?.takeIf { it.isNotEmpty() }?.let { " · scheda $it" } ?: "")
                    textSize = 11f; alpha = .6f
                })
                then(m)
            }
        }.start()
    }

    /** Prezzo per comprare il giocatore e tenerlo in squadra: fascia bassa della settimana e prezzo atteso. */
    private fun keepView(a: Activity, k: JSONObject?, trailPct: Double, px: (Int) -> Int) = TextView(a).apply {
        setPadding(px(10), px(8), px(10), px(8))
        setBackgroundResource(R.drawable.bg_card)
        textSize = 13.5f
        if (k == null) {
            text = "Valutazione da tenere non disponibile: poche vendite recenti."
            alpha = .7f
            return@apply
        }
        val days = k.optInt("hours", 72) / 24
        val pct = String.format(java.util.Locale.ITALY, "%+.1f%%", k.optDouble("pct_day"))
        val trail = String.format(java.util.Locale.ITALY, "%.0f", trailPct)
        val lines = listOf(
            "VALUTAZIONE DA TENERE IN SQUADRA · ${k.optInt("samples")} ${k.optString("source")}",
            "Prezzo equo (mediana settimana): ${Api.coins(k.opt("fair"))}",
            "Buon acquisto: ≤ ${Api.coins(k.opt("good"))}",
            if (k.has("best")) "Prezzo più conveniente: ≤ ${Api.coins(k.opt("best"))} · ${k.optInt("best_share_pct")}% " +
                "delle vendite della settimana a questo prezzo o meno (minimo ${Api.coins(k.opt("week_min"))})"
            else "Solo acquisto: parti da ${Api.coins(k.opt("start"))}, compra quando risale del $trail% dal minimo",
            "Tra $days giorni circa ${Api.coins(k.opt("expected"))} ($pct/giorno)",
            k.optString("advice"),
        )
        text = SpannableStringBuilder(lines.joinToString("\n")).apply {
            setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, lines[0].length, 0)
            val last = length - lines.last().length
            setSpan(ForegroundColorSpan(android.graphics.Color.parseColor(if (k.optBoolean("ok")) "#34D399" else "#FBBF24")),
                last, length, 0)
        }
    }

    /** Prezzo minimo per vendere una carta della rosa: rivendita stimata, vendite della settimana a quel prezzo. */
    private fun sellView(a: Activity, k: JSONObject?, trailPct: Double, px: (Int) -> Int) = TextView(a).apply {
        setPadding(px(10), px(8), px(10), px(8))
        setBackgroundResource(R.drawable.bg_card)
        textSize = 13.5f
        if (k == null) {
            text = "Valutazione di vendita non disponibile: poche vendite recenti."
            alpha = .7f
            return@apply
        }
        val days = k.optInt("hours", 72) / 24
        val pct = String.format(java.util.Locale.ITALY, "%+.1f%%", k.optDouble("pct_day"))
        val trail = String.format(java.util.Locale.ITALY, "%.0f", trailPct)
        val perHour = String.format(java.util.Locale.ITALY, "%.0f", k.optDouble("per_hour"))
        val lines = listOf(
            "VALUTAZIONE SOLO VENDITA · ${k.optInt("samples")} ${k.optString("source")}",
            "Prezzo minimo: ${Api.coins(k.opt("start"))} · poi segue il rialzo, vende a −$trail% dal massimo",
            "Vendite della settimana a ≥ minimo: ${k.optInt("share_pct")}% (~$perHour/ora)",
            "Mediana settimana ${Api.coins(k.opt("fair"))} · massimo ${Api.coins(k.opt("week_max"))}",
            "Tra $days giorni circa ${Api.coins(k.opt("expected"))} ($pct/giorno)",
            k.optString("advice"),
        )
        text = SpannableStringBuilder(lines.joinToString("\n")).apply {
            setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, lines[0].length, 0)
            val last = length - lines.last().length
            setSpan(ForegroundColorSpan(android.graphics.Color.parseColor(if (k.optBoolean("ok")) "#34D399" else "#FBBF24")),
                last, length, 0)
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
            // rispetto ai parametri (profitto minimo e rendimento della fascia di prezzo); server vecchio: nessun controllo
            val inParams = !v.has("in_params") || v.optBoolean("in_params")
            lines += when {
                profit <= 0 -> "⛔ Ora non conviene: per non perderci compra a ≤ ${Api.coins(v.optLong("break_even_buy"))}"
                inParams -> "✅ Conviene: nei tuoi parametri"
                else -> "⚠ Margine moderato: ${v.optString("params_note")} " +
                    "(serve +${Api.coins(v.opt("required_profit"))})"
            }
        }
        val color = when {
            adjusted || profit <= 0 -> "#F87171"
            !v.has("in_params") || v.optBoolean("in_params") -> "#34D399"
            else -> "#FBBF24"
        }
        text = SpannableStringBuilder(lines.joinToString("\n")).apply {
            setSpan(StyleSpan(android.graphics.Typeface.BOLD), 0, lines[0].length, 0)
            val last = length - lines.last().length
            setSpan(ForegroundColorSpan(android.graphics.Color.parseColor(color)), last, length, 0)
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
    private fun choice(
        a: Activity, options: List<Pair<String, CharSequence>>, selected: String, onChange: ((String) -> Unit)? = null,
    ): TextView {
        val cur = options.firstOrNull { it.first == selected } ?: options.first()
        return TextView(a).apply {
            text = cur.second
            tag = cur.first
            setPadding(24, 28, 24, 28)
            styleAsButton()
            setOnClickListener {
                val labels = options.map { it.second }.toTypedArray<CharSequence>()
                val checked = options.indexOfFirst { it.first == (tag as? String).orEmpty() }.coerceAtLeast(0)
                AlertDialog.Builder(a)
                    .setSingleChoiceItems(labels, checked) { d, which ->
                        tag = options[which].first
                        text = options[which].second
                        onChange?.invoke(options[which].first)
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

    /** Font dentro un testo normale: TypefaceSpan(Typeface) c'e' solo dalla API 28. */
    private class FontSpan(private val tf: android.graphics.Typeface) : android.text.style.MetricAffectingSpan() {
        override fun updateDrawState(tp: android.text.TextPaint) { tp.typeface = tf }
        override fun updateMeasureState(tp: android.text.TextPaint) { tp.typeface = tf }
    }
}
