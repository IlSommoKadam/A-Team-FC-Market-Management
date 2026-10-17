package it.ateam.fcmarket

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.graphics.Typeface
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.text.InputType
import android.text.SpannableString
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.util.TypedValue
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import it.ateam.fcmarket.update.AppUpdates
import org.json.JSONArray
import org.json.JSONObject

/** Schermata a schede: Stato, Proposte, Occasioni, Storico e, in fondo, Impostazioni. */
class MainActivity : Activity() {

    companion object {
        const val EXTRA_TAB = "tab"
        const val TAB_STATUS = 0
        const val TAB_PROPOSALS = 1
        const val TAB_DEALS = 2
        const val TAB_HISTORY = 3
        const val TAB_SETTINGS = 4
        const val SCAN_MIN_ROWS = 10
        private val CONDENSED_BOLD: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)

        /** Orario dell'auto del giocatore (regola o globale): fonti e finestre, "" se nessun orario. */
        fun timingWindows(p: JSONObject): String {
            val t = p.optJSONObject("auto_timing") ?: return ""
            val hub = t.optBoolean("hub")
            val pers = t.optBoolean("personal")
            if (!hub && !pers) return ""
            val slack = t.optInt("slack", 1)
            val auto = p.optJSONObject("auto")
            fun win(key: String): String {
                val a = t.optJSONArray(key) ?: return ""
                return (0 until a.length()).joinToString(" / ") {
                    val h = a.optInt(it)
                    "%02d–%02d".format((h - slack + 24) % 24, (h + slack) % 24)
                }
            }
            val parts = listOfNotNull(
                win("buy_hours").takeIf { auto?.optBoolean("buy") == true && it.isNotEmpty() }?.let { "compra $it" },
                win("sell_hours").takeIf { auto?.optBoolean("sell") == true && it.isNotEmpty() }?.let { "vendi $it" })
            val src = listOfNotNull("Futbin".takeIf { hub }, "carta".takeIf { pers }).joinToString(" o ")
            return (if (parts.isEmpty()) "orario $src, senza dati (non limita)" else "solo " + parts.joinToString(" · ")) +
                if (t.optBoolean("own")) " ✎" else ""
        }
    }

    private lateinit var serverField: EditText
    private lateinit var tokenField: EditText
    private lateinit var statusText: TextView
    private lateinit var pendingHint: TextView
    private lateinit var monitorSwitch: Switch
    private lateinit var stopLossSwitch: Switch
    private lateinit var autoBuySwitch: Switch
    private lateinit var autoSellSwitch: Switch
    private lateinit var timingHubSwitch: Switch
    private lateinit var timingPersonalSwitch: Switch
    private lateinit var realtimeSwitch: Switch
    private lateinit var batteryButton: Button
    private lateinit var pendingBox: LinearLayout
    private lateinit var recentText: TextView
    private lateinit var simText: TextView
    // saldo vendite nello Storico: periodo scelto (week, month, d30, all) e ultimi dati del server
    private lateinit var pnlText: TextView
    private var pnlButtons = listOf<Pair<String, Button>>()
    private var pnlPeriod = "week"
    private var lastPnl: JSONObject? = null
    private lateinit var summaryText: TextView
    private lateinit var updateText: TextView
    private lateinit var serverUpdateText: TextView
    private lateinit var budgetText: TextView
    /** Impostazioni: max totale spendibile calcolato dal server (crediti − riserva − in corso). */
    private var spendText: TextView? = null
    /** Impostazioni: profitto minimo BASE e prezzo minimo della ricerca, calcolati da TOP/BASE. */
    private var profitText: TextView? = null
    /** Parametri di trading della dashboard (stessi nomi di /api/settings); vuoti finché il server non risponde. */
    private val tradeFields = LinkedHashMap<String, Pair<TradeSetting, View>>()
    private lateinit var scanButton: Button
    private lateinit var scanText: TextView
    private lateinit var scanBox: LinearLayout
    private lateinit var searchesBox: LinearLayout
    private lateinit var searchesAllButton: Button
    /** Risultati espansi per id ricerca specifica (persiste tra i refresh del poll). */
    private val openSearchIds = HashSet<Long>()
    private lateinit var playersBox: LinearLayout
    private var playersShown = ""
    // selezione multipla in Watchlist: gli interruttori auto in alto valgono per i selezionati
    private val selectedIds = LinkedHashSet<Long>()
    private var lastPlayers = JSONArray()
    // miniature delle carte in Watchlist (null = non disponibile, non riprovare a ogni aggiornamento)
    private val thumbs = HashMap<Long, Bitmap?>()
    private lateinit var autoBox: LinearLayout
    private lateinit var autoHint: TextView
    private lateinit var ruleSwitch: Switch
    private lateinit var simSwitch: Switch
    private lateinit var selectionBox: LinearLayout
    private lateinit var selectionTitle: TextView
    private lateinit var selectAllButton: Button
    private val pages = ArrayList<View>()
    private val tabs = ArrayList<TextView>()
    private var dealSubPages = listOf<View>()
    private var dealSubButtons = listOf<TextView>()
    private val tabNames = listOf("📡\nStato", "🔔\nProposte", "💎\nOccasioni", "📜\nStorico", "⚙️\nImpostaz.")
    private var currentTab = TAB_STATUS
    private var budgetFieldsFilled = false
    private var updatingSwitch = false
    /** Long-poll attivo solo mentre la schermata è visibile (se non c'è il servizio tempo reale). */
    private val livePoller by lazy { Poller(applicationContext) }
    private val dp get() = resources.displayMetrics.density

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Notifier.channels(this)
        val root = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        setContentView(root)
        edgeToEdge(root)

        root.addView(header(), LinearLayout.LayoutParams(-1, -2).apply {
            setMargins(px(12), px(8), px(12), 0)
        })
        val frame = FrameLayout(this)
        root.addView(frame, LinearLayout.LayoutParams(-1, 0, 1f))
        root.addView(tabBar(), LinearLayout.LayoutParams(-1, -2))

        buildStatus(page(frame))
        buildProposals(page(frame))
        buildDeals(page(frame))
        buildHistory(page(frame))
        buildSettings(page(frame))

        val start = savedInstanceState?.getInt(EXTRA_TAB) ?: requestedTab(intent)
            ?: if (Api.server(this).isEmpty()) TAB_SETTINGS else TAB_STATUS
        showTab(start)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        requestedTab(intent)?.let { showTab(it) }
    }

    /** Scheda chiesta da una notifica (extra) o dal link di Telegram (fcmarket://apri/proposte). */
    private fun requestedTab(i: Intent): Int? {
        if (i.hasExtra(EXTRA_TAB)) return i.getIntExtra(EXTRA_TAB, TAB_STATUS)
        val uri = i.data?.takeIf { it.scheme == "fcmarket" } ?: return null
        return when (uri.lastPathSegment) {
            "proposte" -> TAB_PROPOSALS
            "occasioni" -> TAB_DEALS
            "storico" -> TAB_HISTORY
            "impostazioni" -> TAB_SETTINGS
            else -> TAB_STATUS
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        outState.putInt(EXTRA_TAB, currentTab)
    }

    override fun onResume() {
        super.onResume()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        }
        Poller.listener = { render() }
        Background.apply(this)
        startLivePoll()
        render()
        updateText.text = AppUpdates.lastCheck(this)
        AppUpdates.resumePendingInstall(this)
        AppUpdates.checkWhenVisible(this)
        CrashLog.showIfAny(this)
    }

    override fun onPause() {
        Poller.listener = null
        livePoller.stop()
        super.onPause()
    }

    private fun startLivePoll() {
        livePoller.stop()
        if (Api.server(this).isNotEmpty() && !Background.realtime(this)) livePoller.start()
    }

    // ---------------------------------------------------------------- schede
    private fun buildStatus(root: LinearLayout) {
        val card = section(root, "Stato")
        statusText = TextView(this).apply { setPadding(0, 0, 0, px(4)) }
        card.addView(statusText)
        monitorSwitch = Switch(this).apply {
            text = "Monitoraggio attivo"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setMonitor(this@MainActivity, on) }
            }
        }
        card.addView(monitorSwitch)
        // stop loss globale: la percentuale si cambia nelle impostazioni, qui si accende/spegne
        stopLossSwitch = Switch(this).apply {
            text = "Stop loss"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "stop_loss_enabled", on) }
            }
        }
        card.addView(stopLossSwitch)
        // auto compra/vendi: globali, oppure solo per i giocatori selezionati nella Watchlist
        autoBuySwitch = Switch(this).apply {
            setOnCheckedChangeListener { _, on -> if (!updatingSwitch) setAuto("auto_buy", on) }
        }
        autoSellSwitch = Switch(this).apply {
            setOnCheckedChangeListener { _, on -> if (!updatingSwitch) setAuto("auto_sell", on) }
        }
        // orario per l'auto: globale; uno, entrambi o nessuno (senza orario = auto a qualsiasi ora)
        timingHubSwitch = Switch(this).apply {
            text = "Orario auto: Futbin (fascia mercato)"
            textSize = 13f
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "auto_timing_hub", on) }
            }
        }
        timingPersonalSwitch = Switch(this).apply {
            text = "Orario auto: personalizzato (vendite carta)"
            textSize = 13f
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "auto_timing_personal", on) }
            }
        }
        autoHint = TextView(this).apply { textSize = 12f }
        autoBox = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(autoBuySwitch)
            addView(autoSellSwitch)
            addView(timingHubSwitch)
            addView(timingPersonalSwitch)
            addView(TextView(this@MainActivity).apply {
                text = "Con orario attivo l'auto compra/vende da solo solo ±1h dall'ora consigliata (Futbin e/o carta in OR). " +
                    "Fuori orario resta la proposta da approvare; senza orario l'auto agisce a qualsiasi ora. " +
                    "I giorni restano un consiglio. Orario di un solo giocatore: ⋮ → Modifica regole (🕒 ✎ nella lista)."
                textSize = 11f; alpha = .65f
                setPadding(0, px(2), 0, px(4))
            })
            addView(autoHint)
        }
        card.addView(autoBox, LinearLayout.LayoutParams(-1, -2))
        pendingHint = TextView(this).apply {
            setPadding(0, px(8), 0, 0)
            setTextColor(getColor(R.color.accent_light))
            setOnClickListener { showTab(TAB_PROPOSALS) }
        }
        card.addView(pendingHint)

        summaryText = TextView(this)
        section(root, "Riepilogo").addView(summaryText)

        // giocatori seguiti: la casella li seleziona, un tocco sul nome apre la scheda
        val wl = section(root, "Watchlist")
        // sempre visibile (con giocatori in lista): seleziona o deseleziona tutta la Watchlist
        selectAllButton = button("Seleziona tutti") {
            val all = (0 until lastPlayers.length()).mapNotNull { lastPlayers.optJSONObject(it)?.optLong("id") }
            if (all.isNotEmpty() && selectedIds.containsAll(all)) selectedIds.clear() else selectedIds.addAll(all)
            playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
        }
        wl.addView(selectAllButton, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(8) })
        selectionBox = selectionPanel()
        wl.addView(selectionBox)
        playersBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        wl.addView(playersBox)
        updateSelection()
    }

    /**
     * Riquadro dei giocatori selezionati: solo le azioni valide per tutti (regola, simulazione, auto, rimozione).
     * I margini (max acquisto, prezzo vendita, profitto) sono del singolo giocatore: menu ⋮ → Modifica regole.
     */
    private fun selectionPanel(): LinearLayout {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(8), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card_deal)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(8) }
        }
        selectionTitle = TextView(this).apply { setTypeface(typeface, Typeface.BOLD) }
        box.addView(selectionTitle)
        ruleSwitch = Switch(this).apply {
            text = "Regola attiva (cerca e propone acquisti)"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) saveRules(JSONObject().put("enabled", if (on) 1 else 0),
                    if (on) "Regola attivata" else "Regola disattivata")
            }
        }
        box.addView(ruleSwitch)
        // simulazione: stessi controlli della regola, notifica quando comprerebbe e venderebbe, nessun acquisto
        simSwitch = Switch(this).apply {
            text = "🧪 Simulazione (solo notifiche, non compra)"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) saveRules(JSONObject().put("simulate", if (on) 1 else 0),
                    if (on) "Simulazione attivata" else "Simulazione disattivata")
            }
        }
        box.addView(simSwitch)
        box.addView(TextView(this).apply {
            text = "Gli interruttori Auto compra/vendi in alto ora valgono solo per i selezionati. " +
                "Max acquisto, prezzo di vendita e profitto si cambiano per giocatore: ⋮ → Modifica regole."
            textSize = 12f; alpha = .7f
        })
        box.addView(row(
            button("Auto come globale") {
                saveRules(JSONObject().put("auto_buy", -1).put("auto_sell", -1).put("auto_timing", -1),
                    "Auto e orario: seguono il globale")
            },
            button("Deseleziona") {
                selectedIds.clear()
                playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
            },
        ))
        box.addView(row(
            button("Rimuovi dalla watchlist") { confirmRemove(selectedIds.toList()) },
        ))
        return box
    }

    private fun selectedPlayers(): List<JSONObject> = (0 until lastPlayers.length())
        .mapNotNull { lastPlayers.optJSONObject(it) }.filter { it.optLong("id") in selectedIds }

    /**
     * Con giocatori selezionati gli interruttori auto si evidenziano (bordo ciano) e agiscono solo su di loro;
     * senza selezione tornano le impostazioni globali.
     */
    private fun updateSelection() {
        val sel = selectedPlayers()
        val n = sel.size
        val total = lastPlayers.length()
        selectAllButton.visibility = if (total == 0) View.GONE else View.VISIBLE
        selectAllButton.text = if (total > 0 && n == total) "Deseleziona tutti" else "Seleziona tutti ($total)"
        selectionBox.visibility = if (n == 0) View.GONE else View.VISIBLE
        selectionTitle.text = if (n == 1) "✔ ${sel[0].optString("name")} selezionato" else "✔ $n giocatori selezionati"
        val who = if (n == 0) "" else if (n == 1) " · ${sel[0].optString("name")}" else " · $n selezionati"
        autoBuySwitch.text = "Auto compra (senza conferma)$who"
        autoSellSwitch.text = "Auto vendi (senza conferma)$who"
        val accent = getColor(if (n == 0) R.color.fg else R.color.accent_light)
        autoBuySwitch.setTextColor(accent)
        autoSellSwitch.setTextColor(accent)
        if (n == 0) {
            autoBox.background = null
            autoBox.setPadding(0, 0, 0, 0)
            autoHint.alpha = .7f
            autoHint.setTextColor(getColor(R.color.fg))
            autoHint.text = "Globali: valgono per i giocatori che seguono l'impostazione globale. Seleziona giocatori " +
                "nella Watchlist per cambiare solo i loro. Budget, riserva e limiti di spesa restano attivi."
        } else {
            autoBox.setBackgroundResource(R.drawable.bg_card_deal)
            autoBox.setPadding(px(10), px(4), px(10), px(8))
            autoHint.alpha = 1f
            autoHint.setTextColor(getColor(R.color.accent_light))
            autoHint.text = "Solo per i giocatori selezionati (sovrascrive il globale). Deseleziona per tornare al globale."
        }
        syncSwitches()
        if (n == 0) return
        // server non aggiornato: la regola non arriva, non mostrarne lo stato
        val noRule = sel.any { it.optJSONObject("rule") == null }
        ruleSwitch.isEnabled = !noRule
        simSwitch.isEnabled = !noRule
        if (noRule) selectionTitle.text = selectionTitle.text.toString() +
            "\n⚠️ Il server non invia le regole: aggiornalo (Dashboard → Aggiornamenti → Aggiorna ora)"
    }

    /** Stato degli interruttori: globale, oppure acceso se lo è per tutti i selezionati. */
    /** 7.5 -> "7.5", 10.0 -> "10" */
    private fun pctText(v: Double): String = if (v % 1.0 == 0.0) v.toLong().toString() else v.toString()

    private fun syncSwitches() {
        val sel = selectedPlayers()
        val settings = Poller.last?.optJSONObject("settings")
        updatingSwitch = true
        if (sel.isEmpty()) {
            autoBuySwitch.isChecked = settings?.optBoolean("auto_buy") == true
            autoSellSwitch.isChecked = settings?.optBoolean("auto_sell") == true
        } else {
            autoBuySwitch.isChecked = sel.all { it.optJSONObject("auto")?.optBoolean("buy") == true }
            autoSellSwitch.isChecked = sel.all { it.optJSONObject("auto")?.optBoolean("sell") == true }
            ruleSwitch.isChecked = sel.all { it.optJSONObject("rule")?.optInt("enabled") == 1 }
            simSwitch.isChecked = sel.all { it.optJSONObject("rule")?.optInt("simulate") == 1 }
        }
        timingHubSwitch.isChecked = settings?.optBoolean("auto_timing_hub") == true
        timingPersonalSwitch.isChecked = settings?.optBoolean("auto_timing_personal") == true
        val slPct = settings?.optDouble("stop_loss_pct", 0.0) ?: 0.0
        stopLossSwitch.isEnabled = slPct > 0
        stopLossSwitch.isChecked = slPct > 0 && settings?.optBoolean("stop_loss_enabled", true) == true
        stopLossSwitch.text = if (slPct > 0) "Stop loss (−${pctText(slPct)}%)" else "Stop loss (0%: impostalo nelle impostazioni)"
        updatingSwitch = false
    }

    /** Righe orario hub Futbin e/o personalizzato dalle vendite della carta. */
    private fun timingText(r: JSONObject): String {
        val lines = ArrayList<String>()
        if (!r.isNull("cheapest_hour")) {
            lines += "Futbin: compra %02d:00 (%s), vendi %02d:00".format(
                r.optInt("cheapest_hour"), r.optString("cheapest_day"), r.optInt("dearest_hour"))
        }
        if (!r.isNull("personal_cheapest_hour")) {
            val day = r.optString("personal_cheapest_day").ifEmpty { "–" }
            lines += "Carta: compra %02d:00 (%s), vendi %02d:00".format(
                r.optInt("personal_cheapest_hour"), day, r.optInt("personal_dearest_hour"))
        }
        return if (lines.isEmpty()) "" else "\n" + lines.joinToString("\n")
    }

    private fun setAuto(key: String, on: Boolean) {
        if (selectedIds.isEmpty()) background { Api.setSetting(this@MainActivity, key, on) }
        else saveRules(JSONObject().put(key, if (on) 1 else 0),
            (if (key == "auto_buy") "Auto compra " else "Auto vendi ") + if (on) "attivato" else "disattivato")
    }

    /** Applica gli stessi campi della regola a tutti i giocatori selezionati. */
    private fun saveRules(fields: JSONObject, done: String) {
        val ids = selectedIds.toList()
        if (ids.isEmpty()) return
        background({ ids.forEach { Api.saveRule(this, it, fields) } }) {
            toast(if (ids.size == 1) done else "$done (${ids.size} giocatori)")
        }
    }

    /** Conferma e toglie uno o più giocatori dalla watchlist (lo storico prezzi resta sul server). */
    private fun confirmRemove(ids: List<Long>) {
        if (ids.isEmpty()) return
        val names = ids.map { id ->
            (0 until lastPlayers.length()).mapNotNull { lastPlayers.optJSONObject(it) }
                .firstOrNull { it.optLong("id") == id }?.optString("name") ?: id.toString()
        }
        val msg = if (ids.size == 1) "Rimuovere ${names[0]} dalla watchlist?\nLo storico prezzi resta salvato."
        else "Rimuovere ${ids.size} giocatori dalla watchlist?\nLo storico prezzi resta salvato."
        AlertDialog.Builder(this)
            .setTitle("Rimuovi dalla watchlist")
            .setMessage(msg)
            .setPositiveButton("Rimuovi") { _, _ ->
                background({ ids.forEach { Api.removePlayer(this, it) } }) {
                    selectedIds.removeAll(ids.toSet())
                    thumbs.keys.retainAll { it !in ids }
                    playersShown = ""
                    toast(if (ids.size == 1) "Rimosso" else "Rimossi ${ids.size} giocatori")
                }
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    /** Menu ⋮ (o pressione lunga) di un giocatore della watchlist. */
    private fun playerMenu(anchor: View, p: JSONObject) {
        val id = p.optLong("id")
        PopupMenu(this, anchor).apply {
            menu.add("✏️ Modifica regole").setOnMenuItemClickListener { RuleDialog.show(this@MainActivity, p); true }
            menu.add("🃏 Scheda giocatore").setOnMenuItemClickListener {
                CardDialog.show(this@MainActivity, id, p.optString("name")); true
            }
            menu.add("🗑️ Rimuovi dalla watchlist").setOnMenuItemClickListener { confirmRemove(listOf(id)); true }
        }.show()
    }

    private fun buildProposals(root: LinearLayout) {
        pendingBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        section(root, "In attesa di approvazione").addView(pendingBox)
    }

    /** Occasioni divisa in due sotto-schede: 0 = Cerca occasioni (Futbin), 1 = Ricerca manuale. */
    private fun buildDeals(page: LinearLayout) {
        val subs = listOf(
            LinearLayout(this).apply { orientation = LinearLayout.VERTICAL },
            LinearLayout(this).apply { orientation = LinearLayout.VERTICAL })
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundResource(R.drawable.bg_subtabbar)
        }
        val subBtns = listOf("💎 CERCA OCCASIONI", "🔎 RICERCA MANUALE").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                textSize = 15f
                letterSpacing = .04f
                setShadowLayer(3f, 0f, 1f, 0x99000000.toInt())
                setPadding(px(4), px(14), px(4), px(14))
                setOnClickListener { showDealSub(i) }
            }.also { bar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        page.addView(bar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(12) })
        subs.forEach { page.addView(it, LinearLayout.LayoutParams(-1, -2)) }
        dealSubPages = subs
        dealSubButtons = subBtns
        buildDealScan(subs[0])
        buildDealSearches(subs[1])
        showDealSub(getPreferences(MODE_PRIVATE).getInt("deal_sub", 0))
    }

    private fun showDealSub(i: Int) {
        dealSubPages.forEachIndexed { k, v -> v.visibility = if (k == i) View.VISIBLE else View.GONE }
        dealSubButtons.forEachIndexed { k, b ->
            val on = k == i
            b.setTextColor(if (on) getColor(R.color.accent_light) else 0xFFDBE6F3.toInt())
            b.typeface = if (on) CONDENSED_BOLD else Typeface.create("sans-serif-condensed-medium", Typeface.NORMAL)
            if (on) b.setBackgroundResource(R.drawable.bg_subtab_on) else b.background = null
        }
        getPreferences(MODE_PRIVATE).edit().putInt("deal_sub", i).apply()
    }

    private fun buildDealScan(root: LinearLayout) {
        val card = section(root, "Budget e occasioni")
        budgetText = TextView(this)
        card.addView(budgetText)
        card.addView(row(button("Cerca occasioni") {
            val running = Poller.last?.optJSONObject("scan")?.optBoolean("running") == true
            background({ if (running) Api.cancelScan(this) else Api.startScan(this) }) { r ->
                r.optString("error").takeIf { it.isNotEmpty() && it != "null" }?.let { toast(it) }
            }
        }.also { scanButton = it }))
        scanText = TextView(this).apply { alpha = .8f; setPadding(0, px(6), 0, 0) }
        card.addView(scanText)
        scanBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        card.addView(scanBox)
    }

    private fun buildDealSearches(root: LinearLayout) {
        val srch = section(root, "Ricerche specifiche")
        srch.addView(TextView(this).apply {
            alpha = .75f
            text = "Filtri Futbin (ruolo, campionato, overall, PlayStyle…). Creale qui o dalla dashboard; girano una alla volta sul server."
            setPadding(0, 0, 0, px(6))
        })
        searchesAllButton = button("Avvia tutte") {
            background({ Api.runAllSearches(this) }) { r ->
                r.optString("error").takeIf { it.isNotEmpty() && it != "null" }?.let { toast(it) }
                    ?: toast("Messe in coda")
            }
        }
        val newBtn = button("＋ Nuova") {
            SearchDialog.show(this) { }
        }
        srch.addView(row(newBtn, searchesAllButton))
        searchesBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        srch.addView(searchesBox)
    }

    private fun buildHistory(root: LinearLayout) {
        val card = section(root, "Saldo vendite")
        pnlPeriod = getSharedPreferences("ui", MODE_PRIVATE).getString("pnl_period", "week") ?: "week"
        val periods = listOf("week" to "7 giorni", "month" to "Questo mese", "d30" to "30 giorni", "all" to "Tutto")
        val btns = periods.map { (key, label) ->
            button(label) {
                pnlPeriod = key
                getSharedPreferences("ui", MODE_PRIVATE).edit().putString("pnl_period", key).apply()
                pnlButtons.forEach { (k, b) -> markChoice(b, k == key) }
                renderPnl()
            }.also { markChoice(it, key == pnlPeriod) }
        }
        pnlButtons = periods.map { it.first }.zip(btns)
        card.addView(row(*btns.toTypedArray()))
        pnlText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f); setPadding(0, px(10), 0, 0) }
        card.addView(pnlText)

        recentText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f) }
        section(root, "Ultime operazioni").addView(recentText)
        simText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f) }
        section(root, "🧪 Simulazione").addView(simText)
    }

    private fun buildSettings(root: LinearLayout) {
        var card = section(root, "Collegamento")
        serverField = EditText(this).apply {
            hint = "Indirizzo server, es. http://192.168.1.10:8765"
            inputType = InputType.TYPE_TEXT_VARIATION_URI
            setText(Api.server(this@MainActivity))
        }
        tokenField = EditText(this).apply {
            hint = "Token (lo trovi nella dashboard)"
            setText(Api.token(this@MainActivity))
        }
        card.addView(serverField)
        card.addView(tokenField)
        card.addView(row(button("Salva e collega") {
            Api.save(this, serverField.text.toString(), tokenField.text.toString())
            Poller.publish(null, null)
            Background.apply(this)
            if (Background.realtime(this)) PollService.restart(this)
            startLivePoll()
            toast("Collegamento avviato")
        }))

        card = section(root, "Notifiche")
        card.addView(TextView(this).apply {
            alpha = .8f
            text = "Normale: nessun servizio fisso. Con l'app chiusa il telefono controlla il server ogni " +
                "~15 minuti e mostra le notifiche (vendite, avvisi). Le proposte di acquisto durano 90 secondi: " +
                "per riceverle subito senza consumare batteria attiva le notifiche Telegram nella dashboard " +
                "del server (pulsanti Compra/Ignora e \"Apri app\"), oppure usa la modalità tempo reale."
        })
        realtimeSwitch = Switch(this).apply {
            text = "Tempo reale (icona fissa, più batteria)"
            isChecked = Background.realtime(this@MainActivity)
            setPadding(0, px(8), 0, 0)
            setOnCheckedChangeListener { _, on ->
                Background.setRealtime(this@MainActivity, on)
                batteryButton.visibility = if (on) View.VISIBLE else View.GONE
                startLivePoll()
            }
        }
        card.addView(realtimeSwitch)
        batteryButton = button("Escludi dall'ottimizzazione batteria") { askBatteryExemption() }
        batteryButton.visibility = if (Background.realtime(this)) View.VISIBLE else View.GONE
        card.addView(row(batteryButton))

        card = section(root, "Parametri di trading")
        val numbers = ArrayList<View>()
        for (s in TRADE_SETTINGS) {
            if (s.isSwitch) {
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                val sw = Switch(this).apply { text = s.label; setPadding(0, px(8), 0, 0) }
                tradeFields[s.key] = s to sw
                card.addView(sw)
            } else {
                val f = EditText(this).apply {
                    inputType = InputType.TYPE_CLASS_NUMBER or
                        (if (s.decimals) InputType.TYPE_NUMBER_FLAG_DECIMAL else 0)
                }
                tradeFields[s.key] = s to f
                numbers.add(labeled(s.label, f))
                if (numbers.size == 2) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
            }
            s.hint?.let { h ->
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                card.addView(TextView(this).apply { text = h; alpha = .6f; textSize = 11f })
            }
            if (s.key == "scan_roi_base_pct") {
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                profitText = TextView(this).apply {
                    setTypeface(typeface, Typeface.BOLD); setPadding(0, px(6), 0, px(6))
                }.also { card.addView(it) }
            }
            if (s.key == "max_buy_linked") {
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                spendText = TextView(this).apply {
                    setTypeface(typeface, Typeface.BOLD); setPadding(0, px(6), 0, px(6))
                }.also { card.addView(it) }
            }
        }
        if (numbers.isNotEmpty()) card.addView(row(*numbers.toTypedArray()))
        card.addView(TextView(this).apply {
            alpha = .7f
            textSize = 12f
            text = "Gli stessi parametri della dashboard. Auto compra e auto vendi globali sono nella scheda " +
                "Stato. I campi che il server non conosce (versione vecchia) restano nascosti."
        })
        card.addView(row(button("Salva") { saveTradeSettings() }))

        card = section(root, "Aggiornamenti")
        val (ver, code) = AppUpdates.localVersion(this)
        card.addView(TextView(this).apply { text = "Autore: Kadam"; alpha = .7f })
        card.addView(TextView(this).apply { text = "Versione installata $ver (rev $code)"; alpha = .7f })
        updateText = TextView(this).apply { text = AppUpdates.lastCheck(this@MainActivity) }
        card.addView(updateText)
        serverUpdateText = TextView(this).apply { alpha = .7f; visibility = View.GONE }
        card.addView(serverUpdateText)
        card.addView(row(button("Controlla aggiornamenti") {
            updateText.text = "Controllo aggiornamenti…"
            AppUpdates.check(this, false, updateText)
            checkServerUpdate()
        }))
    }

    /** Con l'app parte anche il controllo del server, che se trova una versione nuova si aggiorna da solo. */
    private fun checkServerUpdate() {
        if (Api.server(this).isEmpty()) return
        serverUpdateText.visibility = View.VISIBLE
        serverUpdateText.text = "Server: controllo aggiornamenti…"
        Thread {
            val msg = try {
                var s = Api.checkServerUpdate(this)
                var waited = 0
                while (s.optBoolean("checking") && waited < 60) {
                    Thread.sleep(1000); waited++
                    s = Api.serverUpdate(this)
                }
                when {
                    s.optBoolean("installing") -> "Server: installazione ${s.optJSONObject("remote")?.optString("version")}…"
                    s.optBoolean("checking") -> "Server: controllo ancora in corso"
                    else -> "Server: " + s.optString("message").substringAfter(" · ")
                }
            } catch (e: Exception) {
                "Server: controllo non riuscito (${e.message})"
            }
            runOnUiThread { serverUpdateText.text = msg }
        }.start()
    }

    /** Valori dal server; i parametri che il server non manda (versione vecchia) si nascondono. */
    private fun fillTradeSettings(settings: JSONObject) {
        for ((key, pair) in tradeFields) {
            val (s, v) = pair
            val shown = if (s.isSwitch) v else v.parent as View
            shown.visibility = if (settings.has(key)) View.VISIBLE else View.GONE
            if (!settings.has(key)) continue
            if (v is Switch) v.isChecked = settings.optBoolean(key)
            else if (v is EditText) {
                val d = settings.optDouble(key)
                v.setText(if (d % 1.0 == 0.0) d.toLong().toString() else d.toString())
            }
        }
    }

    private fun saveTradeSettings() {
        val settings = Poller.last?.optJSONObject("settings")
        if (settings == null) { toast("Server non collegato"); return }
        val values = JSONObject()
        for ((key, pair) in tradeFields) {
            if (!settings.has(key)) continue
            val (s, v) = pair
            if (v is Switch) { values.put(key, v.isChecked); continue }
            val n = (v as EditText).text.toString().trim().replace(',', '.').toDoubleOrNull()
            if (n == null || n < s.min || n > s.max) {
                val range = if (s.max == Double.MAX_VALUE) "almeno ${fmtNum(s.min)}" else "da ${fmtNum(s.min)} a ${fmtNum(s.max)}"
                toast("${s.label}: $range")
                v.requestFocus()
                return
            }
            if (s.decimals) values.put(key, n) else values.put(key, n.toLong())
        }
        background({ Api.saveSettings(this, values) }) {
            budgetFieldsFilled = false  // il server può correggere i valori: si ricaricano al prossimo aggiornamento
            toast("Salvato")
        }
    }

    private fun fmtNum(d: Double) = if (d % 1.0 == 0.0) d.toLong().toString() else d.toString()

    // ---------------------------------------------------------------- dati
    /** Una risposta inattesa del server non deve chiudere l'app: si mostra l'errore nello stato. */
    private fun render() {
        if (isFinishing || isDestroyed) return
        try {
            renderUnsafe()
        } catch (e: Exception) {
            statusText.text = "⚠️ Dati del server non leggibili: ${e.message ?: e.javaClass.simpleName}"
        }
    }

    private fun renderUnsafe() {
        val s = Poller.last
        val err = Poller.lastError
        if (Api.server(this).isEmpty()) {
            statusText.text = "Apri Impostazioni, inserisci indirizzo e token del server, poi \"Salva e collega\"."
            return
        }
        if (err != null || s == null) {
            statusText.text = if (err != null) "❌ Server non raggiungibile: $err" else "Connessione in corso…"
            return
        }
        val script = s.optJSONObject("script") ?: JSONObject()
        val paused = script.optString("paused_reason")
        statusText.text = buildString {
            val sv = s.optString("server_version")
            append(if (sv.isEmpty()) "⚠️ Server collegato ma NON aggiornato: scheda giocatore e watchlist non " +
                "disponibili. Dashboard → Aggiornamenti → Aggiorna ora\n" else "✅ Server collegato (versione $sv)\n")
            append(if (script.optBoolean("online")) "🟢 Web App collegata" else "🔴 Web App non collegata")
            append(" · crediti ${Api.coins(script.opt("coins"))}")
            append(" · ricerche/ora ${script.optInt("searches_hour")}")
            if (paused.isNotEmpty()) append("\n⏸ IN PAUSA: $paused (risolvi nella Web App)")
        }
        updatingSwitch = true
        val settings = s.optJSONObject("settings")
        monitorSwitch.isChecked = settings?.optBoolean("monitor_enabled") == true
        updatingSwitch = false
        renderBudget(s)

        pendingBox.removeAllViews()
        val pending = s.optJSONArray("pending")
        val n = pending?.length() ?: 0
        if (n == 0) pendingBox.addView(TextView(this).apply { text = "Nessuna proposta."; alpha = .7f })
        for (i in 0 until n) pending?.optJSONObject(i)?.let { pendingBox.addView(proposalCard(it)) }
        pendingHint.text = if (n == 0) "" else "🔔 $n proposte in attesa: tocca per vederle"
        pendingHint.visibility = if (n == 0) View.GONE else View.VISIBLE
        tabs[TAB_PROPOSALS].text = if (n == 0) tabNames[TAB_PROPOSALS] else "🔔\nProposte ($n)"

        val sm = s.optJSONObject("summary") ?: JSONObject()
        summaryText.text = "Acquisti ${sm.optInt("bought_n")} (${Api.coins(sm.opt("bought_coins"))}) · " +
            "Vendite ${sm.optInt("sold_n")} (netto ${Api.coins(sm.opt("sold_net"))})\n" +
            "Spesi oggi ${Api.coins(sm.opt("spent_today"))}"

        renderPlayers(s)
        renderSearches(s)
        syncSwitches()

        val recent = s.optJSONArray("recent")
        recentText.text = (0 until (recent?.length() ?: 0)).joinToString("\n") {
            val p = recent?.optJSONObject(it) ?: JSONObject()
            "${Api.describe(p).first} → ${p.optString("status")}" +
                (p.optString("message").takeIf { m -> m.isNotEmpty() && m != "null" }?.let { m -> " ($m)" } ?: "")
        }.ifEmpty { "—" }

        lastPnl = s.optJSONObject("pnl")
        renderPnl()

        val sim = s.optJSONObject("sim")
        simText.text = if (sim == null) "—" else {
            val m = sim.optJSONObject("summary") ?: JSONObject()
            val trades = sim.optJSONArray("trades") ?: JSONArray()
            val head = if (m.optInt("n") == 0) "Nessuna operazione simulata: seleziona giocatori in Watchlist e attiva la simulazione."
            else "${m.optInt("n")} acquisti simulati · ${m.optInt("sold")} vendute (netto ${Api.coins(m.opt("profit"))}) · " +
                "${m.optInt("open")} in vendita"
            head + (0 until trades.length()).joinToString("") {
                val t = trades.optJSONObject(it) ?: JSONObject()
                "\n${t.optString("name")}: comprato ${Api.coins(t.opt("buy_price"))} → " +
                    (if (t.optString("status") == "sold") "venduto ${Api.coins(t.opt("sell_price"))}, profitto ${Api.coins(t.opt("profit"))}"
                    else "in vendita a ${Api.coins(t.opt("sell_price"))}")
            }
        }
    }

    /** Attivo o passivo delle vendite concluse nel periodo scelto (incasso netto tassa EA meno costo). */
    private fun renderPnl() {
        val pnl = lastPnl
        if (pnl == null) { pnlText.text = "Aggiorna il server per vedere il saldo."; return }
        val r = pnl.optJSONObject(pnlPeriod) ?: pnl.optJSONObject("all") ?: JSONObject()
        val profit = r.optLong("profit")
        val head = (if (profit < 0) "Passivo " else "Attivo ") + (if (profit > 0) "+" else "") + Api.coins(profit)
        val body = "\n${r.optInt("n")} vendite · incasso netto ${Api.coins(r.optLong("revenue"))} · " +
            "costo ${Api.coins(r.optLong("cost"))}\nIn utile ${r.optInt("wins")} · in perdita ${r.optInt("losses")}" +
            (if (r.optInt("unmatched_n") > 0) "\nEscluse ${r.optInt("unmatched_n")} vendite di carte non comprate " +
                "da qui (incasso ${Api.coins(r.optLong("unmatched_revenue"))}, costo sconosciuto)" else "")
        pnlText.text = SpannableString(head + body).apply {
            setSpan(StyleSpan(Typeface.BOLD), 0, head.length, 0)
            setSpan(ForegroundColorSpan(if (profit < 0) Color.rgb(0xE5, 0x48, 0x4D) else Color.rgb(0x30, 0xA4, 0x6C)),
                0, head.length, 0)
        }
    }

    private fun renderPlayers(s: JSONObject) {
        val players = s.optJSONArray("players") ?: JSONArray()
        val st = s.optJSONObject("settings")
        val slPct = if (st?.optBoolean("stop_loss_enabled", true) == true) st.optDouble("stop_loss_pct", 0.0) else 0.0
        val key = players.toString() + slPct
        if (key == playersShown) return  // non ricreare la lista a ogni aggiornamento se non cambia
        playersShown = key
        lastPlayers = players
        val ids = (0 until players.length()).mapNotNull { players.optJSONObject(it)?.optLong("id") }.toSet()
        selectedIds.retainAll(ids)  // giocatori rimossi dalla watchlist
        playersBox.removeAllViews()
        if (players.length() == 0) {
            playersBox.addView(TextView(this).apply {
                text = "Nessun giocatore: aggiungili dalla dashboard o con \"Segui\" nelle occasioni."; alpha = .7f
            })
        }
        for (i in 0 until players.length()) {
            val p = players.optJSONObject(i) ?: continue
            val id = p.optLong("id")
            val rating = if (p.isNull("rating")) "" else " ${p.optInt("rating")}"
            val ch = if (p.isNull("change_24h")) "" else
                " (%s%.1f%%)".format(if (p.optDouble("change_24h") > 0) "+" else "", p.optDouble("change_24h"))
            val r = p.optJSONObject("rule")
            val auto = p.optJSONObject("auto")
            val sim = r?.optInt("simulate") == 1
            // profitto al prezzo massimo, tassa EA 5% inclusa (come net_after_tax del server)
            val maxBuy = r?.optLong("max_buy") ?: 0L
            val sell = p.optLong("target_sell")
            val profitText = if (maxBuy > 0 && sell > 0) "Profitto ${Api.coins(sell * 95 / 100 - maxBuy)}" else ""
            // perdita se scatta lo stop loss: rivenduta a -slPct dal prezzo max, tassa EA 5% inclusa
            val stopText = if (maxBuy > 0 && slPct > 0) {
                val loss = Math.floor(maxBuy * (1 - slPct / 100) * 0.95).toLong() - maxBuy
                "Stop ${pctText(slPct).replace('.', ',')}%% → netto %.1f%% (%s)".format(java.util.Locale.ITALY, loss * 100.0 / maxBuy, Api.coins(loss))
            } else ""
            val ruleLine = when {
                r == null -> ""  // server non aggiornato: niente dati della regola
                r.optInt("enabled") == 1 || sim ->
                    (if (profitText.isEmpty()) "" else "\n$profitText") +
                        (if (stopText.isEmpty()) "" else "\n$stopText") +
                        "\ncompra ≤ ${Api.coins(r.opt("max_buy"))} · vendi ${Api.coins(p.opt("target_sell"))}" +
                        (if (sim) " · 🧪 sim" + (if (p.optInt("sim_open") > 0) " (${p.optInt("sim_open")} in vendita)" else "") else "")
                else -> "\nregola off"
            }
            // stato dei target monitorati dal server (mercato che scende, non conveniente...)
            val targetLine = p.optJSONObject("targets")?.let { t ->
                val label = when (t.optString("status")) {
                    "stale" -> "⚠️ target da rivedere"
                    "unprofitable" -> "⛔ non conveniente"
                    "rising" -> "📈 prezzo salito: valuta i target"
                    "stopped" -> "⛔ acquisto fermato: prezzo salito, riattiva a mano"
                    "no_price" -> "⏳ in attesa del prezzo"
                    else -> ""
                }
                if (label.isEmpty()) "" else "\n$label"
            } ?: ""
            val ab = auto?.optBoolean("buy") == true
            val asl = auto?.optBoolean("sell") == true
            // spazi non separabili: "⚡ auto compra+vendi" resta tutto sulla stessa riga
            val autoLine = if (ab || asl) " · ⚡ auto " + listOfNotNull("compra".takeIf { ab }, "vendi".takeIf { asl })
                .joinToString("+") + timingWindows(p).let { if (it.isEmpty()) "" else "\n🕒 $it" } else ""
            val check = CheckBox(this).apply {
                isChecked = id in selectedIds
                setOnCheckedChangeListener { _, on ->
                    if (on) selectedIds.add(id) else selectedIds.remove(id)
                    updateSelection()
                }
            }
            val thumb = ImageView(this).apply {
                setImageResource(R.drawable.logo)  // finché la carta non è scaricata
                scaleType = ImageView.ScaleType.FIT_CENTER
                setOnClickListener { CardDialog.show(this@MainActivity, id, p.optString("name")) }
            }
            loadThumb(id, thumb)
            val label = TextView(this).apply {
                val full = "${p.optString("name")}$rating · ${Api.coins(p.opt("last_price"))}$ch" +
                    (if (p.optInt("holdings") > 0) " · possedute ${p.optInt("holdings")}" else "") + ruleLine + autoLine + targetLine
                // profitto in verde grassetto, sopra i prezzi di acquisto e vendita
                text = SpannableString(full).apply {
                    val at = if (profitText.isEmpty()) -1 else full.indexOf("\n$profitText") + 1
                    if (at > 0) {
                        setSpan(StyleSpan(Typeface.BOLD), at, at + profitText.length, 0)
                        setSpan(ForegroundColorSpan(getColor(R.color.ok)), at, at + profitText.length, 0)
                    }
                    // stop loss in rosso grassetto, sotto il profitto
                    val sAt = if (stopText.isEmpty() || ruleLine.isEmpty()) -1 else full.indexOf("\n$stopText") + 1
                    if (sAt > 0) {
                        setSpan(StyleSpan(Typeface.BOLD), sAt, sAt + stopText.length, 0)
                        setSpan(ForegroundColorSpan(getColor(R.color.bad)), sAt, sAt + stopText.length, 0)
                    }
                }
                setPadding(px(4), px(8), 0, px(8))
                setOnClickListener { CardDialog.show(this@MainActivity, id, p.optString("name")) }
                setOnLongClickListener { playerMenu(it, p); true }
            }
            val removeBtn = button("⋮") {}.apply {
                minWidth = px(44)
                textSize = 20f
                setOnClickListener { playerMenu(it, p) }
            }
            playersBox.addView(LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                addView(check)
                addView(thumb, LinearLayout.LayoutParams(px(54), px(72)).apply { marginEnd = px(6) })
                addView(label, LinearLayout.LayoutParams(0, -2, 1f))
                addView(removeBtn, LinearLayout.LayoutParams(px(48), -2))
            })
        }
        updateSelection()
    }

    private fun renderBudget(s: JSONObject) {
        val b = s.optJSONObject("budget") ?: JSONObject()
        val settings = s.optJSONObject("settings") ?: JSONObject()
        if (!budgetFieldsFilled && settings.has("reserve_pct")) {
            fillTradeSettings(settings)
            budgetFieldsFilled = true
        }
        budgetText.text = if (b.isNull("available")) "Budget: crediti sconosciuti (apri la Web App con lo userscript)"
        else "Budget ${Api.coins(b.opt("available"))} = crediti ${Api.coins(b.opt("coins"))} − riserva " +
            "${b.optInt("reserve_pct")}% (${Api.coins(b.opt("reserve"))}) − in corso ${Api.coins(b.opt("committed"))}"
        val profitTop = settings.optDouble("min_trade_profit", 0.0)
        val roiTop = settings.optDouble("scan_roi_top_pct", 0.0)
        val roiBase = minOf(settings.optDouble("scan_roi_base_pct", 0.0), roiTop)
        if (roiTop > 0) {
            val pct = { d: Double -> String.format(java.util.Locale.ITALY, "%.1f%%", d).replace(",0%", "%") }
            profitText?.text = "Profitto minimo BASE: ${Api.coins((profitTop * roiBase / roiTop).toLong())} " +
                "(${Api.coins(profitTop.toLong())} × ${pct(roiBase)} ÷ ${pct(roiTop)})\n" +
                "Prezzo minimo della ricerca: ${Api.coins((profitTop * 100 / roiTop).toLong())} " +
                "(profitto TOP ÷ ${pct(roiTop)})"
        }
        spendText?.text = if (b.isNull("available")) "Max totale spendibile: crediti sconosciuti (apri la Web App)"
        else "Max totale spendibile: ${Api.coins(b.opt("available"))} (crediti ${Api.coins(b.opt("coins"))} − " +
            "riserva ${b.optInt("reserve_pct")}% − in corso ${Api.coins(b.opt("committed"))})\n" +
            "Max singolo acquisto: " + (if (b.optInt("max_single") > 0 && b.optInt("max_single") < b.optInt("available"))
                Api.coins(b.opt("max_single")) else "${Api.coins(b.opt("available"))} (= max totale)")

        val sc = s.optJSONObject("scan") ?: JSONObject()
        val running = sc.optBoolean("running")
        scanButton.text = if (running) "Annulla ricerca" else "Cerca occasioni"
        val error = sc.optString("error").takeIf { it.isNotEmpty() && it != "null" }
        val summary = sc.optJSONObject("info")?.optString("summary")?.takeIf { it.isNotEmpty() }
            ?.let { "\n$it" } ?: ""
        scanText.text = when {
            running -> "⏳ ${sc.optString("progress")}"
            error != null -> "❌ $error$summary"
            sc.optDouble("finished", 0.0) > 0 -> "Short list dei migliori 10 su " +
                "${sc.optJSONObject("info")?.optInt("analyzed") ?: 0} carte analizzate: " +
                "${sc.optInt("ok_count")} nei parametri (${sc.optInt("top_count")} TOP ≥ ${Api.coins(sc.opt("min_profit"))}, " +
                "${sc.optInt("ok_count") - sc.optInt("top_count")} BASE ≥ " +
                "${Api.coins(sc.optJSONObject("info")?.opt("min_profit_base") ?: sc.opt("min_profit"))}) " +
                "(budget ${Api.coins(sc.opt("budget"))})" + autoScanText(s) + summary
            else -> "Cerca carte molto scambiate che rendono almeno il profitto minimo a scambio " +
                "(lo imposti in Impostazioni)."
        }
        scanBox.removeAllViews()
        val results = sc.optJSONArray("results") ?: return
        val rows = (0 until results.length()).mapNotNull { results.optJSONObject(it) }
        val good = rows.filter { it.optBoolean("ok") }
        good.forEach { scanBox.addView(scanCard(it)) }
        // Almeno SCAN_MIN_ROWS righe in tutto: se quelle nei parametri non bastano si completa con le scartate
        // più vicine ai parametri (il server le ordina per profitto); se bastano, niente scartate.
        val others = rows.filter { !it.optBoolean("ok") }.take((SCAN_MIN_ROWS - good.size).coerceAtLeast(0))
        if (others.isNotEmpty()) {
            scanBox.addView(TextView(this).apply {
                text = "Fuori parametri (${others.size})"
                setTypeface(typeface, Typeface.BOLD)
                alpha = .7f
                setPadding(0, px(14), 0, 0)
            })
            others.forEach { scanBox.addView(scanCard(it)) }
        }
    }

    private fun renderSearches(s: JSONObject) {
        if (!::searchesBox.isInitialized) return
        searchesBox.removeAllViews()
        val list = s.optJSONArray("searches")
        if (list == null) {
            searchesAllButton.visibility = View.GONE
            searchesBox.addView(TextView(this).apply {
                text = "Server non aggiornato: aggiornalo dalla dashboard per vedere le ricerche specifiche qui."
                alpha = .8f
            })
            return
        }
        searchesAllButton.visibility = if (list.length() >= 2) View.VISIBLE else View.GONE
        if (list.length() == 0) {
            searchesBox.addView(TextView(this).apply {
                text = "Nessuna ricerca salvata. Premi ＋ Nuova per crearne una."
                alpha = .7f
            })
            return
        }
        for (i in 0 until list.length()) {
            val search = list.optJSONObject(i) ?: continue
            searchesBox.addView(searchCard(search))
        }
    }

    private fun searchCard(s: JSONObject): View {
        val sid = s.optLong("id")
        val run = s.optJSONObject("run") ?: JSONObject()
        val results = run.optJSONArray("results") ?: JSONArray()
        val running = run.optBoolean("running")
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(10), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card_deal)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(10) }
        }
        card.addView(TextView(this).apply {
            text = s.optString("name")
            setTypeface(typeface, Typeface.BOLD)
            textSize = 15f
        })
        val chips = filterSummary(s.optJSONObject("filters") ?: JSONObject())
        if (chips.isNotEmpty()) {
            card.addView(TextView(this).apply {
                text = chips; alpha = .75f; textSize = 12f; setPadding(0, px(2), 0, px(4))
            })
        }
        val info = run.optJSONObject("info") ?: JSONObject()
        val summary = info.optString("summary").takeIf { it.isNotEmpty() }
        val status = when {
            running && run.optBoolean("queued") -> "⏳ in coda: parte quando finisce la ricerca in corso"
            running -> "⏳ ${run.optString("progress")}"
            run.optString("error").takeIf { it.isNotEmpty() && it != "null" } != null ->
                "❌ ${run.optString("error")}" + (summary?.let { "\n$it" } ?: "")
            run.optDouble("finished", 0.0) > 0 ->
                "${run.optInt("ok_count")} carte nei parametri (${run.optInt("top_count")} TOP)" +
                    " su ${results.length()}" + (summary?.let { "\n$it" }
                        ?: " · da ${Api.coins(info.opt("min_price"))} a ${Api.coins(info.opt("max_price"))}")
            else -> "Mai avviata"
        } + if (s.optInt("repeat_min") > 0) " · 🔁 ogni ${s.optInt("repeat_min")} min" else ""
        card.addView(TextView(this).apply { text = status; alpha = .85f; setPadding(0, 0, 0, px(6)) })

        val runBtn = if (running) button("Annulla") {
            background({ Api.cancelSearch(this, sid) }) { }
        } else button("Avvia") {
            background({ Api.runSearch(this, sid) }) { r ->
                r.optString("error").takeIf { it.isNotEmpty() && it != "null" }?.let { toast(it) }
            }
        }
        val editBtn = button("Modifica") { SearchDialog.show(this, s) { } }
        val open = sid in openSearchIds && results.length() > 0
        val resBtn = if (results.length() == 0) null else button(if (open) "Nascondi" else "Risultati (${results.length()})") {
            if (sid in openSearchIds) openSearchIds.remove(sid) else openSearchIds.add(sid)
            Poller.last?.let { renderSearches(it) }
        }
        val delBtn = button("✕") {
            AlertDialog.Builder(this)
                .setMessage("Eliminare la ricerca «${s.optString("name")}»?")
                .setPositiveButton("Elimina") { _, _ ->
                    background({ Api.deleteSearch(this, sid) }) {
                        openSearchIds.remove(sid)
                        toast("Eliminata")
                    }
                }
                .setNegativeButton("Annulla", null)
                .show()
        }
        card.addView(row(*listOfNotNull(runBtn, editBtn, resBtn, delBtn).toTypedArray()))

        if (open) {
            val rows = (0 until results.length()).mapNotNull { results.optJSONObject(it) }
            val good = rows.filter { it.optBoolean("ok") }
            good.forEach { card.addView(scanCard(it, sid)) }
            val others = rows.filter { !it.optBoolean("ok") }.take((SCAN_MIN_ROWS - good.size).coerceAtLeast(0))
            if (others.isNotEmpty()) {
                card.addView(TextView(this).apply {
                    text = "Fuori parametri (${others.size})"
                    setTypeface(typeface, Typeface.BOLD)
                    alpha = .7f
                    setPadding(0, px(10), 0, 0)
                })
                others.forEach { card.addView(scanCard(it, sid)) }
            }
        }
        return card
    }

    /** Riepilogo filtri senza elenchi Futbin (campionati/versioni restano come id numerici). */
    private fun filterSummary(f: JSONObject): String {
        val c = ArrayList<String>()
        fun range(a: String, b: String, u: String) {
            val lo = f.opt(a)?.takeIf { !f.isNull(a) }
            val hi = f.opt(b)?.takeIf { !f.isNull(b) }
            when {
                lo != null && hi != null -> c.add("${Api.coins(lo)}–${Api.coins(hi)}$u")
                lo != null -> c.add("≥ ${Api.coins(lo)}$u")
                hi != null -> c.add("≤ ${Api.coins(hi)}$u")
            }
        }
        f.optString("player_name").takeIf { it.isNotEmpty() && it != "null" }?.let { c.add("giocatore: $it") }
        range("min_price", "max_price", " crediti")
        range("rating_min", "rating_max", " OVR")
        f.optJSONArray("positions")?.let { arr ->
            if (arr.length() > 0) {
                val kind = when (f.optString("pos_type")) {
                    "main" -> " (principale)"; "alt" -> " (alternativo)"; else -> ""
                }
                c.add((0 until arr.length()).joinToString(", ") { RoleLabels.position(arr.optString(it)) } + kind)
            }
        }
        f.optJSONArray("roles")?.let { arr ->
            if (arr.length() > 0) {
                val lvl = f.optString("role_level").takeIf { it.isNotEmpty() }?.let { " ($it)" } ?: ""
                c.add((0 until arr.length()).joinToString(", ") { RoleLabels.role(arr.optString(it)) } + lvl)
            }
        }
        // PlayStyle base e + insieme = uno o l'altro
        val psBase = f.optJSONArray("playstyles")?.let { arr -> (0 until arr.length()).map { arr.optString(it) } }.orEmpty()
        val psPlus = f.optJSONArray("playstyles_plus")?.let { arr -> (0 until arr.length()).map { arr.optString(it) } }.orEmpty()
        val psAll = psBase.map { if (it in psPlus) "$it o +" else it } + psPlus.filter { it !in psBase }.map { "$it+" }
        if (psAll.isNotEmpty()) c.add(psAll.joinToString(", "))
        if (!f.isNull("skills_min")) c.add("skill ≥ ${f.optInt("skills_min")}★")
        if (!f.isNull("wf_min")) c.add("piede debole ≥ ${f.optInt("wf_min")}★")
        for ((key, lbl) in listOf(
            "pace_min" to "PAC", "shooting_min" to "SHO", "passing_min" to "PAS",
            "dribbling_min" to "DRI", "defending_min" to "DEF", "physical_min" to "PHY"
        )) if (!f.isNull(key)) c.add("$lbl ≥ ${f.optInt(key)}")
        if (!f.isNull("min_profit")) c.add("profitto ≥ ${Api.coins(f.opt("min_profit"))}")
        if (!f.isNull("min_sales_per_hour")) c.add("≥ ${f.optInt("min_sales_per_hour")} vendite/h")
        return c.joinToString(" · ").ifEmpty { "come la ricerca generale" }
    }

    /** Ricerca candidati automatica: ogni quante ore e quando parte la prossima. */
    private fun autoScanText(s: JSONObject): String {
        val every = s.optJSONObject("settings")?.optInt("scan_auto_every_h") ?: 0
        if (every <= 0) return ""
        val started = s.optJSONObject("scan")?.optDouble("started", 0.0) ?: 0.0
        val next = if (started > 0) " (prossima verso le " + java.text.SimpleDateFormat("HH:mm", java.util.Locale.ITALY)
            .format(java.util.Date(((started + every * 3600) * 1000).toLong())) + ")" else ""
        return "\n🔁 Automatica ogni $every ore$next"
    }

    private fun scanCard(r: JSONObject, searchId: Long? = null): View {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(10), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card_deal)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) }
        }
        val rating = if (r.isNull("rating")) "" else " ${r.optInt("rating")}"
        card.addView(TextView(this).apply {
            val rank = if (r.has("rank")) "#${r.optInt("rank")} " else ""
            val title = "$rank${r.optString("name")}$rating · ${r.optString("revision")}"
            // già in watchlist: spunta discreta prima del nome
            text = if (r.optBoolean("followed")) SpannableString("✓ $title").apply {
                setSpan(ForegroundColorSpan(getColor(R.color.accent_light) and 0x00FFFFFF or (0xB0 shl 24)), 0, 1, 0)
            } else title
            setTypeface(typeface, Typeface.BOLD)
        })
        val trend = if (r.isNull("trend_7d_pct")) "–" else "${r.optDouble("trend_7d_pct")}%"
        card.addView(TextView(this).apply {
            text = "Compra ≤ ${Api.coins(r.opt("buy_target"))} → vendi ${Api.coins(r.opt("sell_target"))}\n" +
                "Profitto ~${Api.coins(r.opt("profit"))} (" +
                (r.optString("tier").takeIf { it.isNotEmpty() }?.let { "$it " } ?: "") +
                "${r.optDouble("roi_pct")}% netto) · " +
                "${r.optDouble("sales_per_hour")} vendite/h" +
                (if (r.isNull("sales_7d")) "" else " (${Api.coins(r.opt("sales_7d"))} in 7g)") +
                " · 7g $trend${timingText(r)}"
        })
        if (!r.optBoolean("ok")) {
            card.alpha = .65f
            card.addView(TextView(this).apply { text = "⚠ ${r.optString("note")}"; setTypeface(typeface, Typeface.ITALIC) })
        }
        // tocco sulla carta = scheda; le scartate non hanno l'ID EA, lo ricava il server da Futbin
        card.setOnClickListener {
            if (!r.isNull("ea_id")) CardDialog.show(this, r.optLong("ea_id"), r.optString("name"))
            else background({ Api.scanEaId(this, r.optLong("futbin_id"), searchId) }) { res ->
                if (res.optBoolean("ok")) {
                    r.put("ea_id", res.optLong("ea_id"))
                    CardDialog.show(this, res.optLong("ea_id"), r.optString("name"))
                } else toast(res.optString("error"))
            }
        }
        val cardButton = if (r.isNull("ea_id")) null else
            button("Scheda") { CardDialog.show(this, r.optLong("ea_id"), r.optString("name")) }
        if (r.optBoolean("followed")) {
            card.addView(TextView(this).apply { text = "✓ Seguita"; alpha = .7f })
            cardButton?.let { card.addView(row(it)) }
        } else {
            // anche fuori parametri: in manuale si può mettere in watchlist (l'auto filtra solo le "ok")
            val id = r.optLong("futbin_id")
            card.addView(row(*listOfNotNull(cardButton, button("Segui") {
                background({ Api.follow(this, id, searchId) }) { res ->
                    toast(when {
                        !res.optBoolean("ok") -> res.optString("error")
                        !res.optBoolean("verified") -> "Seguita: controlla che sia la versione giusta"
                        else -> "Seguita: regola di acquisto attivata"
                    })
                }
            }).toTypedArray()))
        }
        return card
    }

    private fun proposalCard(p: JSONObject): View {
        val id = p.optLong("id")
        val isBuy = p.optString("kind") == "buy"
        val (t, sub) = Api.describe(p)
        val left = (p.optDouble("expires") - System.currentTimeMillis() / 1000.0).toInt()
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(10), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card_buy)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(8) }
        }
        card.addView(TextView(this).apply { text = t; setTypeface(typeface, Typeface.BOLD) })
        card.addView(TextView(this).apply { text = "$sub\nScade tra ${maxOf(left, 0)}s" })
        val priceField = if (!isBuy) EditText(this).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            setText(p.optInt("sell_price").toString())
            hint = "Prezzo di vendita"
        } else null
        priceField?.let { card.addView(it) }
        card.addView(row(
            button(if (isBuy) "Compra" else "Metti in vendita") {
                val sp = priceField?.text?.toString()?.toIntOrNull()
                background({ Api.approve(this, id, sp) }) { r -> toast(if (r.optBoolean("ok")) "Approvata" else r.optString("error")) }
            },
            button("Ignora") { background({ Api.reject(this, id) }) { toast("Ignorata") } },
            button("Scheda") { CardDialog.show(this, p.optLong("player_id"), p.optString("name")) },
        ))
        return card
    }

    private fun askBatteryExemption() {
        val pm = getSystemService(PowerManager::class.java)
        if (pm.isIgnoringBatteryOptimizations(packageName)) {
            toast("Ottimizzazione batteria già disattivata")
            return
        }
        // elenco di sistema (nessun permesso speciale richiesto): l'utente sceglie l'app e "Non ottimizzare"
        toast("Cerca A-Team FC Market e scegli \"Non ottimizzare\"")
        try {
            startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
        } catch (e: Exception) {
            startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
        }
    }

    // ---------------------------------------------------------------- layout
    /**
     * Da Android 15 l'app disegna sotto le barre di sistema: i margini delle barre (e della tastiera)
     * vanno aggiunti a mano, altrimenti intestazione e schede finiscono sotto ora/pulsanti.
     */
    @Suppress("DEPRECATION")
    private fun edgeToEdge(root: View) {
        window.statusBarColor = Color.TRANSPARENT
        window.navigationBarColor = Color.TRANSPARENT
        if (Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
        } else {
            root.systemUiVisibility = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
                View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION
        }
        root.setOnApplyWindowInsetsListener { v, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                val ime = insets.getInsets(WindowInsets.Type.ime())
                v.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, ime.bottom))
            } else {
                v.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
            }
            insets
        }
    }

    /** Pagina scorrevole di una scheda: ritorna il contenitore dei riquadri. */
    private fun page(frame: FrameLayout): LinearLayout {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), 0, px(12), px(16))
        }
        val scroll = ScrollView(this).apply { addView(content); visibility = View.GONE }
        frame.addView(scroll, FrameLayout.LayoutParams(-1, -1))
        pages.add(scroll)
        return content
    }

    private fun tabBar() = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        setBackgroundResource(R.drawable.bg_tabbar)
        tabNames.forEachIndexed { i, name ->
            val tab = TextView(this@MainActivity).apply {
                text = name
                gravity = Gravity.CENTER
                textSize = 11f
                setLineSpacing(0f, 1.1f)
                setPadding(0, px(8), 0, px(8))
                setOnClickListener { showTab(i) }
            }
            tabs.add(tab)
            addView(tab, LinearLayout.LayoutParams(0, -2, 1f))
        }
    }

    private fun showTab(i: Int) {
        currentTab = i.coerceIn(0, pages.size - 1)
        pages.forEachIndexed { k, v -> v.visibility = if (k == currentTab) View.VISIBLE else View.GONE }
        tabs.forEachIndexed { k, t ->
            val on = k == currentTab
            t.setTextColor(getColor(if (on) R.color.accent else R.color.muted))
            t.typeface = if (on) CONDENSED_BOLD else Typeface.DEFAULT
        }
    }

    // ---------------------------------------------------------------- helpers
    private fun <T> background(work: () -> T, then: ((T) -> Unit)? = null) {
        Thread {
            try {
                val r = work()
                runOnUiThread { then?.invoke(r) }
            } catch (e: Exception) {
                runOnUiThread { toast("Errore: ${e.message}") }
            }
        }.start()
    }

    private fun background(work: () -> Unit) = background<Unit>(work, null)

    /** Immagine della carta (la stessa della scheda) nella riga della Watchlist; se manca resta il logo. */
    private fun loadThumb(id: Long, view: ImageView) {
        if (thumbs.containsKey(id)) { thumbs[id]?.let { view.setImageBitmap(it) }; return }
        thumbs[id] = null
        Thread {
            val bmp = try {
                Api.bytes(this, "/api/card/$id/image").let { BitmapFactory.decodeByteArray(it, 0, it.size) }
            } catch (e: Exception) { null }
            runOnUiThread {
                if (bmp != null) { thumbs[id] = bmp; view.setImageBitmap(bmp) } else thumbs.remove(id)
            }
        }.start()
    }

    private fun px(v: Int) = (v * dp).toInt()
    private fun toast(m: String) = Toast.makeText(this, m, Toast.LENGTH_SHORT).show()
    /** Intestazione: stemma + nome + versione, come la barra della dashboard. */
    private fun header() = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        setBackgroundResource(R.drawable.bg_header)
        setPadding(px(14), px(10), px(14), px(12))
        addView(ImageView(this@MainActivity).apply {
            setImageResource(R.drawable.logo)  // icona FreshPack in drawable-nodpi: dimensione fissa
            scaleType = ImageView.ScaleType.FIT_CENTER
        }, LinearLayout.LayoutParams(px(46), px(46)))
        val (ver, _) = AppUpdates.localVersion(this@MainActivity)
        addView(LinearLayout(this@MainActivity).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), 0, 0, 0)
            addView(TextView(this@MainActivity).apply {
                text = SpannableString("A-TEAM FC MARKET").apply {
                    setSpan(ForegroundColorSpan(getColor(R.color.accent_light)), 0, 6, 0)
                }
                textSize = 20f; typeface = CONDENSED_BOLD; letterSpacing = .04f
            })
            addView(TextView(this@MainActivity).apply {
                text = "FC27 · trading assistito · v$ver · Autore: Kadam"
                textSize = 12f; setTextColor(getColor(R.color.muted))
            })
        })
    }

    /** Riquadro con titolo di sezione: ritorna il contenitore in cui aggiungere i controlli. */
    private fun section(root: LinearLayout, t: String): LinearLayout {
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundResource(R.drawable.bg_card)
            setPadding(px(14), px(10), px(14), px(14))
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(12) }
        }
        card.addView(TextView(this).apply {
            text = t.uppercase(); textSize = 15f; typeface = CONDENSED_BOLD; letterSpacing = .06f
            setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.bg_section_mark, 0, 0, 0)
            compoundDrawablePadding = px(8)
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, px(4), 0, px(6))
        })
        root.addView(card)
        return card
    }

    private fun button(t: String, onClick: () -> Unit) = Button(this).apply {
        text = t; isAllCaps = false
        typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        styleAsButton()
        minHeight = px(44)
        setOnClickListener { onClick() }
    }
    private fun numberField(h: String) = EditText(this).apply { inputType = InputType.TYPE_CLASS_NUMBER; hint = h }
    private fun labeled(label: String, v: View) = LinearLayout(this).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(0, 0, px(8), 0)
        addView(TextView(this@MainActivity).apply { text = label; textSize = 12f; alpha = .7f })
        addView(v)
    }
    /** Scelta fra più bottoni (es. periodo del saldo): blu se attiva, riquadro scuro se no.
     *  Non si usa alpha: l'animazione di pressione la riporta a 1. */
    private fun markChoice(b: Button, on: Boolean) {
        if (on) b.styleAsButton()
        else {
            b.background = GradientDrawable().apply {
                setColor(getColor(R.color.chip)); cornerRadius = px(10).toFloat()
                setStroke(px(1), Color.argb(0x29, 255, 255, 255))
            }
            b.setTextColor(getColor(R.color.muted))
        }
    }

    private fun row(vararg views: View) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        isBaselineAligned = false  // altrimenti un testo rimpicciolito sposta in basso il suo bottone
        gravity = Gravity.CENTER_VERTICAL
        setPadding(0, px(6), 0, 0)
        // stessa dimensione di testo per tutti i bottoni della riga: quella del più stretto
        val btns = views.filterIsInstance<Button>()
        if (btns.size > 1) addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            if (btns.any { it.width == 0 }) return@addOnLayoutChangeListener
            val min = btns.minOf { it.textSize }
            btns.filter { it.textSize > min + .5f }.forEach {
                it.setAutoSizeTextTypeWithDefaults(TextView.AUTO_SIZE_TEXT_TYPE_NONE)
                it.setTextSize(TypedValue.COMPLEX_UNIT_PX, min)
            }
        }
        views.forEachIndexed { i, v ->
            // bottoni affiancati: testo su una riga, rimpicciolito se non ci sta (mai "Modific/a")
            if (v is Button) {
                v.maxLines = 1
                v.setPadding(px(4), v.paddingTop, px(4), v.paddingBottom)
                v.setAutoSizeTextTypeUniformWithConfiguration(9, (v.textSize / resources.displayMetrics.scaledDensity).toInt().coerceAtLeast(10), 1, TypedValue.COMPLEX_UNIT_SP)
            }
            addView(v, LinearLayout.LayoutParams(0, -2, 1f).apply { if (i > 0) marginStart = px(8) })
        }
    }
}

/** Un parametro di trading come nella dashboard; isSwitch = vero/falso, altrimenti numero da min a max. */
class TradeSetting(
    val key: String, val label: String,
    val min: Double = 0.0, val max: Double = Double.MAX_VALUE,
    val decimals: Boolean = false, val isSwitch: Boolean = false, val hint: String? = null,
)

/** Stesso ordine e stessi limiti della dashboard (server/static/index.html, "Parametri di trading"). */
val TRADE_SETTINGS = listOf(
    TradeSetting("stop_loss_pct", "Stop loss (%)", 0.0, 50.0, decimals = true,
        hint = "Carta comprata e non ancora in vendita: se la media dei siti scende sotto il prezzo " +
            "d'acquisto di questa percentuale si vende comunque, al prezzo reale della Web App (0 = spento)."),
    TradeSetting("reserve_pct", "Riserva crediti (%)", 0.0, 100.0),
    TradeSetting("min_trade_profit", "Profitto minimo TOP"),
    TradeSetting("scan_roi_top_pct", "Rendimento TOP (%)", 0.5, 100.0, decimals = true),
    TradeSetting("scan_roi_base_pct", "Rendimento BASE (%)", 0.5, 100.0, decimals = true,
        hint = "Rendimenti netti, tassa EA 5% inclusa (profitto ÷ acquisto). TOP: almeno il profitto minimo TOP " +
            "e il rendimento TOP. BASE: profitto minimo scalato come i rendimenti; sotto BASE fuori parametri."),
    TradeSetting("max_coins_per_buy", "Max singolo acquisto",
        hint = "Nessuna proposta e nessuna carta della ricerca sopra questa cifra (0 = solo il max totale)."),
    TradeSetting("max_buy_linked", "Max singolo acquisto = max totale", isSwitch = true,
        hint = "Il limite per carta diventa crediti − riserva − in corso e la cifra sopra non conta."),
    TradeSetting("daily_spend_limit", "Limite spesa giornaliero"),
    TradeSetting("search_delay_sec", "Pausa tra ricerche (s)", 3.0),
    TradeSetting("max_searches_per_hour", "Max ricerche / ora", 10.0),
    TradeSetting("price_check_every_min", "Prezzo giocatori in acquisto ogni (min)", 1.0, 1440.0),
    TradeSetting("scan_auto_every_h", "Ricerca candidati ogni (ore, 0 = a mano)", 0.0, 72.0),
    TradeSetting("scan_top", "Ricerca candidati: carte da analizzare", 1.0, 100.0),
    TradeSetting("scan_buy_pct", "Ricerca: percentile acquisto", 1.0, 50.0),
    TradeSetting("scan_sell_pct", "Ricerca: percentile vendita", 50.0, 99.0),
    TradeSetting("scan_max_drop_7d", "Ricerca: calo max 7 giorni (%)", 0.0, 100.0),
    TradeSetting("site_spread_max_pct", "Siti: differenza max (%)", 1.0, 100.0),
    TradeSetting("proposal_ttl_sec", "Validità proposta acquisto (s)", 10.0),
    TradeSetting("sell_proposal_ttl_sec", "Validità proposta vendita (s)", 60.0),
    TradeSetting("price_drift_pct_day", "Calo atteso prezzi (%/giorno)", 0.0, 20.0),
    TradeSetting("drift_hold_hours", "Ore tra acquisto e vendita", 1.0, 168.0),
    TradeSetting("rise_stop_pct", "Stop acquisto se il prezzo sale (%, 0 = mai)", 0.0, 100.0),
    TradeSetting("notify_repeat_hours", "Non ripetere notifiche stesso giocatore (ore, 0 = mai)", 0.0, 720.0,
        hint = "Avviso o proposta per un giocatore già notificato: per queste ore niente nuova notifica, " +
            "salvo prezzo migliore. Resta comunque nell'elenco proposte e nel registro."),
    TradeSetting("site_prices", "Prezzi watchlist dai siti (Futbin, fut.gg, EasySBC)", isSwitch = true),
    TradeSetting("snipe_scan_enabled", "Cerca occasioni", isSwitch = true),
    TradeSetting("wl_calendar", "Calendario Weekend League", isSwitch = true),
    TradeSetting("auto_retarget", "Adegua target al mercato (solo al ribasso)", isSwitch = true),
)