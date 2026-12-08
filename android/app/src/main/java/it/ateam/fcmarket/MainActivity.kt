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
import android.text.method.DigitsKeyListener
import android.text.SpannableString
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import android.util.TypedValue
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.PopupMenu
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import it.ateam.fcmarket.update.AppUpdates
import org.json.JSONArray
import org.json.JSONObject

/** Schermata a schede: Stato, Proposte, Ricerca, Club, Storico e, in fondo, Impostazioni. */
class MainActivity : Activity() {

    companion object {
        const val EXTRA_TAB = "tab"
        /** Stati delle proposte (server) in parole, per "Ultime operazioni". */
        val STATUS_IT = mapOf("done" to "✅ fatto", "failed" to "❌ fallito", "uncertain" to "⚠️ esito incerto", "expired" to "scaduta",
            "rejected" to "rifiutata", "approved" to "approvata", "executing" to "in corso", "pending" to "in attesa")
        const val TAB_STATUS = 0
        const val TAB_PROPOSALS = 1
        const val TAB_DEALS = 2
        const val TAB_CLUB = 3
        const val TAB_HISTORY = 4
        const val TAB_SETTINGS = 5
        /** Categorie del registro (le assegna il server, /api/log): chiave, icona, nome. */
        val LOG_KINDS = listOf(Triple("trade", "💰", "Compravendite"), Triple("prop", "🔔", "Proposte"),
            Triple("scan", "🔎", "Ricerche"), Triple("rule", "🎯", "Watchlist e target"),
            Triple("sim", "🧪", "Simulazione"), Triple("sys", "⚙️", "Sistema"))
        private val WARN = Color.parseColor("#FFFBBF24")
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
    private lateinit var tradeButton: TextView
    private lateinit var validateButton: TextView
    private lateinit var restartButton: TextView
    private var tradingOn = true
    private var validatingWatchlist = false
    private lateinit var stopLossSwitch: Switch
    private lateinit var autoBuySwitch: Switch
    private lateinit var autoSellSwitch: Switch
    private lateinit var cycleSwitch: Switch
    private lateinit var dipSwitch: Switch
    private lateinit var simClassicSwitch: Switch
    private lateinit var simCycleSwitch: Switch
    private lateinit var timingHubSwitch: Switch
    private lateinit var timingPersonalSwitch: Switch
    private lateinit var realtimeSwitch: Switch
    private lateinit var batteryButton: Button
    private lateinit var pendingBox: LinearLayout
    private lateinit var closedBox: LinearLayout
    private lateinit var recentText: TextView
    private lateinit var simText: TextView
    private lateinit var logText: TextView
    private lateinit var logList: RecyclerView
    private val logAdapter = LogAdapter()
    // registro nello Storico: periodo ("1", "3", "7" giorni o "custom" da–a), categoria, solo avvisi
    private var logRange = "1"
    private var logFrom = 0L  // periodo da–a: inizio dei due giorni scelti (ms)
    private var logTo = 0L
    private var logKind = ""
    private var logAlerts = false
    private var logRangeButtons = listOf<Pair<String, Button>>()
    private lateinit var logDatesText: TextView
    private lateinit var logKindsBox: LinearLayout
    private lateinit var logInfoText: TextView
    private var lastPollLog: JSONArray? = null  // registro del poll: se il server è vecchio e non ha /api/log
    private var logSeq = 0
    private var logLoadedAt = 0L
    private var logRetry = false
    // Ricerca → Ciclo settimanale: dati da /api/cycle (non viaggiano nel poll)
    private lateinit var cycleInfoText: TextView
    private lateinit var cycleGroupsText: TextView
    private lateinit var cycleOnlySwitch: Switch
    private lateinit var cycleCardsBox: LinearLayout
    private lateinit var cycleOppText: TextView
    private var lastCycle: JSONObject? = null
    // saldo vendite nello Storico: periodo scelto (today, week, d30, all) e ultimi dati del server
    private lateinit var pnlText: TextView
    private lateinit var cardsText: TextView
    private val tradeWhenFmt = java.text.SimpleDateFormat("dd/MM/yy HH:mm", java.util.Locale.ITALY)
    private var pnlButtons = listOf<Pair<String, Button>>()
    private var pnlPeriod = "week"
    private var lastPnl: JSONObject? = null
    private lateinit var summaryText: TextView
    private lateinit var updateText: TextView
    private lateinit var serverUpdateText: TextView
    private lateinit var budgetText: TextView
    /** Impostazioni: max totale spendibile calcolato dal server (crediti − riserva − in corso). */
    private var spendText: TextView? = null
    /** Impostazioni: rendimenti minimi per fascia e prezzo da cui parte la ricerca, calcolati dal server. */
    private var profitText: TextView? = null
    /** Parametri di trading della dashboard (stessi nomi di /api/settings); vuoti finché il server non risponde. */
    private val tradeFields = LinkedHashMap<String, Pair<TradeSetting, View>>()
    private lateinit var scanButton: Button
    private lateinit var scanText: TextView
    /** Dettagli dell'ultima ricerca (parametri, fascia, carte trovate): nel popup ⓘ, non nel testo. */
    private var scanSummary = ""
    private lateinit var scanInfoButton: TextView
    private lateinit var scanAutoFollowSwitch: Switch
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
    // Watchlist divisa in sotto-schede: false = Attiva, true = Bloccata (regola off, acquisto fermato, non conveniente)
    private var wlBlocked = false
    private var wlSubButtons = listOf<TextView>()
    // in Attiva: filtro simulazione 0 = tutte, 1 = solo in simulazione, 2 = solo reali
    private var wlSimFilter = 0
    private var wlSimButtons = listOf<TextView>()
    private lateinit var wlSimBar: LinearLayout
    // miniature delle carte in Watchlist (null = non disponibile, non riprovare a ogni aggiornamento)
    private val thumbs = HashMap<Long, Bitmap?>()
    // nome su due righe (tipo di carta a capo) per giocatore: la lista ricreata parte gia' giusta e non lampeggia
    private val nameSplit = HashMap<Long, Boolean>()
    private lateinit var autoBox: LinearLayout
    private lateinit var autoHint: TextView
    private lateinit var ruleSwitch: Switch
    private lateinit var simSwitch: Switch
    private lateinit var selectionBox: LinearLayout
    private lateinit var selectionTitle: TextView
    private lateinit var sellAllButton: Button
    private lateinit var selectAllButton: Button
    private val pages = ArrayList<View>()
    private val tabs = ArrayList<TextView>()
    private var dealSubPages = listOf<View>()
    private var dealSubButtons = listOf<TextView>()
    private val tabNames = listOf("📡\nStato", "🔔\nProposte", "🔎\nRicerca", "👕\nClub", "📜\nStorico", "⚙️\nImpostaz.")
    private var currentTab = TAB_STATUS
    // scheda Club: giocatori del club (rosa compresa), non assegnati e lista trasferimenti letti dalla Web App su richiesta; sotto-schede Vendibili / Non scambiabili
    private var club: JSONObject? = null
    private var clubLoading = false
    private var clubLocked = false
    private var clubSort = 0  // 0 = prezzo, 1 = overall, 2 = nome
    private var clubPlace = 0  // 0 = fuori rosa (club), 1 = rosa attiva
    private var clubSubButtons = listOf<TextView>()
    private var clubPlaceButtons = listOf<TextView>()
    private var clubSortButtons = listOf<TextView>()
    private lateinit var clubInfo: TextView
    private lateinit var clubTotal: TextView
    private lateinit var clubFilter: EditText
    private lateinit var clubList: RecyclerView
    private lateinit var clubEmpty: TextView
    private val clubAdapter = ClubAdapter()
    private lateinit var clubRefreshButton: Button
    // selezione multipla in Vendibili (pressione lunga, come la Watchlist) per vendere piu' carte insieme
    private val clubSelected = LinkedHashSet<Long>()
    private lateinit var clubSelBar: LinearLayout
    private lateinit var clubSelTitle: TextView
    private lateinit var clubSellSelButton: Button
    private var budgetFieldsFilled = false
    /** Parametri che il server mandava all'ultimo riempimento: se il server si aggiorna e ne aggiunge, si riempie di nuovo. */
    private var budgetFieldsKeys = emptySet<String>()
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
        buildClub(page(frame, scroll = false))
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
            "club" -> TAB_CLUB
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
        // stop/avvia generale della compravendita, vera e simulata (server 1.9.41+): il monitoraggio continua
        tradeButton = button("") { toggleTrading() }.apply {
            setTextColor(Color.WHITE)
            typeface = Typeface.DEFAULT_BOLD
        }
        card.addView(tradeButton, LinearLayout.LayoutParams(-1, -2).apply { setMargins(0, px(4), 0, px(4)) })
        styleTradeButton()
        // rivalida target classici + controllo Bloccate (server 1.9.43+)
        validateButton = button("↻ Rivalida watchlist") { validateWatchlist() }.apply {
            setTextColor(Color.WHITE)
            typeface = Typeface.DEFAULT_BOLD
            background = GradientDrawable().apply {
                setColor(Color.rgb(0x0E, 0xA5, 0xE9)); cornerRadius = px(10).toFloat()
            }
        }
        card.addView(validateButton, LinearLayout.LayoutParams(-1, -2).apply { setMargins(0, 0, 0, px(6)) })
        // ricarica la pagina della Web App e rifà il login se serve (server 1.10.29+, userscript 1.2.39+)
        restartButton = button("🔄 Riavvia Web App") { confirmRestartWebApp() }.apply {
            setTextColor(Color.WHITE)
            typeface = Typeface.DEFAULT_BOLD
            background = GradientDrawable().apply {
                setColor(Color.rgb(0x63, 0x66, 0xF1)); cornerRadius = px(10).toFloat()
            }
        }
        card.addView(restartButton, LinearLayout.LayoutParams(-1, -2).apply { setMargins(0, 0, 0, px(6)) })
        monitorSwitch = Switch(this).apply {
            text = "🔍 Ricerche Web App"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setMonitor(this@MainActivity, on) }
            }
        }
        card.addView(monitorSwitch)
        // cosa ferma davvero l'interruttore: solo le ricerche dello userscript, non i siti ne' gli ordini approvati
        card.addView(TextView(this).apply {
            text = "Protegge l'account EA: spento, lo script nella Web App non fa ricerche e non propone " +
                "nuovi acquisti, ma i prezzi dai siti si aggiornano e le proposte già approvate vengono eseguite. " +
                "Ferma compravendita invece blocca acquisti e vendite (lo script controlla solo prezzi e liste)."
            textSize = 12f; alpha = .7f; setPadding(0, 0, 0, px(6))
        })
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
        // ciclo settimanale: globale, oppure solo per i giocatori selezionati (come auto compra/vendi)
        cycleSwitch = Switch(this).apply {
            setOnCheckedChangeListener { _, on -> if (!updatingSwitch) setCycle(on) }
        }
        // rimbalzo: solo globale (server 1.9.28+), con conferma come nella dashboard
        dipSwitch = Switch(this).apply {
            text = "📉 Rimbalzo"
            setOnCheckedChangeListener { _, on -> if (!updatingSwitch) setDip(on) }
        }
        // simulazione globale, separata per regole classiche e col ciclo (server 1.9.17+); la carta puo' forzarla
        simClassicSwitch = Switch(this).apply {
            text = "🧪 Simula classico (solo notifiche, non compra)"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "sim_classic", on) }
            }
        }
        simCycleSwitch = Switch(this).apply {
            text = "🧪 Simula ciclo (solo notifiche, non compra)"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "sim_cycle", on) }
            }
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
            addView(cycleSwitch)
            addView(TextView(this@MainActivity).apply {
                text = "Ciclo: compra solo nella finestra mer–gio e vende il sabato, con max acquisto e vendita " +
                    "fissati dal ciclo. Finestre: Impostazioni; carte e resa: Ricerca → Ciclo."
                textSize = 11f; alpha = .65f
                setPadding(0, 0, 0, px(4))
            })
            addView(dipSwitch)
            addView(simClassicSwitch)
            addView(simCycleSwitch)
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

        // giocatori seguiti: la pressione lunga li seleziona, un tocco apre la scheda
        val wl = section(root, "Watchlist")
        // sempre visibile (con giocatori in lista): seleziona o deseleziona tutta la Watchlist
        selectAllButton = button("Seleziona tutti") {
            val all = (0 until lastPlayers.length()).mapNotNull { lastPlayers.optJSONObject(it)?.optLong("id") }
            if (all.isNotEmpty() && selectedIds.containsAll(all)) selectedIds.clear() else selectedIds.addAll(all)
            playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
        }
        val wlBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundResource(R.drawable.bg_subtabbar)
        }
        wlSubButtons = listOf("✅ ATTIVA", "⛔ BLOCCATA").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 14f
                letterSpacing = .04f
                setShadowLayer(3f, 0f, 1f, 0x99000000.toInt())
                setPadding(px(4), px(12), px(4), px(12))
                setOnClickListener { showWlSub(i == 1) }
            }.also { wlBar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        wl.addView(wlBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
        wlSimBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        wlSimButtons = listOf("Tutte", "🧪 Simulazioni", "💰 Reali").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 13f
                setPadding(px(4), px(8), px(4), px(8))
                setOnClickListener { showWlSim(i) }
            }.also { wlSimBar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        wl.addView(wlSimBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(4) })
        wlBlocked = getPreferences(MODE_PRIVATE).getBoolean("wl_blocked", false)
        wlSimFilter = getPreferences(MODE_PRIVATE).getInt("wl_sim_filter", 0).coerceIn(0, 2)
        styleWlSub()
        wl.addView(selectAllButton, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(6); bottomMargin = px(8) })
        playersBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        wl.addView(playersBox)
        // sotto la lista: comparendo al primo tocco non sposta i giocatori sotto il dito
        selectionBox = selectionPanel()
        wl.addView(selectionBox)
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
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) }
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
            button("Tutto come globale") {
                val all = JSONObject().put("auto_buy", -1).put("auto_sell", -1).put("auto_timing", -1)
                // server senza ciclo globale: -1 diventerebbe "sì"
                if (Poller.last?.optJSONObject("settings")?.has("cycle_enabled") == true) all.put("cycle", -1)
                // server senza simulazione globale: -1 non esiste, la simulazione resta com'e'
                if (Poller.last?.optJSONObject("settings")?.has("sim_classic") == true) all.put("simulate", -1)
                saveRules(all,
                    "Auto, orario, ciclo e simulazione: seguono il globale")
            },
            button("Deseleziona") {
                selectedIds.clear()
                playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
            },
        ))
        box.addView(row(
            button("Rimuovi dalla watchlist") { confirmRemove(selectedIds.toList()) },
        ))
        // in fondo: vende insieme tutti i selezionati con carte nel club (stesse scelte di 💰 Vendi)
        sellAllButton = button("💰 Vendi tutti") { chooseSellAll(selectedPlayers().filter(::canSell)) }.apply {
            background = GradientDrawable().apply { setColor(Color.rgb(0xEF, 0x44, 0x44)); cornerRadius = px(10).toFloat() }
            setTextColor(Color.WHITE)
            typeface = Typeface.DEFAULT_BOLD
        }
        box.addView(sellAllButton, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) })
        return box
    }

    /** Bloccata: regola off (gruppo 3) o acquisto fermato / non conveniente (gruppo 2), come exec_info del server. */
    private fun isBlocked(p: JSONObject) = (p.optJSONObject("exec")?.optInt("group", 0) ?: 0) >= 2

    private fun showWlSub(blocked: Boolean) {
        wlBlocked = blocked
        getPreferences(MODE_PRIVATE).edit().putBoolean("wl_blocked", blocked).apply()
        styleWlSub()
        selectedIds.clear()  // la selezione vale solo per la sotto-scheda visibile
        playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
    }

    private fun styleWlSub() {
        wlSubButtons.forEachIndexed { k, b ->
            val on = (k == 1) == wlBlocked
            b.setTextColor(if (on) getColor(R.color.accent_light) else 0xFFDBE6F3.toInt())
            b.typeface = if (on) CONDENSED_BOLD else Typeface.create("sans-serif-condensed-medium", Typeface.NORMAL)
            if (on) b.setBackgroundResource(R.drawable.bg_subtab_on) else b.background = null
        }
        // il filtro simulazione vale solo in Attiva
        wlSimBar.visibility = if (wlBlocked) View.GONE else View.VISIBLE
        wlSimButtons.forEachIndexed { k, b ->
            val on = k == wlSimFilter
            b.setTextColor(if (on) getColor(R.color.accent_light) else 0xFFDBE6F3.toInt())
            b.typeface = if (on) CONDENSED_BOLD else Typeface.create("sans-serif-condensed-medium", Typeface.NORMAL)
            if (on) b.setBackgroundResource(R.drawable.bg_subtab_on) else b.background = null
        }
    }

    private fun showWlSim(i: Int) {
        wlSimFilter = i
        getPreferences(MODE_PRIVATE).edit().putInt("wl_sim_filter", i).apply()
        styleWlSub()
        selectedIds.clear()
        playersShown = ""; Poller.last?.let { renderPlayers(it) }; updateSelection()
    }

    /** Filtro simulazione di Attiva: tutte, solo in simulazione o solo reali (come l'etichetta 🧪 / 💰 della carta). */
    private fun simFilterOk(p: JSONObject) = wlBlocked || wlSimFilter == 0 || simOn(p) == (wlSimFilter == 1)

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
        val nSell = sel.count(::canSell)
        sellAllButton.visibility = if (nSell == 0) View.GONE else View.VISIBLE
        sellAllButton.text = if (nSell == n) "💰 Vendi tutti ($nSell)" else "💰 Vendi tutti ($nSell di $n con carte da vendere)"
        val who = if (n == 0) "" else if (n == 1) " · ${sel[0].optString("name")}" else " · $n selezionati"
        autoBuySwitch.text = "Auto compra (senza conferma)$who"
        autoSellSwitch.text = "Auto vendi (senza conferma)$who"
        cycleSwitch.text = "📅 Ciclo settimanale$who"
        // simulazione globale: solo senza selezione (per i selezionati c'e' l'interruttore nel riquadro selezione)
        val simGlobal = n == 0 && Poller.last?.optJSONObject("settings")?.has("sim_classic") == true
        simClassicSwitch.visibility = if (simGlobal) View.VISIBLE else View.GONE
        simCycleSwitch.visibility = simClassicSwitch.visibility
        val dipGlobal = n == 0 && Poller.last?.optJSONObject("settings")?.has("dip_enabled") == true
        dipSwitch.visibility = if (dipGlobal) View.VISIBLE else View.GONE
        val accent = getColor(if (n == 0) R.color.fg else R.color.accent_light)
        autoBuySwitch.setTextColor(accent)
        autoSellSwitch.setTextColor(accent)
        cycleSwitch.setTextColor(accent)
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

    /** Simulazione effettiva del giocatore: dal server 1.9.17 auto.sim (regola o globale), prima solo la regola. */
    private fun simOn(p: JSONObject): Boolean {
        val auto = p.optJSONObject("auto")
        return if (auto?.has("sim") == true) auto.optBoolean("sim") else p.optJSONObject("rule")?.optInt("simulate") == 1
    }

    private fun syncSwitches() {
        val sel = selectedPlayers()
        val settings = Poller.last?.optJSONObject("settings")
        updatingSwitch = true
        if (sel.isEmpty()) {
            autoBuySwitch.isChecked = settings?.optBoolean("auto_buy") == true
            autoSellSwitch.isChecked = settings?.optBoolean("auto_sell") == true
            cycleSwitch.isChecked = settings?.optBoolean("cycle_enabled") == true
            cycleSwitch.visibility = if (settings?.has("cycle_enabled") == true) View.VISIBLE else View.GONE
            dipSwitch.isChecked = settings?.optBoolean("dip_enabled") == true
            simClassicSwitch.isChecked = settings?.optBoolean("sim_classic") == true
            simCycleSwitch.isChecked = settings?.optBoolean("sim_cycle") == true
        } else {
            autoBuySwitch.isChecked = sel.all { it.optJSONObject("auto")?.optBoolean("buy") == true }
            autoSellSwitch.isChecked = sel.all { it.optJSONObject("auto")?.optBoolean("sell") == true }
            cycleSwitch.isChecked = sel.all { it.optJSONObject("auto")?.optBoolean("cycle") == true }
            ruleSwitch.isChecked = sel.all { it.optJSONObject("rule")?.optInt("enabled") == 1 }
            simSwitch.isChecked = sel.all { simOn(it) }
            val mixedBuy = sel.map { it.optJSONObject("auto")?.optBoolean("buy") == true }.distinct().size > 1
            val mixedSell = sel.map { it.optJSONObject("auto")?.optBoolean("sell") == true }.distinct().size > 1
            val mixedCycle = sel.map { it.optJSONObject("auto")?.optBoolean("cycle") == true }.distinct().size > 1
            val mixedRule = sel.map { it.optJSONObject("rule")?.optInt("enabled") == 1 }.distinct().size > 1
            val mixedSim = sel.map { simOn(it) }.distinct().size > 1
            val who = if (sel.size == 1) " · ${sel[0].optString("name")}" else " · ${sel.size} selezionati"
            autoBuySwitch.text = "Auto compra (senza conferma)$who" + if (mixedBuy) " · valori misti" else ""
            autoSellSwitch.text = "Auto vendi (senza conferma)$who" + if (mixedSell) " · valori misti" else ""
            cycleSwitch.text = "📅 Ciclo settimanale$who" + if (mixedCycle) " · valori misti" else ""
            ruleSwitch.text = "Regola attiva (cerca e propone acquisti)" + if (mixedRule) " · valori misti" else ""
            simSwitch.text = "🧪 Simulazione; spento forza acquisti reali" + if (mixedSim) " · valori misti" else ""
        }
        timingHubSwitch.isChecked = settings?.optBoolean("auto_timing_hub") == true
        timingPersonalSwitch.isChecked = settings?.optBoolean("auto_timing_personal") == true
        val slPct = settings?.optDouble("stop_loss_pct", 0.0) ?: 0.0
        stopLossSwitch.isEnabled = slPct > 0
        stopLossSwitch.isChecked = slPct > 0 && settings?.optBoolean("stop_loss_enabled", true) == true
        // netto dello stop: rivenduta a -slPct, tassa EA 5% inclusa (uguale per ogni prezzo)
        val slNet = ((1 - slPct / 100) * 0.95 - 1) * 100
        stopLossSwitch.text = if (slPct > 0)
            "Stop loss (−${pctText(slPct).replace('.', ',')}%% → netto %.1f%%)".format(java.util.Locale.ITALY, slNet) else "Stop loss (0%: impostalo nelle impostazioni)"
        updatingSwitch = false
    }

    /** Righe orario hub Futbin e/o personalizzato dalle vendite della carta. */
    private fun timingText(r: JSONObject): String {
        val lines = ArrayList<String>()
        if (!r.isNull("cheapest_hour")) {
            lines += "🕒 Futbin: compra %02d:00 (%s) · vendi %02d:00".format(
                r.optInt("cheapest_hour"), r.optString("cheapest_day"), r.optInt("dearest_hour"))
        }
        if (!r.isNull("personal_cheapest_hour")) {
            val day = r.optString("personal_cheapest_day").ifEmpty { "–" }
            lines += "🕒 Carta: compra %02d:00 (%s) · vendi %02d:00".format(
                r.optInt("personal_cheapest_hour"), day, r.optInt("personal_dearest_hour"))
        }
        return if (lines.isEmpty()) "" else "\n" + lines.joinToString("\n")
    }

    /** Rimbalzo globale: conferma solo per accenderlo, come nella dashboard. */
    private fun setDip(on: Boolean) {
        val apply = { background { Api.setSetting(this@MainActivity, "dip_enabled", on) } }
        if (!on) { apply(); return }
        AlertDialog.Builder(this)
            .setTitle("Rimbalzo")
            .setMessage("A ogni ricerca segue fino a 8 carte liquide già in calo e può comprarne una davvero, " +
                "rivendendola alla mediana. Lo sniping classico non cambia. Continuare?")
            .setPositiveButton("Attiva") { _, _ -> apply() }
            .setNegativeButton("Annulla") { _, _ -> syncSwitches() }
            .setOnCancelListener { syncSwitches() }
            .show()
    }

    /** Ciclo settimanale globale (con conferma, come nella dashboard) o dei soli giocatori selezionati. */
    private fun setCycle(on: Boolean) {
        val apply = {
            if (selectedIds.isEmpty()) background { Api.setSetting(this@MainActivity, "cycle_enabled", on) }
            else saveRules(JSONObject().put("cycle", if (on) 1 else 0),
                "Ciclo settimanale " + if (on) "attivato" else "disattivato")
        }
        if (!on || selectedIds.isNotEmpty()) { apply(); return }
        AlertDialog.Builder(this)
            .setTitle("Ciclo settimanale globale")
            .setMessage("I giocatori che seguono il globale compreranno solo nella finestra mer–gio e venderanno " +
                "il sabato, con max acquisto e vendita fissati dal ciclo. Continuare?")
            .setPositiveButton("Attiva") { _, _ -> apply() }
            .setNegativeButton("Annulla") { _, _ -> syncSwitches() }
            .setOnCancelListener { syncSwitches() }
            .show()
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
        background({ Api.saveRules(this, ids, fields) }) {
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

    /** Ciclo settimanale di un solo giocatore: 1 sì, 0 no, -1 come il globale. */
    private fun setPlayerCycle(p: JSONObject, v: Int) {
        val name = p.optString("name")
        background({ Api.saveRule(this, p.optLong("id"), JSONObject().put("cycle", v)) }) {
            toast("$name: " + when (v) { 1 -> "ciclo settimanale attivato"; 0 -> "ciclo settimanale disattivato"; else -> "ciclo come globale" })
        }
    }

    private fun setPlayerSim(p: JSONObject, v: Int) {
        val name = p.optString("name")
        background({ Api.saveRule(this, p.optLong("id"), JSONObject().put("simulate", v)) }) {
            toast("$name: " + when (v) { 1 -> "simulazione attivata"; 0 -> "compra davvero"; else -> "simulazione come globale" })
        }
    }

    /** Menu ⋮ di un giocatore della watchlist (la pressione lunga seleziona). */
    private fun playerMenu(anchor: View, p: JSONObject) {
        val id = p.optLong("id")
        PopupMenu(this, anchor).apply {
            // carta nel club (anche da tenere): si rivende da qui, come dalla ricerca manuale
            if (canSell(p)) menu.add("💰 Vendi").setOnMenuItemClickListener { chooseSell(p); true }
            else if (listedCard(p) != null) menu.add("✏️ Modifica vendita").setOnMenuItemClickListener { editListing(p); true }
            menu.add("✏️ Modifica regole").setOnMenuItemClickListener { RuleDialog.show(this@MainActivity, p); true }
            // solo acquisto: si sceglie come comprare (ora, al valore, automatica), come "Vendi"
            if (p.optJSONObject("rule")?.optInt("keep") == 1)
                menu.add("🛒 Modalità acquisto").setOnMenuItemClickListener { chooseBuy(p); true }
            // stesse voci per ogni carta: ciclo e simulazione accesi/spenti (sovrascrivono il globale) o come il globale
            val rule = p.optJSONObject("rule")
            val auto = p.optJSONObject("auto")
            val settings = Poller.last?.optJSONObject("settings")
            if (rule != null && (auto?.has("cycle") == true || rule.has("cycle"))) {
                val on = if (auto?.has("cycle") == true) auto.optBoolean("cycle") else rule.optInt("cycle") == 1
                menu.add(if (on) "📅 Disattiva ciclo settimanale" else "📅 Attiva ciclo settimanale")
                    .setOnMenuItemClickListener { setPlayerCycle(p, if (on) 0 else 1); true }
                if (settings?.has("cycle_enabled") == true)
                    menu.add("📅 Ciclo come globale").apply { isEnabled = rule.optInt("cycle", -1) >= 0 }
                        .setOnMenuItemClickListener { setPlayerCycle(p, -1); true }
            }
            if (rule != null) {
                val on = simOn(p)
                menu.add(if (on) "💰 Compra davvero (no simulazione)" else "🧪 Simula (solo notifiche)")
                    .setOnMenuItemClickListener { setPlayerSim(p, if (on) 0 else 1); true }
                if (settings?.has("sim_classic") == true)
                    menu.add("🧪 Simulazione come globale").apply { isEnabled = rule.optInt("simulate", -1) >= 0 }
                        .setOnMenuItemClickListener { setPlayerSim(p, -1); true }
            }
            menu.add("🃏 Scheda giocatore").setOnMenuItemClickListener {
                CardDialog.show(this@MainActivity, id, p.optString("name")); true
            }
            menu.add("📊 Valutazioni").setOnMenuItemClickListener {
                showPlayerValuations(id, p.optString("name"), p.opt("rating")); true
            }
            menu.add("🗑️ Rimuovi dalla watchlist").setOnMenuItemClickListener { confirmRemove(listOf(id)); true }
        }.show()
    }

    private fun buildProposals(root: LinearLayout) {
        pendingBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        section(root, "In attesa di approvazione").addView(pendingBox)
        // come la dashboard: anche le proposte chiuse, con esito e motivo (es. carta non trovata)
        closedBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        section(root, "Ultime proposte").addView(closedBox)
    }

    /** Ricerca divisa in tre sotto-schede: 0 = Cerca occasioni (Futbin), 1 = Ricerca manuale, 2 = Ciclo settimanale. */
    private fun buildDeals(page: LinearLayout) {
        val subs = List(3) { LinearLayout(this).apply { orientation = LinearLayout.VERTICAL } }
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundResource(R.drawable.bg_subtabbar)
        }
        val subBtns = listOf("💎 OCCASIONI", "🔎 MANUALE", "📅 CICLO").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 14f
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
        buildDealCycle(subs[2])
        showDealSub(getPreferences(MODE_PRIVATE).getInt("deal_sub", 0).coerceIn(0, subs.size - 1))
    }

    private fun showDealSub(i: Int) {
        if (i == 2) loadCycle(false)  // il ciclo non viaggia nel poll: si chiede al server quando si apre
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
        // a fine ricerca le carte nei parametri della short list entrano da sole in watchlist (come Segui)
        scanAutoFollowSwitch = Switch(this).apply {
            text = "Inserimento automatico in watchlist"
            setOnCheckedChangeListener { _, on ->
                if (!updatingSwitch) background { Api.setSetting(this@MainActivity, "scan_auto_follow", on) }
            }
        }
        card.addView(scanAutoFollowSwitch)
        scanText = TextView(this).apply { alpha = .8f; setPadding(0, px(6), 0, 0) }
        scanInfoButton = infoButton("Dettagli ricerca") { scanSummary }
        card.addView(textWithInfo(scanText, scanInfoButton))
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
        searchesAllButton = addListButton() {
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

    /** Ciclo settimanale (come la dashboard): fase, validazione dallo storico, carte da seguire, registro occasioni. */
    private fun buildDealCycle(root: LinearLayout) {
        var card = section(root, "Ciclo settimanale")
        cycleInfoText = TextView(this).apply { text = "Caricamento…"; setLineSpacing(0f, 1.15f) }
        card.addView(cycleInfoText)
        card.addView(row(button("Ricalcola") { loadCycle(true) }))
        card.addView(TextView(this).apply {
            text = "Le carte Heroes e TOTW sul mercato da almeno una settimana toccano il minimo tra mercoledì notte " +
                "e giovedì mattina e risalgono verso la Weekend League (massimo il sabato a metà giornata). Le promo " +
                "appena uscite invece scendono e basta. Misurato su una sola settimana (ottobre 2026): lo storico qui " +
                "sotto serve a confermarlo prima di puntarci molto. Le regole col ciclo comprano solo nella finestra " +
                "di acquisto e vendono in quella di vendita; stop loss e limiti di spesa valgono sempre."
            textSize = 12f; alpha = .65f; setPadding(0, px(6), 0, 0)
        })

        card = section(root, "Validazione per gruppo")
        cycleGroupsText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.2f) }
        card.addView(cycleGroupsText)
        card.addView(TextView(this).apply {
            text = "Resa netta = vendita (sab) × 0,95 ÷ acquisto (mer–gio) − 1, per carta e settimana. " +
                "Rialzo lordo = prima della tassa, usato per il prezzo di vendita."
            textSize = 11f; alpha = .6f; setPadding(0, px(6), 0, 0)
        })

        card = section(root, "Carte nello storico")
        cycleOnlySwitch = Switch(this).apply {
            text = "Solo Heroes/TOTW stabili"
            isChecked = getPreferences(MODE_PRIVATE).getBoolean("cycle_only", true)
            setOnCheckedChangeListener { _, on ->
                getPreferences(MODE_PRIVATE).edit().putBoolean("cycle_only", on).apply()
                renderCycle()
            }
        }
        card.addView(cycleOnlySwitch)
        cycleCardsBox = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        card.addView(cycleCardsBox)

        card = section(root, "Registro occasioni")
        cycleOppText = TextView(this).apply { textSize = 13f; alpha = .85f }
        card.addView(cycleOppText)
    }

    private fun loadCycle(refresh: Boolean) {
        if (Api.server(this).isEmpty()) return
        if (refresh || lastCycle == null) cycleInfoText.text = "Calcolo dallo storico…"
        Thread {
            val res = try { Api.cycle(this, refresh) } catch (e: Exception) {
                JSONObject().put("error", e.message ?: e.javaClass.simpleName)
            }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (res.has("phase")) { lastCycle = res; renderCycle() }
                else cycleInfoText.text = "❌ Ciclo non disponibile: " +
                    res.optString("error").ifEmpty { "aggiorna il server" }
            }
        }.start()
    }

    private fun cyclePct(v: Any?): String = if (v !is Number) "–" else
        (if (v.toDouble() > 0) "+" else "") + "%.1f%%".format(java.util.Locale.ITALY, v.toDouble())

    private fun renderCycle() {
        val c = lastCycle ?: return
        val loc = java.util.Locale.ITALY
        val whenFmt = java.text.SimpleDateFormat("EEE dd HH:mm", loc)
        fun at(key: String) = whenFmt.format(java.util.Date((c.optDouble(key) * 1000).toLong()))
        val phase = when (c.optString("phase")) {
            "buy" -> "🟢 Finestra di acquisto, ancora %.1f h".format(loc, c.optDouble("buy_left_h"))
            "sell" -> "🟠 Finestra di vendita, ancora %.1f h".format(loc, c.optDouble("sell_left_h"))
            else -> "⏸ Fuori finestra"
        }
        val computed = c.optDouble("computed")
        val ago = if (computed > 0) ((System.currentTimeMillis() / 1000.0 - computed) / 60).toInt() else -1
        cycleInfoText.text = SpannableString("$phase\nAcquisto ${c.optString("buy_label")} (prossima ${at("next_buy")})\n" +
            "Vendita ${c.optString("sell_label")} (prossima ${at("next_sell")})\n" +
            "Storico: ${Api.coins(c.opt("tracked"))} carte, ${Api.coins(c.opt("points"))} prezzi orari" +
            (if (ago >= 0) " · ricalcolato ${if (ago < 1) "ora" else "$ago min fa"}" else "")).apply {
            setSpan(StyleSpan(Typeface.BOLD), 0, phase.length, 0)
        }

        val groups = c.optJSONObject("groups") ?: JSONObject()
        val order = listOf("Heroes", "TOTW", "Promo", "Base")
        val names = groups.keys().asSequence().sortedBy { order.indexOf(it).let { i -> if (i < 0) 99 else i } }.toList()
        cycleGroupsText.text = if (names.isEmpty())
            "Ancora nessuna settimana completa nello storico: serve almeno un mercoledì–sabato di prezzi orari."
        else names.joinToString("\n") { g ->
            val v = groups.optJSONObject(g) ?: JSONObject()
            val n = v.optInt("n")
            "${if (v.optBoolean("cycle")) "📅 " else ""}$g: resa mediana ${cyclePct(v.opt("median"))} · media " +
                "${cyclePct(v.opt("mean"))} · in utile ${if (n > 0) "${v.optInt("wins")}/$n" else "–"} · " +
                "rialzo ${cyclePct(v.opt("rise_pct"))} · ${v.optInt("weeks")} sett."
        }

        cycleCardsBox.removeAllViews()
        val all = c.optJSONArray("cards") ?: JSONArray()
        val only = cycleOnlySwitch.isChecked
        var shown = 0
        for (i in 0 until all.length()) {
            val x = all.optJSONObject(i) ?: continue
            if (only && !x.optBoolean("eligible")) continue
            if (++shown > 60) break
            cycleCardsBox.addView(cycleCard(x))
        }
        if (shown == 0) cycleCardsBox.addView(TextView(this).apply {
            alpha = .7f
            text = if (c.optInt("tracked") > 0) "Nessuna carta Heroes/TOTW stabile nello storico: togli il filtro o lancia una ricerca occasioni."
            else "Storico vuoto: si riempie con le carte trovate dalle ricerche e quelle in watchlist."
        })

        val counts = HashMap<String, Int>()
        c.optJSONArray("opplog")?.let { a ->
            for (i in 0 until a.length()) a.optJSONObject(i)?.let { counts[it.optString("kind")] = it.optInt("n") }
        }
        val kinds = c.optJSONObject("kinds") ?: JSONObject()
        cycleOppText.text = kinds.keys().asSequence().joinToString("\n") { k ->
            "${kinds.optString(k)}: ${Api.coins(counts[k] ?: 0)}"
        }.ifEmpty { "—" }
    }

    private fun cycleCard(x: JSONObject): View {
        val fid = x.optLong("futbin_id")
        val sm = x.optJSONObject("summary") ?: JSONObject()
        val weeks = x.optJSONArray("weeks") ?: JSONArray()
        val wk = (0 until weeks.length()).joinToString(" ") { cyclePct(weeks.optJSONObject(it)?.opt("net_pct")) }
        val name = x.optString("name").ifEmpty { "#$fid" }
        val rating = if (x.isNull("rating")) "" else " ${x.optInt("rating")}"
        val head = "$name$rating ${x.optString("revision")}"
        val body = "\n${x.optString("group")}${if (x.optBoolean("stable")) "" else " · non stabile"} · " +
            "${Api.coins(x.opt("price"))} · 7g ${cyclePct(x.opt("change_7d"))} · storico ${x.optDouble("age_days")} g" +
            "\n${sm.optInt("n")} settimane · resa mediana ${cyclePct(sm.opt("median"))}" +
            (if (wk.isNotEmpty()) "\nUltime: $wk" else "") +
            (if (x.optString("error").isNotEmpty()) "\n⚠ ${x.optString("error")}" else "")
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(10), px(8), px(10), px(8))
            setBackgroundResource(R.drawable.bg_card_deal)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) }
        }
        box.addView(TextView(this).apply {
            text = SpannableString(head + body).apply { setSpan(StyleSpan(Typeface.BOLD), 0, head.length, 0) }
            textSize = 13f; setLineSpacing(0f, 1.1f)
        })
        when {
            x.optBoolean("cycle") -> box.addView(TextView(this).apply {
                text = "📅 nel ciclo"; setTextColor(getColor(R.color.accent_light)); setPadding(0, px(4), 0, 0)
            })
            x.optBoolean("followed") -> box.addView(TextView(this).apply {
                text = "in watchlist"; alpha = .7f; setPadding(0, px(4), 0, 0)
            })
            else -> box.addView(row(
                button("Segui col ciclo") { cycleFollow(fid, name, false) },
                button("🧪 Simula") { cycleFollow(fid, name, true) },
            ))
        }
        return box
    }

    private fun cycleFollow(fid: Long, name: String, simulate: Boolean) {
        val go = {
            background({ Api.cycleFollow(this, fid, simulate) }) { r ->
                if (r.optBoolean("ok")) { toast("$name: segue il ciclo" + if (simulate) " (simulazione)" else ""); loadCycle(true) }
                else toast("❌ " + r.optString("error").ifEmpty { "errore" })
            }
        }
        if (simulate) { go(); return }
        AlertDialog.Builder(this)
            .setTitle("Segui col ciclo settimanale")
            .setMessage("Seguire $name col ciclo settimanale? Con la regola attiva comprerà davvero nella finestra " +
                "di acquisto (auto o con proposta, come le altre regole).")
            .setPositiveButton("Segui") { _, _ -> go() }
            .setNegativeButton("Annulla", null)
            .show()
    }

    private fun buildHistory(root: LinearLayout) {
        val card = section(root, "Saldo vendite")
        pnlPeriod = getSharedPreferences("ui", MODE_PRIVATE).getString("pnl_period", "week") ?: "week"
        if (pnlPeriod == "month") pnlPeriod = "today"  // "Questo mese" sostituito da "Oggi"
        val periods = listOf("today" to "Oggi", "week" to "7 giorni", "d30" to "30 giorni", "all" to "Tutto")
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

        cardsText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f) }
        section(root, "Le mie carte").addView(cardsText)

        recentText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f) }
        section(root, "Ultime operazioni").addView(recentText)
        simText = TextView(this).apply { textSize = 14f; setLineSpacing(0f, 1.15f) }
        val sim = section(root, "🧪 Simulazione")
        sim.addView(simText)
        sim.addView(row(button("Azzera simulazione") {
            AlertDialog.Builder(this)
                .setTitle("Azzera simulazione")
                .setMessage("Cancellare tutte le operazioni simulate?")
                .setPositiveButton("Azzera") { _, _ -> background({ Api.clearSim(this) }) { toast("Simulazione azzerata") } }
                .setNegativeButton("Annulla", null)
                .show()
        }))
        buildLog(section(root, "Registro"))
    }

    // ---------------------------------------------------------------- registro (Storico)
    private fun buildLog(card: LinearLayout) {
        val prefs = getSharedPreferences("ui", MODE_PRIVATE)
        logRange = prefs.getString("log_range", "1") ?: "1"
        logKind = prefs.getString("log_kind", "") ?: ""
        logAlerts = prefs.getBoolean("log_alerts", false)
        logFrom = prefs.getLong("log_from", 0L); logTo = prefs.getLong("log_to", 0L)
        if (logRange == "custom" && (logFrom == 0L || logTo == 0L)) logRange = "1"
        val ranges = listOf("1" to "1 giorno", "3" to "3 giorni", "7" to "1 sett.", "custom" to "📅 Da–a")
        val btns = ranges.map { (key, label) ->
            button(label) {
                if (key == "custom") pickLogDates()
                else { logRange = key; saveLogView(); markLogRange(); loadLog(true) }
            }
        }
        logRangeButtons = ranges.map { it.first }.zip(btns)
        card.addView(row(*btns.toTypedArray()))
        logDatesText = TextView(this).apply {
            textSize = 13f; setTextColor(getColor(R.color.accent_light)); setPadding(0, px(8), 0, 0)
            setOnClickListener { pickLogDates() }
        }
        card.addView(logDatesText)
        logKindsBox = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        card.addView(android.widget.HorizontalScrollView(this).apply {
            isHorizontalScrollBarEnabled = false
            setPadding(0, px(10), 0, px(4))
            addView(logKindsBox)
        })
        logInfoText = TextView(this).apply { textSize = 12f; setTextColor(getColor(R.color.muted)); setPadding(0, px(4), 0, px(4)) }
        card.addView(logInfoText)
        logText = TextView(this).apply { textSize = 13f; setLineSpacing(0f, 1.15f); visibility = View.GONE }
        card.addView(logText)
        // altezza fissa: dentro la pagina che scorre, una lista alta quanto il contenuto
        // misurerebbe tutte le righe e, cambiando le date, bloccherebbe l'app
        logList = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@MainActivity)
            adapter = logAdapter
            isNestedScrollingEnabled = true
            setHasFixedSize(true)
            layoutParams = LinearLayout.LayoutParams(-1, px(520))
            // la pagina dello Storico è uno ScrollView: senza questo il dito scorre la pagina e non il registro
            setOnTouchListener { v, _ ->
                v.parent?.requestDisallowInterceptTouchEvent(true)
                false
            }
        }
        card.addView(logList)
        markLogRange()
    }

    private fun saveLogView() {
        getSharedPreferences("ui", MODE_PRIVATE).edit().putString("log_range", logRange).putString("log_kind", logKind)
            .putBoolean("log_alerts", logAlerts).putLong("log_from", logFrom).putLong("log_to", logTo).apply()
    }

    private fun markLogRange() {
        logRangeButtons.forEach { (k, b) -> markChoice(b, k == logRange) }
        val df = java.text.SimpleDateFormat("dd/MM/yyyy", java.util.Locale.ITALY)
        logDatesText.visibility = if (logRange == "custom") View.VISIBLE else View.GONE
        logDatesText.text = "📅 Dal ${df.format(java.util.Date(logFrom))} al ${df.format(java.util.Date(logTo))} · tocca per cambiare"
    }

    private fun dayStart(ms: Long): Long = java.util.Calendar.getInstance().apply {
        timeInMillis = ms
        set(java.util.Calendar.HOUR_OF_DAY, 0); set(java.util.Calendar.MINUTE, 0)
        set(java.util.Calendar.SECOND, 0); set(java.util.Calendar.MILLISECOND, 0)
    }.timeInMillis

    /** Periodo "da–a": due calendari, prima il giorno di inizio poi quello di fine (compreso). */
    private fun pickLogDates() {
        val now = System.currentTimeMillis()
        fun picker(title: String, initial: Long, min: Long?, done: (Long) -> Unit) {
            val cal = java.util.Calendar.getInstance().apply { timeInMillis = initial }
            android.app.DatePickerDialog(this, { _, y, m, d ->
                done(java.util.Calendar.getInstance().apply { clear(); set(y, m, d) }.timeInMillis)
            }, cal.get(java.util.Calendar.YEAR), cal.get(java.util.Calendar.MONTH), cal.get(java.util.Calendar.DAY_OF_MONTH)).apply {
                setTitle(title)
                datePicker.maxDate = now
                if (min != null) datePicker.minDate = min
            }.show()
        }
        val start = if (logFrom > 0) logFrom else dayStart(now - 7 * 86_400_000L)
        picker("Dal giorno", start, null) { from ->
            picker("Al giorno (compreso)", maxOf(from, if (logTo > 0) logTo else dayStart(now)), from) { to ->
                logFrom = from; logTo = to; logRange = "custom"
                saveLogView(); markLogRange(); loadLog(true)
            }
        }
    }

    /** Inizio e fine (secondi) del periodo scelto; live = arriva a oggi, quindi si aggiorna da solo. */
    private fun logPeriod(): Triple<Long, Long?, Boolean> {
        val now = System.currentTimeMillis()
        if (logRange != "custom") return Triple(now / 1000 - (logRange.toLongOrNull() ?: 1L) * 86_400L, null, true)
        val end = java.util.Calendar.getInstance().apply { timeInMillis = logTo; add(java.util.Calendar.DAY_OF_MONTH, 1) }.timeInMillis
        return Triple(logFrom / 1000, end / 1000, logTo >= dayStart(now))
    }

    /** Scarica il registro del periodo. Senza force: solo se il periodo arriva a oggi, al massimo ogni 5 s. */
    private fun loadLog(force: Boolean = false) {
        if (!::logText.isInitialized) return
        val (from, to, live) = logPeriod()
        val now = System.currentTimeMillis()
        if (!force) {
            if (!live && logLoadedAt > 0) return
            if (now - logLoadedAt < 5000) {
                if (!logRetry) { logRetry = true; logInfoText.postDelayed({ logRetry = false; loadLog() }, 5000) }
                return
            }
        }
        logLoadedAt = now
        logInfoText.text = "Carico il registro…"
        val seq = ++logSeq
        val path = "/api/log?limit=1500&from=$from" + (to?.let { "&to=$it" } ?: "") +
            (if (logKind.isNotEmpty()) "&kind=$logKind" else "") + (if (logAlerts) "&alerts=1" else "")
        Thread {
            val r = try { Api.request(this, "GET", path) } catch (e: Exception) { null }
            runOnUiThread { if (seq == logSeq && !isFinishing) renderLog(r) }
        }.start()
    }

    private fun logChip(label: String, n: Int, on: Boolean, warn: Boolean = false, onClick: () -> Unit) =
        TextView(this).apply {
            text = "$label  ${Api.coins(n)}"
            textSize = 13f
            val c = if (warn) WARN else getColor(R.color.accent_light)
            setTextColor(if (on) c else getColor(R.color.fg))
            typeface = if (on) Typeface.DEFAULT_BOLD else Typeface.DEFAULT
            background = GradientDrawable().apply {
                setColor(getColor(R.color.chip)); cornerRadius = px(99).toFloat()
                setStroke(px(1), if (on) c else Color.argb(0x29, 255, 255, 255))
            }
            setPadding(px(12), px(7), px(12), px(7))
            layoutParams = LinearLayout.LayoutParams(-2, -2).apply { marginEnd = px(6) }
            val usable = on || n > 0 || warn
            alpha = if (usable) 1f else .4f
            if (usable) setOnClickListener { onClick() }
        }

    private fun renderLog(r: JSONObject?) {
        val tf = java.text.SimpleDateFormat("HH:mm", java.util.Locale.ITALY)
        if (r == null || !r.has("rows")) {
            // server vecchio senza /api/log (o non raggiungibile): ultime righe del poll, senza filtri
            logKindsBox.removeAllViews()
            logList.visibility = View.GONE
            logText.visibility = View.VISIBLE
            val log = lastPollLog
            logInfoText.text = if (r == null) "Registro non raggiungibile: riprovo al prossimo aggiornamento."
                else "Aggiorna il server per filtrare il registro per periodo e categoria."
            if (log != null) logText.text = (0 until log.length()).joinToString("\n") {
                val l = log.optJSONObject(it) ?: JSONObject()
                "${tf.format(java.util.Date((l.optDouble("ts") * 1000).toLong()))}  ${l.optString("msg")}"
            }.ifEmpty { "—" }
            return
        }
        val counts = r.optJSONObject("counts") ?: JSONObject()
        logKindsBox.removeAllViews()
        logKindsBox.addView(logChip("Tutto", r.optInt("total"), logKind.isEmpty()) {
            logKind = ""; saveLogView(); loadLog(true)
        })
        LOG_KINDS.forEach { (k, ico, label) ->
            logKindsBox.addView(logChip("$ico $label", counts.optInt(k), logKind == k) {
                logKind = k; saveLogView(); loadLog(true)
            })
        }
        logKindsBox.addView(logChip("⚠️ Solo avvisi", r.optInt("alerts"), logAlerts, warn = true) {
            logAlerts = !logAlerts; saveLogView(); loadLog(true)
        })
        val rows = r.optJSONArray("rows") ?: JSONArray()
        val matched = r.optInt("matched"); val total = r.optInt("total")
        val df = java.text.SimpleDateFormat("dd/MM/yyyy", java.util.Locale.ITALY)
        val (from, to, _) = logPeriod()
        val last = minOf(if (to == null) Long.MAX_VALUE else to * 1000 - 1, System.currentTimeMillis())
        logInfoText.text = "${df.format(java.util.Date(from * 1000))} – ${df.format(java.util.Date(last))} · " +
            (if (matched == total) "${Api.coins(total)} righe" else "${Api.coins(matched)} di ${Api.coins(total)} righe") +
            (if (rows.length() < matched) " (le ultime ${Api.coins(rows.length())})" else "")
        val dayF = java.text.SimpleDateFormat("EEEE d MMMM", java.util.Locale.ITALY)
        val today = dayStart(System.currentTimeMillis())
        val yesterday = dayStart(today - 3_600_000L)
        val icons = LOG_KINDS.associate { it.first to it.second }
        // compravendite: un colore per giocatore, cosi' le righe dello stesso acquisto si riconoscono
        val playerColors = intArrayOf(0xFF4FC3F7.toInt(), 0xFFCE93D8.toInt(), 0xFF81C784.toInt(),
            0xFFF48FB1.toInt(), 0xFF80CBC4.toInt(), 0xFF9FA8DA.toInt())
        val pcol = HashMap<String, Int>()
        val lines = ArrayList<LogLine>(rows.length())
        var day = -1L
        for (i in 0 until rows.length()) {
            val l = rows.optJSONObject(i) ?: continue
            val ms = (l.optDouble("ts") * 1000).toLong()
            val d = dayStart(ms)
            val header = if (d != day) {
                day = d
                val name = when (d) { today -> "Oggi · "; yesterday -> "Ieri · "; else -> "" }
                (name + dayF.format(java.util.Date(ms))).uppercase(java.util.Locale.ITALY)
            } else null
            val alert = l.optString("level") in setOf("alert", "warn", "error")
            val player = l.optString("player").takeIf { it.isNotEmpty() && it != "null" }
            val pc = player?.let { pcol.getOrPut(it) { playerColors[pcol.size % playerColors.size] } } ?: 0
            lines.add(LogLine(header, tf.format(java.util.Date(ms)), icons[l.optString("kind")] ?: "⚙️",
                l.optString("msg"), alert, pc))
        }
        if (lines.isEmpty()) {
            logList.visibility = View.GONE
            logText.visibility = View.VISIBLE
            logText.text = "Nessuna riga in questo periodo" +
                (if (logKind.isNotEmpty() || logAlerts) " con questi filtri." else ".")
            return
        }
        logText.visibility = View.GONE
        logList.visibility = View.VISIBLE
        logAdapter.submit(lines)
        logList.scrollToPosition(0)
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

        // una scheda per gruppo (come i riquadri della dashboard); i campi senza gruppo vanno in "Altro"
        val byKey = TRADE_SETTINGS.associateBy { it.key }
        val grouped = TRADE_GROUPS.flatMap { it.second }.toSet()
        val groups = TRADE_GROUPS.map { (t, keys) -> t to keys.mapNotNull { byKey[it] } } +
            listOf("Altro" to TRADE_SETTINGS.filter { it.key !in grouped })
        val numbers = ArrayList<View>()
        for ((title, list) in groups) {
        if (list.isEmpty()) continue
        if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
        card = section(root, title)
        for (s in list) {
            if (s.isSwitch) {
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                val sw = Switch(this).apply { text = s.label; setPadding(0, px(8), 0, 0) }
                tradeFields[s.key] = s to sw
                card.addView(sw)
            } else if (s.choices != null) {
                val sp = Spinner(this).apply {
                    adapter = ArrayAdapter(this@MainActivity, android.R.layout.simple_spinner_dropdown_item, s.choices)
                }
                tradeFields[s.key] = s to sp
                numbers.add(labeled(s.label, sp))
                if (numbers.size == 2) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
            } else {
                val f = EditText(this).apply {
                    inputType = InputType.TYPE_CLASS_NUMBER or
                        (if (s.decimals) InputType.TYPE_NUMBER_FLAG_DECIMAL else 0)
                    // accetta sia il punto sia la virgola (alcune tastiere mandano solo la virgola)
                    if (s.decimals) keyListener = DigitsKeyListener.getInstance("0123456789.,")
                }
                tradeFields[s.key] = s to f
                numbers.add(labeled(s.label, f))
                if (numbers.size == 2) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
            }
            s.hint?.let { h ->
                if (numbers.isNotEmpty()) { card.addView(row(*numbers.toTypedArray())); numbers.clear() }
                card.addView(TextView(this).apply { text = h; alpha = .6f; textSize = 11f })
            }
            if (s.key == "scan_roi_band3_pct") {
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
        }
        if (numbers.isNotEmpty()) card.addView(row(*numbers.toTypedArray()))
        card = section(root, "Salva parametri di trading")
        card.addView(TextView(this).apply {
            alpha = .7f
            textSize = 12f
            text = "Gli stessi parametri della dashboard. Auto compra e auto vendi globali sono nella scheda " +
                "Stato. I campi che il server non conosce (versione vecchia) restano nascosti."
        })
        card.addView(row(
            button("Salva") { saveTradeSettings() },
            button("Configurazione automatica sicura") { confirmSafeSettings() },
        ))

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
            else if (v is Spinner) {
                val idx = if (s.choiceValues != null) {
                    s.choiceValues.indexOf(settings.optString(key)).coerceAtLeast(0)
                } else {
                    settings.optInt(key)
                }
                v.setSelection(idx.coerceIn(0, (v.count - 1).coerceAtLeast(0)))
            } else if (v is EditText) {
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
            if (v is Spinner) {
                val i = v.selectedItemPosition.coerceAtLeast(0)
                if (s.choiceValues != null && i < s.choiceValues.size) values.put(key, s.choiceValues[i])
                else values.put(key, i)
                continue
            }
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

    private fun confirmRestartWebApp() {
        AlertDialog.Builder(this)
            .setTitle("🔄 Riavvia Web App")
            .setMessage("La pagina della Web App si ricarica appena finisce il comando in corso, poi attende " +
                "che riparta e, se la sessione non è attiva, rifà il login automatico.")
            .setPositiveButton("Riavvia") { _, _ ->
                restartButton.isEnabled = false
                background({ Api.restartWebApp(this) }) { r ->
                    restartButton.isEnabled = true
                    toast(when {
                        !r.optBoolean("ok") -> r.optString("error").let {
                            if (it == "not found") "Server da aggiornare: riavvio non supportato" else "Riavvio non riuscito: $it"
                        }
                        r.optString("wait").isNotEmpty() -> "Riavvio chiesto: ${r.optString("wait")}"
                        else -> "Riavvio chiesto: la Web App si ricarica entro pochi secondi"
                    })
                }
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    private fun confirmSafeSettings() {
        AlertDialog.Builder(this)
            .setTitle("Configurazione automatica sicura")
            .setMessage("Ferma la compravendita reale, disattiva Auto compra/vendi, attiva le simulazioni, " +
                "gli orari consigliati e la manutenzione dello storico.\n\n" +
                "Le regole e i target delle singole carte non vengono modificati.")
            .setPositiveButton("Applica") { _, _ ->
                background({ Api.safeSettings(this) }) {
                    budgetFieldsFilled = false
                    toast("Configurazione sicura applicata")
                }
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    private fun fmtNum(d: Double) = if (d % 1.0 == 0.0) d.toLong().toString() else d.toString()

    // ---------------------------------------------------------------- dati
    /** Una risposta inattesa del server non deve chiudere l'app: si mostra l'errore nello stato. */
    private fun render() {
        if (isFinishing || isDestroyed) return
        // lettura del club in corso: il risultato arriva con un heartbeat dello script (il server cambia versione)
        if (currentTab == TAB_CLUB && club?.optBoolean("pending") == true) loadClub()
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
            if (script.has("restart_asked")) append("\n🔄 Riavvio della Web App in corso…")
            if (s.optJSONObject("settings")?.optBoolean("trading_enabled", true) == false)
                append("\n⏹ Compravendita fermata: niente acquisti né vendite, veri o simulati")
            // carte con l'acquisto sospeso finche' il prezzo non smette di calare (le vendite proseguono)
            val waiting = s.optJSONArray("players")?.let { pl ->
                (0 until pl.length()).mapNotNull { pl.optJSONObject(it) }.filter { buyPaused(it) }
                    .map { it.optString("name") }
            } ?: emptyList()
            if (waiting.isNotEmpty())
                append("\n⏸ Acquisto in pausa, in attesa di stabilità del mercato (${waiting.size}): " +
                    waiting.joinToString(", "))
        }
        updatingSwitch = true
        val settings = s.optJSONObject("settings")
        monitorSwitch.isChecked = settings?.optBoolean("monitor_enabled") == true
        tradingOn = settings?.optBoolean("trading_enabled", true) != false
        styleTradeButton()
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
        closedBox.removeAllViews()
        val nClosed = recent?.length() ?: 0
        if (nClosed == 0) closedBox.addView(TextView(this).apply { text = "Nessuna proposta chiusa."; alpha = .7f })
        for (i in 0 until nClosed) recent?.optJSONObject(i)?.let { closedBox.addView(closedProposalCard(it)) }
        recentText.text = (0 until (recent?.length() ?: 0)).joinToString("\n") {
            val p = recent?.optJSONObject(it) ?: JSONObject()
            val st = p.optString("status")
            if (p.optString("kind") == "sell" && st == "done") {
                // eseguita = messa in vendita; venduta solo quando la vendita e' conclusa davvero
                val stop = if (p.optInt("stop_loss") == 1) " (stop loss)" else ""
                "${Api.describe(p).first} → " + if (!p.isNull("sold_price"))
                    "💰 venduta a ${Api.coins(p.opt("sold_price"))}$stop"
                else "🏷️ messa in vendita$stop, non ancora venduta"
            } else
            "${Api.describe(p).first} → ${STATUS_IT[st] ?: st}" +
                (p.optString("message").takeIf { m -> m.isNotEmpty() && m != "null" }?.let { m -> " ($m)" } ?: "")
        }.ifEmpty { "—" }

        lastPnl = s.optJSONObject("pnl")
        renderPnl()

        // registro del server: per periodo e categoria da /api/log (il poll ne porta solo le ultime righe)
        lastPollLog = s.optJSONArray("log")
        loadLog()

        val sim = s.optJSONObject("sim")
        simText.text = if (sim == null) "—" else {
            val m = sim.optJSONObject("summary") ?: JSONObject()
            val trades = sim.optJSONArray("trades") ?: JSONArray()
            val head = if (m.optInt("n") == 0) "Nessuna operazione simulata: seleziona giocatori in Watchlist e attiva la simulazione."
            else "${m.optInt("n")} acquisti simulati · ${m.optInt("sold")} vendute (netto ${Api.coins(m.opt("profit"))}) · " +
                "${m.optInt("open")} in vendita"
            val sb = android.text.SpannableStringBuilder(head)
            for (i in 0 until trades.length()) {
                val t = trades.optJSONObject(i) ?: continue
                sb.append("\n${t.optString("name")}: comprato ${Api.coins(t.opt("buy_price"))} → ")
                val sold = t.optString("status") == "sold"
                if (sold) sb.append("venduto ${Api.coins(t.opt("sell_price"))}, profitto ${Api.coins(t.opt("profit"))}")
                else sb.append("in vendita a ${Api.coins(t.opt("sell_price"))}")
                appendTradeTimes(sb, t.optDouble("buy_ts", 0.0), if (sold) t.optDouble("sold_ts", 0.0) else 0.0)
            }
            sb
        }
    }

    private fun tradeWhen(ts: Double): String =
        if (ts <= 0) "" else tradeWhenFmt.format(java.util.Date((ts * 1000).toLong()))

    /** Seconda riga, in grigio: data e ora di acquisto e, se la carta è venduta, di vendita. */
    private fun appendTradeTimes(sb: android.text.SpannableStringBuilder, buyTs: Double, soldTs: Double) {
        val buy = tradeWhen(buyTs)
        val sold = tradeWhen(soldTs)
        if (buy.isEmpty() && sold.isEmpty()) return
        val start = sb.length
        sb.append("\n")
        sb.append(listOfNotNull(
            buy.takeIf { it.isNotEmpty() }?.let { "acquisto $it" },
            sold.takeIf { it.isNotEmpty() }?.let { "vendita $it" },
        ).joinToString(" · "))
        sb.setSpan(ForegroundColorSpan(getColor(R.color.muted)), start, sb.length, 0)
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
        val open = pnl.optJSONObject("open")
        val openLine = if (open == null || open.optInt("n") == 0) "" else
            "\nAncora aperte ${open.optInt("n")} carte (pagate ${Api.coins(open.optLong("cost"))})" +
                (if (open.optInt("listed_n") > 0) " · profitto atteso ${signed(open.optLong("expected_profit"))} " +
                    "se si vendono al prezzo messo" else "")
        pnlText.text = SpannableString(head + body + openLine).apply {
            setSpan(StyleSpan(Typeface.BOLD), 0, head.length, 0)
            setSpan(ForegroundColorSpan(if (profit < 0) Color.rgb(0xE5, 0x48, 0x4D) else Color.rgb(0x30, 0xA4, 0x6C)),
                0, head.length, 0)
        }
        renderCards(pnl.optJSONArray("cards"))
    }

    private fun signed(v: Long) = (if (v > 0) "+" else "") + Api.coins(v)

    /** Watchlist: carte di questo giocatore comprate da qui e non ancora vendute (resta in lista per venderle). */
    private fun myCardsLine(p: JSONObject): String {
        val cards = p.optJSONArray("my_cards") ?: return ""
        return (0 until cards.length()).joinToString("") {
            val c = cards.optJSONObject(it) ?: JSONObject()
            // prezzo del momento e profitto netto (tassa EA) se venduta ora
            val now = if (c.isNull("profit_now")) "" else
                "\n💹 Ora ${Api.coins(c.optLong("market"))} → ${signed(c.optLong("profit_now"))} " +
                    "(${"%+.1f".format(java.util.Locale.ITALY, c.optDouble("profit_now_pct"))}%) se vendi ora"
            "\n" + (if (c.optString("status") == "listed")
                "🏷️ In vendita a ${Api.coins(c.optLong("sell_price"))}${expiresText(c)}\n" +
                    "Comprata ${Api.coins(c.optLong("buy_price"))} · profitto stimato ${signed(c.optLong("profit"))}"
            else "📦 Tua: comprata ${Api.coins(c.optLong("buy_price"))}, nel club da mettere in vendita") + now
        }
    }

    /** " · scade tra 42 min" dall'inserzione letta nella lista trasferimenti (vuoto se non nota). */
    private fun expiresText(c: JSONObject): String {
        if (c.isNull("expires")) return ""
        val left = (c.optDouble("expires") - System.currentTimeMillis() / 1000.0).toLong()
        return when {
            left <= 0 -> " · in scadenza"
            left < 3600 -> " · scade tra ${maxOf(1, left / 60)} min"
            else -> " · scade tra ${left / 3600} h ${left % 3600 / 60} min"
        }
    }

    /** Prima carta di questo giocatore in vendita (null se nessuna). */
    private fun listedCard(p: JSONObject): JSONObject? {
        val cards = p.optJSONArray("my_cards") ?: return null
        return (0 until cards.length()).mapNotNull { cards.optJSONObject(it) }.firstOrNull { it.optString("status") == "listed" }
    }

    /** Una riga per carta comprata da qui: stato e profitto (realizzato se venduta, atteso se in vendita). */
    private fun renderCards(cards: JSONArray?) {
        if (cards == null) { cardsText.text = "Aggiorna il server per vedere le carte."; return }
        if (cards.length() == 0) { cardsText.text = "Nessuna carta comprata finora."; return }
        val sb = android.text.SpannableStringBuilder()
        for (i in 0 until cards.length()) {
            val c = cards.optJSONObject(i) ?: continue
            if (i > 0) sb.append("\n")
            val rating = c.optInt("rating").takeIf { it > 0 }?.let { " $it" } ?: ""
            sb.append("${c.optString("name")}$rating: comprata ${Api.coins(c.optLong("buy_price"))} → ")
            val status = c.optString("status")
            sb.append(when (status) {
                "sold" -> "✅ venduta ${Api.coins(c.optLong("sell_price"))}, profitto "
                "listed" -> "🏷️ in vendita ${Api.coins(c.optLong("sell_price"))}, profitto atteso "
                else -> "📦 nel club, non ancora in vendita"
            })
            if (status == "sold" || status == "listed") {
                val p = c.optLong("profit")
                val start = sb.length
                sb.append(signed(p))
                sb.setSpan(StyleSpan(Typeface.BOLD), start, sb.length, 0)
                sb.setSpan(ForegroundColorSpan(if (p < 0) Color.rgb(0xE5, 0x48, 0x4D) else Color.rgb(0x30, 0xA4, 0x6C)),
                    start, sb.length, 0)
            }
            appendTradeTimes(sb, c.optDouble("buy_ts", 0.0), if (status == "sold") c.optDouble("sold_ts", 0.0) else 0.0)
        }
        cardsText.text = sb
    }

    /** Acquisto sospeso finche' il prezzo non smette di calare (server: classic_plan_ready); le vendite proseguono. */
    private fun buyPaused(p: JSONObject) = p.optJSONObject("rule")?.optInt("enabled") == 1 &&
        p.optJSONObject("targets")?.optString("status") == "waiting_market"

    private fun renderPlayers(s: JSONObject) {
        val all = s.optJSONArray("players") ?: JSONArray()
        val st = s.optJSONObject("settings")
        val slPct = if (st?.optBoolean("stop_loss_enabled", true) == true) st.optDouble("stop_loss_pct", 0.0) else 0.0
        val key = all.toString() + slPct + wlBlocked + wlSimFilter
        if (key == playersShown) return  // non ricreare la lista a ogni aggiornamento se non cambia
        playersShown = key
        // solo la sotto-scheda visibile (Attiva o Bloccata): selezione e "Seleziona tutti" valgono su questa
        val allList = (0 until all.length()).mapNotNull { all.optJSONObject(it) }
        val nBlocked = allList.count { isBlocked(it) }
        wlSubButtons.getOrNull(0)?.text = "✅ ATTIVA (${allList.size - nBlocked})"
        wlSubButtons.getOrNull(1)?.text = "⛔ BLOCCATA ($nBlocked)"
        val active = allList.filter { !isBlocked(it) }
        val nSim = active.count { simOn(it) }
        listOf("Tutte (${active.size})", "🧪 Simulazioni ($nSim)", "💰 Reali (${active.size - nSim})")
            .forEachIndexed { k, t -> wlSimButtons.getOrNull(k)?.text = t }
        // le carte con l'acquisto in pausa vanno in fondo, salvo quelle con carte nostre da vendere
        val players = JSONArray(allList.filter { isBlocked(it) == wlBlocked && simFilterOk(it) }
            .sortedBy { if (buyPaused(it) && it.optJSONObject("exec")?.optBoolean("mine") != true) 1 else 0 })
        lastPlayers = players
        val ids = (0 until players.length()).mapNotNull { players.optJSONObject(it)?.optLong("id") }.toSet()
        selectedIds.retainAll(ids)  // giocatori rimossi dalla watchlist o nell'altra sotto-scheda
        playersBox.removeAllViews()
        if (players.length() == 0) {
            playersBox.addView(TextView(this).apply {
                text = if (all.length() == 0) "Nessun giocatore: aggiungili con \"Segui\" nella scheda Ricerca."
                    else if (wlBlocked) "Nessun giocatore bloccato."
                    else if (wlSimFilter != 0 && active.isNotEmpty())
                        "Nessuna carta " + (if (wlSimFilter == 1) "in simulazione" else "reale") + " tra le attive."
                    else "Nessun giocatore attivo: sono tutti in Bloccata."
                alpha = .7f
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
            val sim = simOn(p) && (r?.optInt("enabled") == 1 || p.optInt("sim_open") > 0)
            // profitto al prezzo massimo, tassa EA 5% inclusa (come net_after_tax del server)
            val maxBuy = r?.optLong("max_buy") ?: 0L
            val sell = p.optLong("target_sell")
            val profitText = if (maxBuy > 0 && sell > 0) "Profitto ${Api.coins(sell * 95 / 100 - maxBuy)}" else ""
            // perdita se scatta lo stop loss: rivenduta a -slPct dal prezzo max, tassa EA 5% inclusa
            val stopText = if (maxBuy > 0 && slPct > 0) {
                val loss = Math.floor(maxBuy * (1 - slPct / 100) * 0.95).toLong() - maxBuy
                "Stop ${Api.coins(loss)}"
            } else ""
            // stesse righe, nello stesso ordine, per ogni carta (classica o ciclo, vera o simulata):
            // profitto · stop · compra/vendi · auto · stato · nota · mercato (la modalita' e' sotto la carta)
            val targets = p.optJSONObject("targets")
            val cycleOn = auto?.optBoolean("cycle") == true || targets?.optBoolean("cycle") == true ||
                (auto?.has("cycle") != true && r?.optInt("cycle") == 1)  // server senza ciclo globale
            val ownCycle = r?.optInt("cycle", -1)?.let { it >= 0 } == true
            val ownSim = r?.optInt("simulate", -1)?.let { it >= 0 } == true
            val enabled = r?.optInt("enabled") == 1
            val keep = r?.optInt("keep") == 1  // solo acquisto: carta da tenere, niente vendita
            val sellOnly = r?.optInt("sell_only") == 1  // solo vendita: carta della rosa, niente acquisto
            // modalita' e reale/simulazione stanno nella colonna della carta, sotto la variazione 24h
            val buyNow = keep && r?.optInt("buy_now") == 1  // acquista ora: niente attesa del ribasso
            val modeTitle = if (buyNow) "⚡ Acquista ora" else if (keep) "🛒 Solo acquisto"
                else if (sellOnly) "💸 Solo vendita" + (if (cycleOn) "\n📅 ciclo" else "")
                else (if (cycleOn) "📅 Ciclo settimanale" else "🎯 Classico") + (if (ownCycle) " ✎" else "")
            val simTitle = (if (sim) "🧪 Simulazione" else "💰 Reale") + (if (ownSim) " ✎" else "") +
                (if (p.optInt("sim_open") > 0) "\n${p.optInt("sim_open")} in vendita" else "") +
                (if (!enabled) "\n⏹ regola off" else "")
            fun coinsOrDash(v: Long) = if (v > 0) Api.coins(v) else "–"
            val profitShown = profitText.ifEmpty { "Profitto –" }
            val stopShown = if (slPct > 0) stopText.ifEmpty { "Stop –" } else ""
            // buy/sell brevi e con spazi non separabili: se non entra va a capo solo dopo il "·"
            val ruleLine = if (r == null) "" else if (buyNow) "\ncompra ≤ ${coinsOrDash(maxBuy)} subito"
                else if (keep) "\ncompra ≤ ${coinsOrDash(maxBuy)} al termine del ribasso"
                else if (sellOnly) "\nvendi da ${coinsOrDash(sell)} al termine del rialzo"
                else "\n$profitShown" + (if (stopShown.isEmpty()) "" else "\n$stopShown") +
                "\nbuy ≤ ${coinsOrDash(maxBuy)} · sell ${coinsOrDash(sell)}"
            // stato dei target monitorati dal server; col ciclo anche fase della settimana e rialzo atteso
            val t = targets
            val statusLabel = when (t?.optString("status")) {
                "stale" -> "⚠️ target da rivedere"
                "waiting_market" -> "⏸ acquisto in pausa: in attesa di stabilità del mercato"
                "unprofitable" -> "⛔ non conveniente"
                "over_budget" -> "💰 oltre il budget: crediti insufficienti"
                "rising" -> "📈 prezzo salito: valuta i target"
                "stopped" -> if (sellOnly) "⛔ solo vendita fermata" else "⛔ acquisto fermato: prezzo salito, riattiva a mano"
                "no_price" -> "⏳ in attesa del prezzo"
                "ok", "wait" -> "✅ target ok"
                else -> if (enabled) "⏳ in attesa del controllo" else "—"
            }
            val phase = if (!cycleOn || t == null || !t.optBoolean("cycle")) "" else when (t.optString("cycle_phase")) {
                "buy" -> "🟢 finestra di acquisto · "
                "sell" -> "🟠 finestra di vendita · "
                else -> "⏸ fuori finestra · "
            }
            val rise = if (phase.isEmpty() || t!!.isNull("rise_pct")) "" else " · rialzo atteso ${t.optDouble("rise_pct")}%"
            val statusLine = if (r == null) "" else "\nStato: $phase$statusLabel$rise"
            val noteLine = t?.optString("note")?.takeIf { it.isNotEmpty() && it != "null" }?.let { "\n$it" } ?: ""
            // mercato rispetto al prezzo che fa comprare o vendere: + sopra (blu), − sotto (viola)
            var gapValue = ""
            var gapPositive = true
            val execLine = p.optJSONObject("exec")?.let { x ->
                val gap = x.optDouble("gap_pct", 999.0)
                if (x.optInt("group", 3) > 1 || gap >= 999) return@let ""
                val sell = x.optString("phase") == "sell"
                val d = if (sell) -gap else gap  // il server misura la vendita al contrario
                gapPositive = d >= 0
                gapValue = (if (d > 0) "+" else if (d < 0) "−" else "") + "%.1f%%".format(java.util.Locale.ITALY, Math.abs(d))
                val icon = when {
                    x.optBoolean("cycle_wait") -> "⏸ "
                    gap <= 0 -> "🎯 "
                    else -> ""
                }
                // distanza dal prezzo di buy/sell della regola, non la variazione 24h sotto la carta; una riga sola
                // (fuori finestra del ciclo lo dicono gia' l'icona ⏸ e la riga Stato)
                "\n${icon}Mercato $gapValue vs ${if (sell) "sell" else "buy"}"
            } ?: ""
            val addedLine = if (p.optDouble("added_at", 0.0) > 0)
                "\naggiunto " + java.text.SimpleDateFormat("dd/MM/yy HH:mm", java.util.Locale.ITALY)
                    .format(java.util.Date((p.optDouble("added_at") * 1000).toLong())) else ""
            val ab = auto?.optBoolean("buy") == true
            val asl = auto?.optBoolean("sell") == true
            // spazi non separabili: "⚡ auto compra+vendi" resta tutto sulla stessa riga
            val autoLine = if (r == null) "" else "\n" + (if (ab || asl) "⚡ auto " + listOfNotNull(
                "compra".takeIf { ab }, "vendi".takeIf { asl }).joinToString("+") else "✋ con conferma") +
                timingWindows(p).let { if (it.isEmpty() || !(ab || asl)) "" else "\n🕒 $it" }
            // pressione lunga: seleziona o deseleziona il giocatore (si evidenzia tutto il riquadro);
            // con qualcosa gia' selezionato basta un tocco, altrimenti il tocco apre la scheda
            var toggleSel: () -> Unit = {}
            val tap = View.OnClickListener {
                if (selectedIds.isNotEmpty()) toggleSel() else CardDialog.show(this@MainActivity, id, p.optString("name"))
            }
            val hold = View.OnLongClickListener { toggleSel(); true }
            val thumb = ImageView(this).apply {
                setImageResource(R.drawable.logo)  // finché la carta non è scaricata
                scaleType = ImageView.ScaleType.FIT_CENTER
                setOnClickListener(tap)
                setOnLongClickListener(hold)
            }
            loadThumb(id, thumb)
            // prezzo corrente sotto la carta, con la moneta dei crediti; variazione 24h sotto
            val priceView = TextView(this).apply {
                text = Api.coins(p.opt("last_price"))
                typeface = Typeface.DEFAULT_BOLD
                gravity = Gravity.CENTER
                setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.ic_coin, 0, 0, 0)
                compoundDrawablePadding = px(3)
                setOnClickListener(tap)
                setOnLongClickListener(hold)
            }
            val changeView = if (ch.isEmpty()) null else TextView(this).apply {
                val d = p.optDouble("change_24h")
                // "24h": variazione del prezzo nel giorno, diversa dal "Mercato ±%" (distanza dal prezzo della regola)
                text = "24h " + ch.trim().removeSurrounding("(", ")")
                textSize = 12f
                gravity = Gravity.CENTER
                setTextColor(getColor(if (d > 0) R.color.ok else if (d < 0) R.color.bad else R.color.muted))
            }
            val label = TextView(this).apply {
                // ogni riga inizia con "\n" (cosi' le evidenziazioni le trovano tutte): il primo a capo si toglie alla fine
                val full = (if (p.optInt("holdings") > 0) "\npossedute ${p.optInt("holdings")}" else "") +
                    myCardsLine(p) + addedLine + ruleLine + autoLine + statusLine + noteLine + execLine
                // profitto in verde grassetto, sopra i prezzi di acquisto e vendita
                text = SpannableString(full).apply {
                    val at = if (profitText.isEmpty()) -1 else full.indexOf("\n$profitText") + 1
                    if (at > 0) {
                        setSpan(StyleSpan(Typeface.BOLD), at, at + profitText.length, 0)
                        setSpan(ForegroundColorSpan(getColor(R.color.ok)), at, at + profitText.length, 0)
                    }
                    // profitto se vendi ora: grassetto, verde in utile, rosso in perdita
                    var nowAt = full.indexOf("\n💹 ")
                    while (nowAt >= 0) {
                        val end = full.indexOf('\n', nowAt + 1).let { if (it < 0) full.length else it }
                        val neg = full.substring(nowAt, end).contains("→ -")
                        setSpan(StyleSpan(Typeface.BOLD), nowAt + 1, end, 0)
                        setSpan(ForegroundColorSpan(getColor(if (neg) R.color.bad else R.color.ok)), nowAt + 1, end, 0)
                        nowAt = full.indexOf("\n💹 ", end)
                    }
                    // data di inserimento in grigio, sotto nome e prezzo
                    val dAt = if (addedLine.isEmpty()) -1 else full.indexOf(addedLine) + 1
                    if (dAt > 0) setSpan(ForegroundColorSpan(getColor(R.color.muted)), dAt, dAt + addedLine.length - 1, 0)
                    // stop loss in rosso grassetto, sotto il profitto
                    val sAt = if (stopText.isEmpty() || stopShown.isEmpty()) -1 else full.indexOf("\n$stopText") + 1
                    if (sAt > 0) {
                        setSpan(StyleSpan(Typeface.BOLD), sAt, sAt + stopText.length, 0)
                        setSpan(ForegroundColorSpan(getColor(R.color.bad)), sAt, sAt + stopText.length, 0)
                    }
                    // nota del server in grigio
                    if (noteLine.isNotEmpty()) {
                        val nAt = full.lastIndexOf(noteLine) + 1
                        setSpan(ForegroundColorSpan(getColor(R.color.muted)), nAt, nAt + noteLine.length - 1, 0)
                    }
                    // distanza dal prezzo: positiva blu, negativa viola
                    if (gapValue.isNotEmpty()) {
                        val gAt = full.lastIndexOf(" $gapValue ") + 1
                        if (gAt > 0) {
                            setSpan(StyleSpan(Typeface.BOLD), gAt, gAt + gapValue.length, 0)
                            setSpan(ForegroundColorSpan(if (gapPositive) Color.rgb(0x4F, 0x9D, 0xFF) else Color.rgb(0xB5, 0x7B, 0xFF)),
                                gAt, gAt + gapValue.length, 0)
                        }
                    }
                }.let { if (full.startsWith("\n")) it.subSequence(1, it.length) else it }
                setPadding(px(4), px(2), 0, px(8))
                setOnClickListener(tap)
                setOnLongClickListener(hold)
            }
            val removeBtn = button("⋮") {}.apply {
                minWidth = px(44)
                textSize = 20f
                setOnClickListener { playerMenu(it, p) }
            }
            // carta e prezzo corrente in colonna, a sinistra del testo
            val cardCol = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER_HORIZONTAL
                addView(thumb, LinearLayout.LayoutParams(px(80), px(107)))
                addView(priceView, LinearLayout.LayoutParams(-2, -2).apply { topMargin = px(2) })
                changeView?.let { addView(it) }
                // modalita' in grassetto (azzurra col ciclo), subito sotto reale o simulazione
                if (r != null) {
                    addView(TextView(this@MainActivity).apply {
                        text = modeTitle
                        textSize = 11f
                        typeface = Typeface.DEFAULT_BOLD
                        gravity = Gravity.CENTER
                        if (cycleOn) setTextColor(getColor(R.color.accent_light))
                        setOnClickListener(tap)
                        setOnLongClickListener(hold)
                    }, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(2) })
                    addView(TextView(this@MainActivity).apply {
                        text = simTitle
                        textSize = 11f
                        gravity = Gravity.CENTER
                        setOnClickListener(tap)
                        setOnLongClickListener(hold)
                    }, LinearLayout.LayoutParams(-1, -2))
                }
            }
            // nome · valutazione · tipo di carta su una riga, stessa dimensione del testo,
            // centrata sulla colonna del testo (non sul riquadro); se non entra, il tipo va tutto
            // su una riga a parte invece di spezzarsi a meta'
            val cardType = p.optString("card_version").takeIf { it.isNotEmpty() && it != "null" }
            val nameRating = listOfNotNull(p.optString("name"), rating.trim().ifEmpty { null }).joinToString(" · ")
            fun headText(split: Boolean): CharSequence {
                val head = nameRating + (cardType?.let { if (split) "\n$it" else " · $it" } ?: "")
                return SpannableString(head).apply {
                    setSpan(StyleSpan(Typeface.BOLD), 0, p.optString("name").length, 0)
                    setSpan(ForegroundColorSpan(AppDialog.NAME_GOLD), 0, head.length, 0)
                }
            }
            val nameView = TextView(this).apply {
                var split = cardType != null && nameSplit[id] == true
                text = headText(split)
                gravity = Gravity.CENTER
                // padding uguale ai due lati: il centro cade proprio a meta' della colonna
                setPadding(px(4), px(8), px(4), 0)
                if (cardType != null) {
                    addOnLayoutChangeListener { v, l, _, r, _, _, _, _, _ ->
                        val avail = r - l - v.paddingLeft - v.paddingRight
                        val need = avail > 0 && paint.measureText(headText(false).toString()) > avail
                        if (need != split) {
                            split = need
                            nameSplit[id] = need
                            v.post { text = headText(need) }
                        }
                    }
                }
                setOnClickListener(tap)
                setOnLongClickListener(hold)
            }
            val textCol = LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                addView(nameView, LinearLayout.LayoutParams(-1, -2))
                addView(label, LinearLayout.LayoutParams(-1, -2))
            }
            val row = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(px(4), px(4), 0, px(4))
                setOnClickListener(tap)
                setOnLongClickListener(hold)
                addView(cardCol, LinearLayout.LayoutParams(px(90), -2).apply { marginEnd = px(6) })
                addView(textCol, LinearLayout.LayoutParams(0, -2, 1f))
                addView(removeBtn, LinearLayout.LayoutParams(px(48), -2))
            }
            // carte comprate da qui e non vendute: in cima (ordine del server) con bordo colorato,
            // arancio se ancora nel club (con "Vendi ora"), verde se gia' in vendita
            // linea divisoria tra un giocatore e l'altro
            if (i > 0) playersBox.addView(View(this).apply { setBackgroundColor(0x40DBE6F3) },
                LinearLayout.LayoutParams(-1, px(1)).apply { setMargins(px(4), px(6), px(4), px(6)) })
            val ex = p.optJSONObject("exec")
            val box = if (ex?.optBoolean("mine") == true) {
                val held = ex.optBoolean("held")
                // comprata con Solo acquisto / Acquista ora: resta qui (verde acqua) finche' non la togli tu
                val kept = ex.optBoolean("kept")
                val color = if (kept) Color.rgb(0x14, 0xB8, 0xA6)
                    else if (held) Color.rgb(0xF5, 0x9E, 0x0B) else Color.rgb(0x16, 0xA3, 0x4A)
                LinearLayout(this).apply {
                    orientation = LinearLayout.VERTICAL
                    background = GradientDrawable().apply {
                        setColor(Color.argb(0x1A, Color.red(color), Color.green(color), Color.blue(color)))
                        cornerRadius = px(10).toFloat()
                        setStroke(px(2), color)
                    }
                    setPadding(px(4), px(2), px(4), px(6))
                    addView(row)
                    p.optJSONObject("sell_at")?.let { sa ->
                        // vendita al valore in attesa: valore, mercato attuale e quanto manca
                        val target = sa.optLong("price")
                        val market = p.optJSONObject("site")?.optLong("price")?.takeIf { it > 0 } ?: p.optLong("last_price")
                        addView(TextView(this@MainActivity).apply {
                            text = when (sa.optString("mode")) {
                                "now" -> "⚡ Vendo al mercato appena lo script trova la carta nella rosa"
                                "hold" -> "⏸ Vendita annullata: alla scadenza la carta resta tua"
                                "list" -> "🔁 Alla scadenza la rimetto in vendita a ${Api.coins(target)}"
                                "trail" -> "🤖 Vendita automatica: minimo ${Api.coins(target)}, poi segue il rialzo" +
                                    (if (market > 0) "\nMercato ${Api.coins(market)}" else "")
                                else -> "🎯 In attesa: vendo a ${Api.coins(target)} " +
                                    "(${if (sa.optString("mode") == "auto") "automatico" else "manuale"})" +
                                    (if (market > 0) "\nMercato ${Api.coins(market)}, mancano " +
                                        "${"%+.1f".format(java.util.Locale.ITALY, (target - market) * 100.0 / market)}%" else "")
                            }
                            setTextColor(Color.WHITE)
                            typeface = Typeface.DEFAULT_BOLD
                            background = GradientDrawable().apply {
                                setColor(Color.rgb(0x16, 0xA3, 0x4A)); cornerRadius = px(8).toFloat()
                            }
                            setPadding(px(8), px(4), px(8), px(4))
                        }, LinearLayout.LayoutParams(-1, -2).apply { setMargins(px(6), px(2), px(6), px(4)) })
                    }
                    // nel club (anche da tenere): "Vendi"; gia' in vendita: solo "Modifica vendita"
                    // (valore o annullo alla scadenza)
                    val sellable = canSell(p)
                    val listedNow = !sellable && listedCard(p) != null
                    if (sellable || listedNow) addView(button(if (sellable) "💰 Vendi" else "✏️ Modifica vendita") {
                        if (sellable) chooseSell(p) else editListing(p)
                    }.apply {
                        background = GradientDrawable().apply {
                            setColor(if (sellable) Color.rgb(0xEF, 0x44, 0x44) else Color.rgb(0x16, 0xA3, 0x4A))
                            cornerRadius = px(10).toFloat()
                        }
                        setTextColor(Color.WHITE)
                        typeface = Typeface.DEFAULT_BOLD
                    }, LinearLayout.LayoutParams(-1, -2).apply { setMargins(px(6), 0, px(6), 0) })
                    // fascia obliqua "COMPRATO" in alto a destra, del colore dello stato
                    if (kept) addView(TextView(this@MainActivity).apply {
                        text = "🏠 Da tenere: comprata ${Api.coins(ex.optLong("kept_price"))}" +
                            (if (ex.optBoolean("kept_sim")) " (simulata)" else "") + ". Resta qui finché non la togli"
                        setTextColor(Color.WHITE)
                        setPadding(px(8), px(2), px(8), px(4))
                    })
                    val sash = SashDrawable("COMPRATO", if (kept) "da tenere" else if (held) "nel club" else "in vendita",
                        color, if (held) Color.rgb(0x11, 0x11, 0x11) else Color.WHITE, dp, px(10).toFloat())
                    overlay.add(sash)
                    addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ -> sash.setBounds(0, 0, v.width, v.height) }
                }.also { playersBox.addView(it, LinearLayout.LayoutParams(-1, -2).apply { setMargins(0, px(4), 0, px(6)) }) }
            } else row.also {
                // trigger d'acquisto scattato (mercato gia' al max acquisto, nella finestra del ciclo): fondo oro opaco
                // acquisto in pausa (in attesa di stabilita'): bordo e fondo blu ghiaccio, come le carte in vendita
                if (buyPaused(p)) it.background = GradientDrawable().apply {
                    setColor(Color.argb(0x29, 0x7D, 0xD3, 0xFC))
                    cornerRadius = px(10).toFloat()
                    setStroke(px(2), Color.rgb(0x7D, 0xD3, 0xFC))
                }
                else if (ex != null && ex.optInt("group", 3) == 0 && ex.optString("phase") == "buy" &&
                    ex.optDouble("gap_pct", 999.0) <= 0) it.background = GradientDrawable().apply {
                    setColor(Color.argb(0x5C, 0xB8, 0x96, 0x3E))
                    cornerRadius = px(10).toFloat()
                }
                playersBox.addView(it)
            }
            // selezionato: tutto il riquadro in viola (al posto del bordo delle carte comprate da qui);
            // non azzurro, che e' il colore dell'acquisto in pausa
            val baseBg = box.background
            val accent = Color.rgb(0xC0, 0x84, 0xFC)
            fun paintSel() {
                box.background = if (id !in selectedIds) baseBg else GradientDrawable().apply {
                    setColor(Color.argb(0x33, Color.red(accent), Color.green(accent), Color.blue(accent)))
                    cornerRadius = px(10).toFloat()
                    setStroke(px(2), accent)
                }
            }
            toggleSel = {
                if (!selectedIds.remove(id)) selectedIds.add(id)
                paintSel()
                updateSelection()
            }
            paintSel()
        }
        updateSelection()
    }

    private fun styleTradeButton() {
        tradeButton.text = if (tradingOn) "⏹ Ferma compravendita" else "▶ Avvia compravendita"
        // attiva: blu come Rivalida (non verde: sembrerebbe "tutto ok"); ferma: ambra di attenzione
        val color = if (tradingOn) Color.rgb(0x0E, 0xA5, 0xE9) else Color.rgb(0xF5, 0x9E, 0x0B)
        tradeButton.background = GradientDrawable().apply { setColor(color); cornerRadius = px(10).toFloat() }
    }

    /** Stop generale: niente acquisti ne' vendite, veri o simulati; le proposte in attesa si annullano. */
    private fun toggleTrading() {
        val on = !tradingOn
        val go = {
            tradingOn = on
            styleTradeButton()
            background({ Api.setSetting(this, "trading_enabled", on) }) { r ->
                if (r.optJSONObject("settings")?.has("trading_enabled") == false)
                    toast("Server da aggiornare: lo stop generale non è supportato")
            }
        }
        if (on) { go(); return }
        AlertDialog.Builder(this)
            .setTitle("Ferma compravendita")
            .setMessage("Niente acquisti né vendite, veri o simulati. Le proposte in attesa vengono annullate; " +
                "prezzi e watchlist continuano ad aggiornarsi.")
            .setPositiveButton("Ferma") { _, _ -> go() }
            .setNegativeButton("Annulla", null)
            .show()
    }

    /** Rivalida i target classici (reali e simulati) e poi controlla le Bloccate. */
    private fun validateWatchlist() {
        if (validatingWatchlist) return
        validatingWatchlist = true
        validateButton.isEnabled = false
        validateButton.text = "↻ Rivalida…"
        background({ Api.validateWatchlist(this) }) { r ->
            validatingWatchlist = false
            validateButton.isEnabled = true
            validateButton.text = "↻ Rivalida watchlist"
            if (!r.optBoolean("ok", false)) {
                toast(r.optString("error").ifEmpty { "Server da aggiornare: rivalida non supportata" })
                return@background
            }
            showValidateResult(r)
        }
    }

    /** Popup con l'effetto della Rivalida carta per carta (server 1.9.47+ manda details):
     *  come nel sito, effetto con l'etichetta colorata e voci del dettaglio in grassetto. */
    private fun showValidateResult(r: JSONObject) {
        val details = r.optJSONArray("details")
        val removed = r.optJSONArray("removed")
        val label = mapOf("changed" to "Target cambiati", "same" to "Invariati", "waiting" to "In attesa stabilità", "blocked" to "In Bloccata",
            "failed" to "Fallita", "skipped" to "Saltata", "removed" to "Tolta",
            "unblocked" to "Tornata in Attiva", "still_blocked" to "Resta in Bloccata")
        // stessi colori delle etichette del sito (semitrasparenti: vanno su tema chiaro e scuro)
        val tagColor = mapOf("changed" to 0x2E0096FF, "same" to 0x2E808080, "waiting" to 0x33FABE28,
            "blocked" to 0x38E6503C, "removed" to 0x38E6503C, "failed" to 0x38E6AA28, "skipped" to 0x1F808080,
            "unblocked" to 0x3828BE6E, "still_blocked" to 0x1FE6503C)
        fun pair(a: Long, b: Long) = if (a == b) Api.coins(b) else "${Api.coins(a)} → ${Api.coins(b)}"
        val sb = android.text.SpannableStringBuilder()
        val same = StringBuilder()
        fun bold(text: String) {
            val start = sb.length
            sb.append(text)
            sb.setSpan(StyleSpan(android.graphics.Typeface.BOLD), start, sb.length, 0)
        }
        fun tag(outcome: String) {
            val start = sb.length
            sb.append(" ").append(label[outcome] ?: outcome).append(" ")
            sb.setSpan(android.text.style.BackgroundColorSpan(tagColor[outcome] ?: 0x2E808080), start, sb.length, 0)
        }
        var changed = 0
        var blocked = 0
        // prima le carte che cambiano qualcosa, le invariate in fondo in forma compatta
        val rank = mapOf("changed" to 0, "unblocked" to 1, "blocked" to 2, "waiting" to 3, "failed" to 4,
            "skipped" to 5, "still_blocked" to 6, "same" to 7)
        val list = (0 until (details?.length() ?: 0)).map { details!!.getJSONObject(it) }
            .sortedBy { rank[it.optString("outcome")] ?: 4 }
        for (d in list) {
            val outcome = d.optString("outcome")
            if (outcome == "changed") changed++
            if (outcome == "blocked") blocked++
            if (outcome == "same") {
                same.append("• ").append(d.optString("name"))
                if (d.optBoolean("sim")) same.append(" (sim)")
                when {
                    d.optString("mode") == "keep" -> same.append(" — solo acquisto ").append(Api.coins(d.optLong("buy")))
                    d.optString("mode") == "sell" -> same.append(" — solo vendita ").append(Api.coins(d.optLong("sell")))
                    d.has("buy") -> same.append(" — ").append(Api.coins(d.optLong("buy")))
                        .append(" / ").append(Api.coins(d.optLong("sell")))
                }
                same.append('\n')
                continue
            }
            if (sb.isNotEmpty()) sb.append('\n')
            bold(d.optString("name"))
            if (d.optBoolean("sim")) sb.append(" (sim)")
            sb.append("  ")
            tag(outcome)
            sb.append('\n')
            if (d.optString("mode") == "keep") {
                sb.append("solo acquisto ").append(pair(d.optLong("old_buy"), d.optLong("buy"))).append('\n')
            } else if (d.optString("mode") == "sell") {
                sb.append("solo vendita ").append(pair(d.optLong("old_sell"), d.optLong("sell"))).append('\n')
            } else if (d.has("buy")) {
                sb.append("acquisto ").append(pair(d.optLong("old_buy"), d.optLong("buy")))
                    .append(" · vendita ").append(pair(d.optLong("old_sell"), d.optLong("sell"))).append('\n')
            }
            val source = d.optString("source").takeIf { it.isNotEmpty() && it != "null" && outcome != "blocked" }
            val why = listOfNotNull(d.optString("reason").takeIf { it.isNotEmpty() && it != "null" },
                source?.let { "da $it" }).joinToString(" · ")
            if (why.isNotEmpty()) sb.append(why).append('\n')
            if (outcome != "same" && outcome != "skipped") appendValidateDetail(sb, d)
        }
        for (i in 0 until (removed?.length() ?: 0)) {
            if (sb.isNotEmpty()) sb.append('\n')
            bold(removed!!.optString(i))
            sb.append("  ")
            tag("removed")
            sb.append("\ntolta da Bloccata: mercato oltre la vendita stimata\n")
        }
        if (same.isNotEmpty()) {
            if (sb.isNotEmpty()) sb.append('\n')
            tag("same")
            sb.append(" (acquisto / vendita)\n").append(same)
        }
        val head = "${r.optInt("refreshed")} rivalidate ($changed con target cambiati), " +
            "${r.optInt("waiting")} in attesa stabilità, $blocked in Bloccata, " +
            "${r.optInt("failed")} fallite, ${r.optInt("skipped")} saltate, " +
            "${r.optInt("unblocked")} tornate in Attiva, ${r.optInt("still_blocked")} restano in Bloccata, " +
            "${removed?.length() ?: 0} tolte da Bloccata."
        val msg = android.text.SpannableStringBuilder(head)
        if (sb.isNotEmpty()) msg.append("\n\n").append(sb.trimEnd())
        // resta aperta finche' non si preme Chiudi (niente chiusura con tocco fuori)
        AlertDialog.Builder(this)
            .setTitle("Effetti della Rivalida")
            .setMessage(msg)
            .setCancelable(false)
            .setPositiveButton("Chiudi", null)
            .show()
    }

    /** Dettagli di un cambio (server 1.9.52+ manda calc): stabilita', vendite, percentili, calo atteso,
     *  profitto, mercato. Una voce per riga con l'etichetta in grassetto, come nel sito. */
    private fun appendValidateDetail(sb: android.text.SpannableStringBuilder, d: JSONObject) {
        fun pct(v: Double) = String.format(java.util.Locale.ITALY, "%.2f%%", v).replace(",00%", "%")
        fun num(v: Double) = if (v == Math.floor(v)) Api.coins(v.toLong()) else String.format(java.util.Locale.ITALY, "%.1f", v)
        fun item(key: String, rest: String) {
            sb.append("   • ")
            val start = sb.length
            sb.append(key)
            sb.setSpan(StyleSpan(android.graphics.Typeface.BOLD), start, sb.length, 0)
            sb.append(rest).append('\n')
        }
        val c = d.optJSONObject("calc")
        c?.optJSONObject("entry")?.let { e ->
            val trend = if (e.isNull("trend_pct")) "non disponibile" else pct(e.optDouble("trend_pct"))
            item("Stabilità", ": storico ${num(e.optDouble("history_h"))} h · trend ${e.optInt("window_h", 12)} h " +
                "$trend · fonte ${e.optString("source")}")
        }
        if (c != null && c.has("sold_median")) {
            item("Vendite", ": ${c.optInt("sales")} da ${c.optString("source")} · " +
                "${num(c.optDouble("sales_per_hour"))}/ora · ~${c.optInt("sales_7d")} in " +
                (if (c.optInt("sales_7d_h") > 0) "${c.optInt("sales_7d_h")} ore" else "7 giorni") + " · " +
                "mediana ${Api.coins(c.optLong("sold_median"))}")
            item("Percentili", ": acquisto ${c.optInt("buy_pct")}° = ${Api.coins(c.optLong("buy_pctl"))} · " +
                "vendita ${c.optInt("sell_pct")}° = ${Api.coins(c.optLong("sell_pctl"))}")
            val sellPctl = c.optLong("sell_pctl")
            val sellDrift = c.optLong("sell_drift")
            item("Calo atteso", ": ${pct(c.optDouble("drift_pct_day"))}/giorno su ${c.optInt("hold_hours")} ore" +
                (if (sellDrift != sellPctl) " → vendita ${Api.coins(sellPctl)} → ${Api.coins(sellDrift)}"
                 else " → vendita invariata"))
            item("Profitto minimo", " ${Api.coins(c.optLong("min_profit"))}: ai percentili " +
                Api.coins(c.optLong("profit_pctl")) +
                (if (c.has("buy_for_profit")) " → max acquisto abbassato a ${Api.coins(c.optLong("buy_for_profit"))}"
                 else " (sufficiente)"))
        } else if (c != null) {
            item("Vendite", ": ${c.optInt("sales")} da ${c.optString("source")} (servono almeno 5)")
        }
        d.optJSONObject("market_adjusted")?.let { m ->
            item("Controllo mercato", ": target dai percentili acquisto ${Api.coins(m.optLong("buy"))} / " +
                "vendita ${Api.coins(m.optLong("sell"))} corretti in ${Api.coins(d.optLong("buy"))} / " +
                Api.coins(d.optLong("sell")))
        }
        if (!d.isNull("market") && d.has("market")) {
            val ts = d.optLong("market_ts")
            val at = if (ts > 0) " (" + java.text.SimpleDateFormat("dd/MM/yy, HH:mm", java.util.Locale.ITALY)
                .format(java.util.Date(ts * 1000)) + ")" else ""
            item("Mercato attuale", ": ${Api.coins(d.optLong("market"))}$at")
        }
        if (d.has("profit") && !d.isNull("profit")) {
            val old = if (d.isNull("old_profit")) null else d.optLong("old_profit")
            val now = d.optLong("profit")
            item("Profitto netto", " (tasse 5%): " + (if (old != null && old != now) "${Api.coins(old)} → " else "") +
                Api.coins(now) + (if (d.optLong("buy") > 0) " · rendimento ${pct(now * 100.0 / d.optLong("buy"))}" else ""))
        }
        val note = d.optString("note")
        if (note.isNotEmpty() && !d.isNull("note")) item("Stato", ": $note")
    }

    /** Carta del giocatore nel club da vendere: comprata da qui e non in vendita, oppure da tenere (vera). */
    private fun canSell(p: JSONObject): Boolean {
        val ex = p.optJSONObject("exec") ?: return false
        return ex.optBoolean("mine") && (ex.optBoolean("held") || ex.optBoolean("kept") && !ex.optBoolean("kept_sim"))
    }

    /** Valutazioni del giocatore (come nella ricerca manuale): la carta Futbin la cerca il server. */
    private fun showPlayerValuations(id: Long, name: String, rating: Any?) {
        toast("Cerco la carta su Futbin…")
        background({ Api.clubFutbin(this, id) }) { f ->
            if (f.optBoolean("ok")) SearchDialog.showValuations(this, JSONObject()
                .put("futbin_id", f.optLong("futbin_id")).put("slug", f.optString("slug"))
                .put("name", name.ifEmpty { f.optString("name") }).put("revision", f.optString("revision"))
                .put("rating", rating ?: f.opt("rating")))
            else toast(f.optString("error").ifEmpty { "Valutazioni non disponibili" })
        }
    }

    /** "Vendi": ora al prezzo di mercato oppure al raggiungimento di un valore (manuale o automatico). */
    private fun chooseSell(p: JSONObject) {
        val sa = p.optJSONObject("sell_at")
        val card = (0 until (p.optJSONArray("my_cards")?.length() ?: 0))
            .mapNotNull { p.optJSONArray("my_cards")?.optJSONObject(it) }.firstOrNull { it.optString("status") == "held" }
        val info = mutableListOf<Pair<String, String>>()
        card?.let { c ->
            if (!c.optBoolean("own") || c.optLong("buy_price") > 0) info += "Comprata" to Api.coins(c.optLong("buy_price"))
            if (!c.isNull("market")) info += "Mercato ora" to Api.coins(c.optLong("market"))
            if (!c.isNull("profit_now")) info += "Se vendi ora" to signed(c.optLong("profit_now"))
        }
        val ex = p.optJSONObject("exec")
        if (card == null && ex?.optBoolean("kept") == true) {
            // da tenere: prezzo pagato e profitto (tassa EA 5%) al mercato di adesso
            val paid = ex.optLong("kept_price")
            val market = p.optJSONObject("site")?.optLong("price")?.takeIf { it > 0 } ?: p.optLong("last_price")
            info += "Comprata (da tenere)" to Api.coins(paid)
            if (market > 0) {
                info += "Mercato ora" to Api.coins(market)
                if (paid > 0) info += "Se vendi ora" to signed(market * 95 / 100 - paid)
            }
        }
        if (sa != null && sa.optString("mode") in listOf("auto", "manual"))
            info += "In attesa" to "vendo a ≥ ${Api.coins(sa.optLong("price"))}"
        if (sa?.optString("mode") == "trail")
            info += "Automatica" to "da ${Api.coins(sa.optLong("price"))}, segue il rialzo"
        val actions = mutableListOf(
            SheetAction("⚡ Vendi ora", "Subito, un gradino sotto l'inserzione più bassa della Web App",
                Color.rgb(0xEF, 0x44, 0x44)) { confirmSellNow(p) },
            SheetAction("🤖 Vendita automatica", "Valuta il prezzo, attende il rialzo e vende quando finisce; " +
                "se il mercato crolla vende allo stop loss", Color.rgb(0x16, 0xA3, 0x4A)) { confirmAutoSell(p) },
            SheetAction("🎯 Vendi al valore", "Va in vendita quando il mercato (Web App) arriva al valore che scegli",
                getColor(R.color.accent)) { askSellAt(p) },
            SheetAction("📊 Valutazioni", "Come nella ricerca manuale: prezzi della settimana, rivendita stimata, grafico",
                Color.rgb(0x47, 0x55, 0x69)) {
                showPlayerValuations(p.optLong("id"), p.optString("name"), p.opt("rating"))
            },
        )
        if (sa != null) actions += SheetAction("↩ Annulla attesa", "Torna la vendita normale della regola",
            Color.rgb(0x47, 0x55, 0x69)) {
            background({ Api.cancelSellAt(this, p.optLong("id")) }) { playersShown = ""; toast("Attesa annullata") }
        }
        sellSheet("💰 Vendi ${p.optString("name")}", info, null, actions)
    }

    /** "Modalità acquisto" di una carta da tenere: ora al mercato, al valore scelto o seguendo il ribasso. */
    private fun chooseBuy(p: JSONObject) {
        val r = p.optJSONObject("rule") ?: return
        val maxBuy = r.optLong("max_buy")
        val market = p.optJSONObject("site")?.optLong("price")?.takeIf { it > 0 } ?: p.optLong("last_price")
        val pct = Poller.last?.optJSONObject("settings")?.optDouble("buy_trail_pct", 0.0) ?: 0.0
        val info = mutableListOf<Pair<String, String>>()
        info += "Modalità" to if (r.optInt("buy_now") == 1) "⚡ subito, ≤ ${Api.coins(maxBuy)}"
            else "🤖 automatica da ${Api.coins(maxBuy)}"
        if (market > 0) info += "Mercato ora" to Api.coins(market)
        val autoDesc = if (pct > 0) "Dal prezzo scelto segue il ribasso e compra quando risale del " +
            "${"%.1f".format(java.util.Locale.ITALY, pct)}% dal minimo" else "Compra quando il mercato arriva al prezzo scelto"
        val actions = listOf(
            SheetAction("⚡ Compra ora", "Subito, alla prima inserzione fino al prezzo di mercato attuale",
                Color.rgb(0xEF, 0x44, 0x44)) {
                askBuyPrice(p, "⚡ Compra ora", if (market > 0) market else maxBuy, true,
                    "Compro alla prima inserzione a questo prezzo o sotto, senza attendere il ribasso.")
            },
            SheetAction("🤖 Compra automatica", autoDesc, Color.rgb(0x16, 0xA3, 0x4A)) {
                askBuyPrice(p, "🤖 Compra automatica", maxBuy.takeIf { it > 0 } ?: market, false, autoDesc + ".")
            },
            SheetAction("🎯 Compra al valore", "Compra appena il mercato (Web App) scende al valore che scegli",
                getColor(R.color.accent)) {
                askBuyPrice(p, "🎯 Compra al valore", maxBuy.takeIf { it > 0 } ?: market, true,
                    "Compro alla prima inserzione a questo valore o sotto, senza seguire il ribasso.")
            },
            SheetAction("📊 Valutazioni", "Come nella ricerca manuale: prezzi della settimana, grafico",
                Color.rgb(0x47, 0x55, 0x69)) {
                showPlayerValuations(p.optLong("id"), p.optString("name"), p.opt("rating"))
            },
        )
        sellSheet("🛒 Compra ${p.optString("name")}", info, null, actions)
    }

    /** Prezzo massimo d'acquisto della modalità scelta; buy_now = compra subito, senza seguire il ribasso. */
    private fun askBuyPrice(p: JSONObject, title: String, prefill: Long, now: Boolean, help: String) {
        val field = numberField("Prezzo massimo").apply {
            if (prefill > 0) setText(prefill.toString())
            textSize = 22f
            gravity = Gravity.CENTER
        }
        AppDialog.wireIme(field)
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(8), px(20), 0)
            addView(field)
            addView(TextView(this@MainActivity).apply { text = help; textSize = 13f; alpha = .8f })
        }
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "$title · ${p.optString("name")}", ::px))
            .setView(box)
            .setPositiveButton("Conferma", null)
            .setNegativeButton("Annulla", null)
            .show()
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val price = field.text.toString().toLongOrNull()
            if (price == null || price < 150) { toast("Inserisci un prezzo (minimo 150)"); return@setOnClickListener }
            val fields = JSONObject().put("enabled", 1).put("keep", 1).put("buy_now", if (now) 1 else 0)
                .put("max_buy", price)
            background({ Api.saveRule(this, p.optLong("id"), fields) }) { r ->
                playersShown = ""
                if (!r.optBoolean("ok")) { toast("Non riuscito: ${r.optString("error")}"); return@background }
                toast(if (now) "${p.optString("name")}: compro a ≤ ${Api.coins(price)}"
                      else "${p.optString("name")}: acquisto automatico da ${Api.coins(price)}")
                dlg.dismiss()
            }
        }
    }

    /** Carta gia' in vendita: EA non permette di ritirare o cambiare un'inserzione attiva, si agisce alla scadenza. */
    private fun editListing(p: JSONObject) {
        val c = listedCard(p) ?: return
        val sa = p.optJSONObject("sell_at")
        val info = mutableListOf("In vendita a" to Api.coins(c.optLong("sell_price")) + expiresText(c))
        if (!c.optBoolean("own")) {
            info += "Comprata" to Api.coins(c.optLong("buy_price"))
            info += "Profitto stimato" to signed(c.optLong("profit"))
        }
        if (!c.isNull("market")) info += "Mercato ora" to Api.coins(c.optLong("market"))
        when (sa?.optString("mode")) {
            "list" -> info += "Alla scadenza" to "rimetto in vendita a ${Api.coins(sa.optLong("price"))}"
            "hold" -> info += "Alla scadenza" to "resta tua (vendita annullata)"
        }
        val actions = mutableListOf(
            SheetAction("✏️ Modifica valore", "Alla scadenza la rimetto in vendita al nuovo prezzo",
                getColor(R.color.accent)) { askRelistPrice(p, c) },
            SheetAction("✖ Annulla vendita", "Alla scadenza non la rimetto in vendita: resta tua",
                Color.rgb(0xEF, 0x44, 0x44)) {
                background({ Api.sellAt(this, p.optLong("id"), 0, "hold") }) { r ->
                    playersShown = ""
                    toast(if (r.optBoolean("ok")) "Vendita annullata: alla scadenza resta tua"
                          else "Non riuscito: ${r.optString("error")}")
                }
            },
        )
        if (sa != null) actions += SheetAction("↩ Vendita normale", "Annulla la modifica: alla scadenza decide la regola",
            Color.rgb(0x47, 0x55, 0x69)) {
            background({ Api.cancelSellAt(this, p.optLong("id")) }) { playersShown = ""; toast("Modifica annullata") }
        }
        sellSheet("🏷️ ${p.optString("name")} in vendita", info,
            "EA non permette di ritirare o cambiare un'inserzione attiva: le modifiche valgono quando scade.", actions)
    }

    /** Nuovo prezzo per la rimessa in vendita alla scadenza dell'inserzione. */
    private fun askRelistPrice(p: JSONObject, c: JSONObject) {
        val buy = if (c.optBoolean("own")) 0L else c.optLong("buy_price")
        val field = numberField("Nuovo prezzo").apply {
            setText((p.optJSONObject("sell_at")?.takeIf { it.optString("mode") == "list" }?.optLong("price")
                ?: c.optLong("sell_price")).toString())
            textSize = 22f
            gravity = Gravity.CENTER
        }
        AppDialog.wireIme(field)
        val hint = TextView(this).apply { textSize = 13f; alpha = .8f; gravity = Gravity.CENTER }
        fun refreshHint() {
            val v = field.text.toString().toLongOrNull() ?: 0
            hint.text = if (v <= 0) "Inserisci il prezzo" else if (buy > 0)
                "Netto tassa EA ${Api.coins(v * 95 / 100)} · profitto ${signed(v * 95 / 100 - buy)}"
            else "Netto tassa EA ${Api.coins(v * 95 / 100)}"
        }
        field.addTextChangedListener(object : android.text.TextWatcher {
            override fun afterTextChanged(s: android.text.Editable?) = refreshHint()
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, d: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, d: Int) {}
        })
        refreshHint()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(6), px(20), px(4))
            addView(field)
            addView(hint)
        }
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "✏️ Nuovo prezzo di vendita", ::px))
            .setView(box)
            .setPositiveButton("Conferma", null)
            .setNegativeButton("Indietro", null)
            .show()
        AppDialog.enableIme(dlg)
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val price = field.text.toString().toLongOrNull()
            if (price == null || price <= 0) { toast("Inserisci un prezzo"); return@setOnClickListener }
            background({ Api.sellAt(this, p.optLong("id"), price, "list") }) { r ->
                playersShown = ""
                if (!r.optBoolean("ok")) { toast("Non riuscito: ${r.optString("error")}"); return@background }
                toast("Alla scadenza la rimetto in vendita a ${Api.coins(r.optLong("price"))}")
                dlg.dismiss()
            }
        }
    }

    private class SheetAction(val label: String, val desc: String, val color: Int, val onClick: () -> Unit)

    /** Popup di vendita/modifica: riepilogo in un riquadro e azioni grandi colorate, ognuna con la sua spiegazione. */
    private fun sellSheet(title: String, info: List<Pair<String, String>>, note: String?, actions: List<SheetAction>) {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(16), px(4), px(16), px(4))
        }
        if (info.isNotEmpty()) content.addView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                setColor(0x590A0F1A); cornerRadius = px(10).toFloat(); setStroke(px(1), 0x3300E5FF)
            }
            setPadding(px(12), px(8), px(12), px(8))
            info.forEach { (k, v) ->
                addView(LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    setPadding(0, px(3), 0, px(3))
                    addView(TextView(this@MainActivity).apply { text = k; alpha = .7f; textSize = 14f },
                        LinearLayout.LayoutParams(0, -2, 1f))
                    addView(TextView(this@MainActivity).apply {
                        text = v; textSize = 15f; typeface = Typeface.DEFAULT_BOLD; gravity = Gravity.END
                        if (v.startsWith("-")) setTextColor(getColor(R.color.bad))
                        else if (v.startsWith("+")) setTextColor(getColor(R.color.ok))
                    }, LinearLayout.LayoutParams(0, -2, 1.4f))
                })
            }
        }, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(10) })
        note?.let {
            content.addView(TextView(this).apply { text = "ℹ️ $it"; textSize = 12.5f; alpha = .75f },
                LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(10) })
        }
        var dlg: AlertDialog? = null
        actions.forEach { a ->
            content.addView(LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                background = GradientDrawable().apply { setColor(a.color); cornerRadius = px(12).toFloat() }
                setPadding(px(14), px(10), px(14), px(10))
                isClickable = true
                foreground = getDrawable(android.R.drawable.list_selector_background)
                setOnClickListener { dlg?.dismiss(); a.onClick() }
                addView(TextView(this@MainActivity).apply {
                    text = a.label; textSize = 16f; typeface = Typeface.DEFAULT_BOLD; setTextColor(Color.WHITE)
                })
                addView(TextView(this@MainActivity).apply {
                    text = a.desc; textSize = 12.5f; setTextColor(0xDDFFFFFF.toInt())
                })
            }, LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(8) })
        }
        val scroll = AppDialog.CapScroll(this).apply { addView(content) }
        dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, title, ::px))
            .setView(scroll)
            .setNegativeButton("Chiudi", null)
            .show()
        AppDialog.fitBelowHeader(this, dlg, scroll)
    }

    /** "Al valore": valore scritto a mano oppure calcolato dal server con un riesame fatto adesso. */
    private fun askSellAt(p: JSONObject) {
        val id = p.optLong("id")
        var auto: Long? = null
        val field = numberField("Valore di vendita").apply {
            p.optJSONObject("sell_at")?.let { setText(it.optLong("price").toString()) }
        }
        val info = TextView(this).apply { text = "Inserisci il valore o usa Automatico (riesame)." }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(8), px(20), 0)
            addView(field)
            addView(info)
        }
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "🎯 ${p.optString("name")} al valore", ::px))
            .setView(box)
            .setPositiveButton("Conferma", null)
            .setNeutralButton("🔍 Automatico", null)
            .setNegativeButton("Annulla", null)
            .show()
        dlg.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
            info.text = "Riesame in corso (vendite e prezzi dai siti)…"
            background({ Api.sellAtSuggest(this, id) }) { r ->
                if (!r.optBoolean("ok")) { info.text = r.optString("error"); return@background }
                auto = r.optLong("price")
                field.setText(auto.toString())
                val why = r.optJSONArray("why")
                info.text = "Valore calcolato ${Api.coins(auto)}" +
                    (if (r.isNull("current")) "" else " (mercato ${Api.coins(r.optLong("current"))}, " +
                        "${"%+.1f".format(java.util.Locale.ITALY, r.optDouble("pct"))}%)") +
                    (if (r.isNull("profit")) "" else ", profitto netto ${signed(r.optLong("profit"))}") +
                    (0 until (why?.length() ?: 0)).joinToString("") { "\n• " + why!!.optString(it) } +
                    (if (r.isNull("advice")) "" else "\n" + r.optString("advice"))
            }
        }
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val price = field.text.toString().toLongOrNull()
            if (price == null || price <= 0) { toast("Inserisci un valore"); return@setOnClickListener }
            background({ Api.sellAt(this, id, price, if (price == auto) "auto" else "manual") }) { r ->
                playersShown = ""
                if (!r.optBoolean("ok")) { toast("Non riuscito: ${r.optString("error")}"); return@background }
                toast(if (r.optBoolean("sold")) "Valore già raggiunto: in vendita adesso"
                      else "Vendo quando arriva a ${Api.coins(r.optLong("price"))}")
                dlg.dismiss()
            }
        }
    }

    /** "Vendita automatica": il server fa il riesame (minimo raggiungibile), poi segue il rialzo e vende
     *  quando finisce, come la regola; lo stop loss resta l'uscita se il mercato crolla. */
    private fun confirmAutoSell(p: JSONObject) {
        val id = p.optLong("id")
        val msg = TextView(this).apply { text = "Valutazione del prezzo in corso (vendite e prezzi dai siti)…" }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(8), px(20), 0)
            addView(msg)
        }
        var price = 0L
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "🤖 Vendita automatica", ::px))
            .setView(box)
            .setPositiveButton("Avvia", null)
            .setNegativeButton("Annulla", null)
            .show()
        val ok = dlg.getButton(AlertDialog.BUTTON_POSITIVE).apply { isEnabled = false }
        background({ Api.sellAtSuggest(this, id) }) { r ->
            if (!r.optBoolean("ok")) { msg.text = r.optString("error"); return@background }
            price = r.optLong("price")
            val why = r.optJSONArray("why")
            msg.text = "Minimo di vendita ${Api.coins(price)}" +
                (if (r.isNull("current")) "" else " (mercato ${Api.coins(r.optLong("current"))}, " +
                    "${"%+.1f".format(java.util.Locale.ITALY, r.optDouble("pct"))}%)") +
                (if (r.isNull("profit")) "" else "\nProfitto netto al minimo ${signed(r.optLong("profit"))}") +
                (if (r.optDouble("trail_pct") > 0) "\n\nArrivato al minimo segue il rialzo e vende quando il mercato " +
                    "scende del ${"%.1f".format(java.util.Locale.ITALY, r.optDouble("trail_pct"))}% dal massimo."
                 else "\n\nArrivato al minimo vende al prezzo del momento.") +
                (if (r.isNull("stop_loss")) "\nStop loss non attivo (Impostazioni)."
                 else "\nStop loss: se il mercato scende a ${Api.coins(r.optLong("stop_loss"))} " +
                    "(−${r.optDouble("stop_loss_pct").toInt()}% sull'acquisto) vende al prezzo del momento.") +
                (0 until (why?.length() ?: 0)).joinToString("") { "\n• " + why!!.optString(it) }
            ok.isEnabled = true
        }
        ok.setOnClickListener {
            background({ Api.sellAt(this, id, price, "trail") }) { r ->
                playersShown = ""
                if (!r.optBoolean("ok")) { toast("Non riuscito: ${r.optString("error")}"); return@background }
                toast("Vendita automatica da ${Api.coins(r.optLong("price"))}: segue il rialzo")
                dlg.dismiss()
            }
        }
    }

    /** "Vendi ora": le carte nel club vanno subito in vendita al prezzo di mercato (lo script batte
     *  l'inserzione piu' bassa, non oltre il 10% sotto il mercato). */
    private fun confirmSellNow(p: JSONObject) {
        val id = p.optLong("id")
        val price = p.optLong("last_price")
        AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "⚡ Vendi ora", ::px))
            .setMessage("Vendere subito ${p.optString("name")} al prezzo di mercato" +
                (if (price > 0) " (circa ${Api.coins(price)})" else "") + "?")
            .setPositiveButton("Vendi") { _, _ ->
                background({ Api.sellNow(this, id) }) { r ->
                    playersShown = ""
                    toast(if (r.optBoolean("ok")) "In vendita a circa ${Api.coins(r.optLong("price"))}"
                          else "Non riuscito: ${r.optString("error")}")
                }
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    /** Profitto netto (tassa EA 5%) vendendo ora le carte nel club del giocatore, se noto. */
    private fun profitNow(p: JSONObject): Long? {
        val cards = p.optJSONArray("my_cards")
        val held = (0 until (cards?.length() ?: 0)).mapNotNull { cards?.optJSONObject(it) }
            .filter { it.optString("status") == "held" && !it.isNull("profit_now") }
        if (held.isNotEmpty()) return held.sumOf { it.optLong("profit_now") }
        val ex = p.optJSONObject("exec") ?: return null
        if (!ex.optBoolean("kept") || ex.optLong("kept_price") <= 0) return null
        val market = p.optJSONObject("site")?.optLong("price")?.takeIf { it > 0 } ?: p.optLong("last_price")
        return if (market > 0) market * 95 / 100 - ex.optLong("kept_price") else null
    }

    /** "Vendi tutti": le scelte di 💰 Vendi applicate a ogni selezionato con carte nel club da vendere. */
    private fun chooseSellAll(list: List<JSONObject>) {
        if (list.isEmpty()) return
        if (list.size == 1) { chooseSell(list[0]); return }
        val info = mutableListOf("Giocatori" to list.size.toString())
        val market = list.sumOf { p -> p.optJSONObject("site")?.optLong("price")?.takeIf { it > 0 } ?: p.optLong("last_price") }
        if (market > 0) info += "Mercato ora (totale)" to Api.coins(market)
        val profits = list.mapNotNull(::profitNow)
        if (profits.isNotEmpty()) info += "Se vendi ora" to signed(profits.sum())
        val waiting = list.filter { it.optJSONObject("sell_at") != null }
        if (waiting.isNotEmpty()) info += "Già in attesa" to "${waiting.size}"
        val actions = mutableListOf(
            SheetAction("⚡ Vendi ora tutti", "Subito, ognuno un gradino sotto l'inserzione più bassa della Web App",
                Color.rgb(0xEF, 0x44, 0x44)) { confirmSellNowAll(list) },
            SheetAction("🤖 Vendita automatica", "Per ognuno valuta il prezzo, attende il rialzo e vende quando finisce; " +
                "se il mercato crolla vende allo stop loss", Color.rgb(0x16, 0xA3, 0x4A)) { confirmAutoSellAll(list) },
            SheetAction("🎯 Vendi al valore", "Un valore per giocatore (a mano o col riesame): va in vendita quando " +
                "il mercato (Web App) ci arriva", getColor(R.color.accent)) { askSellAtAll(list) },
        )
        if (waiting.isNotEmpty()) actions += SheetAction("↩ Annulla attese (${waiting.size})",
            "Torna la vendita normale della regola", Color.rgb(0x47, 0x55, 0x69)) {
            background({ waiting.count { Api.cancelSellAt(this, it.optLong("id")).optBoolean("ok") } }) { k ->
                playersShown = ""; toast("Attese annullate: $k di ${waiting.size}")
            }
        }
        sellSheet("💰 Vendi ${list.size} giocatori", info,
            list.joinToString(" · ") { it.optString("name") }, actions)
    }

    private fun confirmSellNowAll(list: List<JSONObject>) {
        AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "⚡ Vendi ora tutti", ::px))
            .setMessage("Vendere subito al prezzo di mercato:\n" + list.joinToString("\n") { p ->
                "• ${p.optString("name")}" + (if (p.optLong("last_price") > 0) " (circa ${Api.coins(p.optLong("last_price"))})" else "")
            })
            .setPositiveButton("Vendi tutti") { _, _ ->
                background({ list.map { p -> p.optString("name") to Api.sellNow(this, p.optLong("id")) } }) { res ->
                    playersShown = ""
                    val ko = res.filter { !it.second.optBoolean("ok") }
                    toast(if (ko.isEmpty()) "In vendita: ${res.size} giocatori"
                          else "In vendita ${res.size - ko.size} di ${res.size}; non riusciti: " +
                              ko.joinToString(", ") { "${it.first} (${it.second.optString("error")})" })
                }
            }
            .setNegativeButton("Annulla", null)
            .show()
    }

    /** Vendita automatica per tutti: riesame di ognuno (uno alla volta), poi Avvia per quelli valutati. */
    private fun confirmAutoSellAll(list: List<JSONObject>) {
        val msg = TextView(this).apply { text = "Valutazione dei prezzi in corso (vendite e prezzi dai siti)…" }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(8), px(20), 0)
            addView(msg)
        }
        val scroll = AppDialog.CapScroll(this).apply { addView(content) }
        val prices = HashMap<Long, Long>()
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "🤖 Vendita automatica · ${list.size} giocatori", ::px))
            .setView(scroll)
            .setPositiveButton("Avvia", null)
            .setNegativeButton("Annulla", null)
            .show()
        AppDialog.fitBelowHeader(this, dlg, scroll)
        val ok = dlg.getButton(AlertDialog.BUTTON_POSITIVE).apply { isEnabled = false }
        val lines = list.map { "• ${it.optString("name")}: …" }.toMutableList()
        var head = ""
        fun show() { msg.text = (if (head.isEmpty()) "" else "$head\n\n") + lines.joinToString("\n") }
        show()
        Thread {
            list.forEachIndexed { i, p ->
                val r = try { Api.sellAtSuggest(this, p.optLong("id")) } catch (e: Exception) {
                    JSONObject().put("error", e.message ?: "errore")
                }
                runOnUiThread {
                    val name = p.optString("name")
                    if (!r.optBoolean("ok")) lines[i] = "• $name: ⚠ ${r.optString("error").ifEmpty { "non valutato" }}"
                    else {
                        prices[p.optLong("id")] = r.optLong("price")
                        lines[i] = "• $name: minimo ${Api.coins(r.optLong("price"))}" +
                            (if (r.isNull("profit")) "" else " · profitto ${signed(r.optLong("profit"))}")
                        if (head.isEmpty()) head = (if (r.optDouble("trail_pct") > 0) "Arrivato al minimo segue il rialzo e vende " +
                            "quando il mercato scende del ${"%.1f".format(java.util.Locale.ITALY, r.optDouble("trail_pct"))}% dal massimo."
                            else "Arrivato al minimo vende al prezzo del momento.") +
                            (if (r.isNull("stop_loss")) " Stop loss non attivo (Impostazioni)."
                             else " Stop loss: −${r.optDouble("stop_loss_pct").toInt()}% sull'acquisto, vende al prezzo del momento.")
                    }
                    show()
                    if (i == list.lastIndex) ok.isEnabled = prices.isNotEmpty()
                }
            }
        }.start()
        ok.setOnClickListener {
            ok.isEnabled = false
            val todo = list.filter { it.optLong("id") in prices }
            background({ todo.count { Api.sellAt(this, it.optLong("id"), prices.getValue(it.optLong("id")), "trail").optBoolean("ok") } }) { k ->
                playersShown = ""
                toast("Vendita automatica avviata per $k di ${todo.size}")
                dlg.dismiss()
            }
        }
    }

    /** Vendi al valore per tutti: un campo per giocatore, scritto a mano o riempito dal riesame (🔍 Automatico). */
    private fun askSellAtAll(list: List<JSONObject>) {
        val auto = HashMap<Long, Long>()
        val fields = list.associate { p ->
            p.optLong("id") to numberField("Valore").apply {
                p.optJSONObject("sell_at")?.optLong("price")?.takeIf { it > 0 }?.let { setText(it.toString()) }
            }
        }
        val notes = list.associate { p -> p.optLong("id") to TextView(this).apply { textSize = 12f; alpha = .75f } }
        val info = TextView(this).apply { text = "Inserisci i valori o usa Automatico (riesame di ognuno)." }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(8), px(20), 0)
            addView(info)
            list.forEach { p ->
                val id = p.optLong("id")
                addView(LinearLayout(this@MainActivity).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, px(6), 0, 0)
                    addView(TextView(this@MainActivity).apply {
                        text = p.optString("name") + (if (p.optLong("last_price") > 0) "\nmercato ${Api.coins(p.optLong("last_price"))}" else "")
                        textSize = 14f
                    }, LinearLayout.LayoutParams(0, -2, 1.3f))
                    addView(fields.getValue(id), LinearLayout.LayoutParams(0, -2, 1f))
                })
                addView(notes.getValue(id))
            }
        }
        val scroll = AppDialog.CapScroll(this).apply { addView(content) }
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "🎯 Al valore · ${list.size} giocatori", ::px))
            .setView(scroll)
            .setPositiveButton("Conferma", null)
            .setNeutralButton("🔍 Automatico", null)
            .setNegativeButton("Annulla", null)
            .show()
        AppDialog.fitBelowHeader(this, dlg, scroll)
        AppDialog.enableIme(dlg)
        val autoBtn = dlg.getButton(AlertDialog.BUTTON_NEUTRAL)
        autoBtn.setOnClickListener {
            autoBtn.isEnabled = false
            info.text = "Riesame in corso (vendite e prezzi dai siti)…"
            Thread {
                list.forEachIndexed { i, p ->
                    val id = p.optLong("id")
                    val r = try { Api.sellAtSuggest(this, id) } catch (e: Exception) {
                        JSONObject().put("error", e.message ?: "errore")
                    }
                    runOnUiThread {
                        if (!r.optBoolean("ok")) notes.getValue(id).text = "⚠ ${r.optString("error").ifEmpty { "non valutato" }}"
                        else {
                            auto[id] = r.optLong("price")
                            fields.getValue(id).setText(r.optLong("price").toString())
                            notes.getValue(id).text = "calcolato" +
                                (if (r.isNull("current")) "" else ", ${"%+.1f".format(java.util.Locale.ITALY, r.optDouble("pct"))}% sul mercato") +
                                (if (r.isNull("profit")) "" else ", profitto ${signed(r.optLong("profit"))}")
                        }
                        if (i == list.lastIndex) { info.text = "Valori calcolati: puoi correggerli prima di confermare."; autoBtn.isEnabled = true }
                    }
                }
            }.start()
        }
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val todo = list.mapNotNull { p ->
                val id = p.optLong("id")
                fields.getValue(id).text.toString().toLongOrNull()?.takeIf { it > 0 }?.let { id to it }
            }
            if (todo.isEmpty()) { toast("Inserisci almeno un valore"); return@setOnClickListener }
            background({ todo.map { (id, price) -> Api.sellAt(this, id, price, if (price == auto[id]) "auto" else "manual") } }) { res ->
                playersShown = ""
                val okN = res.count { it.optBoolean("ok") }
                val sold = res.count { it.optBoolean("sold") }
                toast("Al valore: $okN di ${todo.size} impostati" + (if (sold > 0) ", $sold già in vendita" else "") +
                    (if (todo.size < list.size) " (${list.size - todo.size} senza valore, invariati)" else ""))
                dlg.dismiss()
            }
        }
    }

    private fun renderBudget(s: JSONObject) {
        val b = s.optJSONObject("budget") ?: JSONObject()
        val settings = s.optJSONObject("settings") ?: JSONObject()
        val keys = tradeFields.keys.filter { settings.has(it) }.toSet()
        if ((!budgetFieldsFilled || keys != budgetFieldsKeys) && settings.has("reserve_pct")) {
            fillTradeSettings(settings)
            budgetFieldsFilled = true
            budgetFieldsKeys = keys
        }
        budgetText.text = if (b.isNull("available")) "Budget: crediti sconosciuti (apri la Web App con lo userscript)"
        else "Budget ${Api.coins(b.opt("available"))} = crediti ${Api.coins(b.opt("coins"))} − riserva " +
            "${b.optInt("reserve_pct")}% (${Api.coins(b.opt("reserve"))}) − in corso ${Api.coins(b.opt("committed"))}"
        if (b.has("scan_min_price")) {
            profitText?.text = "Rendimento minimo: ${b.optString("scan_roi_bands")}\n" +
                "Ricerca da ${Api.coins(b.opt("scan_min_price"))} (sotto, il profitto minimo richiederebbe " +
                "un rendimento più alto)"
        }
        spendText?.text = if (b.isNull("available")) "Max totale spendibile: crediti sconosciuti (apri la Web App)"
        else "Max totale spendibile: ${Api.coins(b.opt("available"))} (crediti ${Api.coins(b.opt("coins"))} − " +
            "riserva ${b.optInt("reserve_pct")}% − in corso ${Api.coins(b.opt("committed"))})\n" +
            "Max singolo acquisto: " + (if (b.optInt("max_single") > 0 && b.optInt("max_single") < b.optInt("available"))
                Api.coins(b.opt("max_single")) else "${Api.coins(b.opt("available"))} (= max totale)")

        val sc = s.optJSONObject("scan") ?: JSONObject()
        val running = sc.optBoolean("running")
        scanButton.text = if (running) "Annulla ricerca" else "Cerca occasioni"
        updatingSwitch = true
        scanAutoFollowSwitch.isChecked = s.optJSONObject("settings")?.optBoolean("scan_auto_follow") == true
        updatingSwitch = false
        val error = sc.optString("error").takeIf { it.isNotEmpty() && it != "null" }
        // i dettagli della ricerca vanno nel popup ⓘ accanto al testo
        scanSummary = if (running) "" else sc.optJSONObject("info")?.optString("summary")
            ?.takeIf { it.isNotEmpty() && it != "null" } ?: ""
        scanInfoButton.visibility = if (scanSummary.isEmpty()) View.GONE else View.VISIBLE
        scanText.text = when {
            running -> "⏳ ${sc.optString("progress")}"
            error != null -> "❌ $error"
            sc.optDouble("finished", 0.0) > 0 -> "Short list dei migliori 10 su " +
                "${sc.optJSONObject("info")?.optInt("analyzed") ?: 0} carte analizzate: " +
                "${sc.optInt("ok_count")} nei parametri (profitto ≥ ${Api.coins(sc.opt("min_profit"))}) " +
                "(budget ${Api.coins(sc.opt("budget"))})" + autoScanText(s)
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
        // giocatori in watchlist con la regola di solo acquisto (o solo vendita) attiva
        val pl = s.optJSONArray("players") ?: JSONArray()
        fun activeIds(flag: String) = (0 until pl.length()).mapNotNull { pl.optJSONObject(it) }
            .filter { it.optJSONObject("rule")?.let { r -> r.optInt(flag) == 1 && r.optInt("enabled") == 1 } == true }
            .map { it.optLong("id") }.toSet()
        val keepIds = activeIds("keep")
        val sellIds = activeIds("sell_only")
        for (i in 0 until list.length()) {
            val search = list.optJSONObject(i) ?: continue
            searchesBox.addView(searchCard(search, keepIds, sellIds))
        }
    }

    private fun searchDeleteButton(s: JSONObject): View {
        val sid = s.optLong("id")
        return button("✕") {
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
    }

    private fun searchCard(s: JSONObject, keepIds: Set<Long>, sellIds: Set<Long>): View {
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
        if (SearchDialog.Market.isMarket(s.optString("item_type"))) {
            // ricerca Web App (allenatori, oggetti club, consumabili): attiva finche' non compra
            val active = s.optInt("active") == 1
            card.addView(TextView(this).apply {
                text = s.optString("name"); setTypeface(typeface, Typeface.BOLD); textSize = 15f
            })
            card.addView(TextView(this).apply {
                text = SearchDialog.Market.summary(s.optString("item_type"), s.optJSONObject("ea_filters") ?: JSONObject())
                alpha = .75f; textSize = 12f; setPadding(0, px(2), 0, px(4))
            })
            card.addView(TextView(this).apply {
                text = if (active) "🟢 Attiva: la Web App compra la prima inserzione a ≤ ${Api.coins(s.opt("keep_price"))}"
                    else "Ferma · prezzo massimo ${Api.coins(s.opt("keep_price"))}: premi Add List"
                alpha = .85f; setPadding(0, 0, 0, px(6))
            })
            val toggle = if (active) button("Ferma") { background({ Api.cancelSearch(this, sid) }) { } }
                else addListButton() {
                    background({ Api.runSearch(this, sid) }) { r ->
                        toast(r.optString("error").takeIf { it.isNotEmpty() && it != "null" }
                            ?: "Avviata: la Web App cerca sul mercato")
                    }
                }
            card.addView(row(toggle, button("Modifica") { SearchDialog.show(this, s) { } }, searchDeleteButton(s)))
            return card
        }
        val buyNow = s.optString("mode") == "now"  // acquista ora: solo acquisto senza seguire il ribasso
        // compravendita manuale: compra come solo acquisto / acquista ora, poi parte la vendita scelta
        val flip = s.optString("mode") == "flip"
        val keep = s.optString("mode") == "keep" || buyNow || flip
        val sellMode = s.optString("mode") == "sell"
        val player = s.optJSONObject("player")
        val title = TextView(this).apply {
            text = s.optString("name")
            setTypeface(typeface, Typeface.BOLD)
            textSize = 15f
        }
        val eaId = player?.optLong("ea_id") ?: 0L
        // giocatore scelto: Avvia non cerca su Futbin, lo mette in watchlist in solo acquisto al prezzo migliore
        val buyOnly = keep || (!sellMode && (player?.optLong("futbin_id") ?: 0L) > 0)
        // gia' in watchlist: il tasto per aggiungerlo non serve
        val inWl = (buyOnly && eaId in keepIds) || (sellMode && eaId in sellIds)
        if (player != null) {
            // giocatore salvato con la ricerca: carta a sinistra, un tocco apre scheda o valutazioni
            val head = LinearLayout(this).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setOnClickListener { v -> searchPlayerMenu(v, player, s) }
            }
            if (eaId > 0) head.addView(ImageView(this).apply {
                setImageResource(R.drawable.logo)
                adjustViewBounds = true
                loadThumb(eaId, this)
            }, LinearLayout.LayoutParams(px(52), -2).apply { marginEnd = px(10) })
            head.addView(LinearLayout(this).apply {
                orientation = LinearLayout.VERTICAL
                addView(title)
                addView(TextView(this@MainActivity).apply {
                    text = listOf(player.optString("name"), if (player.isNull("rating")) "" else player.opt("rating").toString(),
                        player.optString("revision")).filter { it.isNotEmpty() }.joinToString(" ") + " · tocca per scheda e valutazioni"
                    textSize = 12f; alpha = .75f
                    setTextColor(getColor(R.color.accent_light))
                })
            }, LinearLayout.LayoutParams(0, -2, 1f))
            card.addView(head)
        } else card.addView(title)
        if (keep) card.addView(TextView(this).apply {
            val sp = s.optLong("sell_price")
            text = if (flip) "🔄 Compravendita: " + (if (s.optString("flip_buy") == "now")
                    "compra la prima inserzione a ≤ ${Api.coins(s.opt("keep_price"))}"
                else "parte da ${Api.coins(s.opt("keep_price"))}, segue il ribasso e compra alla risalita") + ", poi " +
                when (s.optString("flip_sell")) {
                    "now" -> "vende subito al mercato"
                    "value" -> "vende quando i siti arrivano a ${Api.coins(sp)}"
                    else -> "vendita automatica da " + (if (sp > 0) Api.coins(sp) else "minimo stimato all'acquisto") +
                        " seguendo il rialzo"
                }
            else if (buyNow) "⚡ Acquista ora da tenere: compra la prima inserzione a ≤ ${Api.coins(s.opt("keep_price"))}"
                else "🛒 Solo acquisto da tenere: parte da ${Api.coins(s.opt("keep_price"))}, segue il ribasso e compra alla risalita"
            textSize = 12.5f; setPadding(0, px(4), 0, px(2))
        })
        if (sellMode) card.addView(TextView(this).apply {
            val p = s.optLong("sell_price")
            text = "💸 Solo vendita dalla rosa: " + (if (p > 0) "minimo ${Api.coins(p)}" else "minimo dalla valutazione") +
                ", segue il rialzo e vende quando finisce"
            textSize = 12.5f; setPadding(0, px(4), 0, px(2))
        })
        val chips = if (keep || sellMode) "" else filterSummary(s.optJSONObject("filters") ?: JSONObject())
        if (chips.isNotEmpty()) {
            card.addView(TextView(this).apply {
                text = chips; alpha = .75f; textSize = 12f; setPadding(0, px(2), 0, px(4))
            })
        }
        val info = run.optJSONObject("info") ?: JSONObject()
        val summary = info.optString("summary").takeIf { it.isNotEmpty() && it != "null" }
        val status = when {
            inWl && sellMode -> "✅ In watchlist in solo vendita (scheda Stato): vende solo se è nella rosa e trasferibile"
            inWl && flip -> "✅ In watchlist: compra, poi rivende come scelto (scheda Stato)"
            inWl && buyNow -> "✅ In watchlist con la regola acquista ora (scheda Stato)"
            flip -> "Non in watchlist: premi Add List"
            inWl -> "✅ In watchlist con la regola di solo acquisto (scheda Stato) · Cambia per acquistare ora"
            keep -> "Non in watchlist: premi Add List… e scegli come comprarlo"
            sellMode -> "Add List: verifica nella Web App che sia nella rosa e trasferibile, poi lo mette in vendita"
            buyOnly && !running -> "Add List…: scegli come comprarlo (solo acquisto, acquista ora) o venderlo"
            running && run.optBoolean("queued") -> "⏳ in coda: parte quando finisce la ricerca in corso"
            running -> "⏳ ${run.optString("progress")}"
            run.optString("error").takeIf { it.isNotEmpty() && it != "null" } != null ->
                "❌ ${run.optString("error")}"
            run.optDouble("finished", 0.0) > 0 ->
                "${run.optInt("ok_count")} carte nei parametri" +
                    " su ${results.length()}" + (if (summary != null) "" else
                        " · da ${Api.coins(info.opt("min_price"))} a ${Api.coins(info.opt("max_price"))}")
            else -> "Mai avviata"
        } + if (s.optInt("repeat_min") > 0) " · 🔁 ogni ${s.optInt("repeat_min")} min" else ""
        val statusView = TextView(this).apply { text = status; alpha = .85f; setPadding(0, 0, 0, px(6)) }
        card.addView(if (summary == null || running) statusView
            else textWithInfo(statusView, infoButton("Dettagli · ${s.optString("name")}") { summary }))

        val runBtn = if (running) button("Annulla") {
            background({ Api.cancelSearch(this, sid) }) { }
        } else if (!flip && (player?.optLong("futbin_id") ?: 0L) > 0) {
            // giocatore salvato: si sceglie come comprarlo (o venderlo), anche se e' gia' in watchlist
            if (inWl) button("Cambia") { SearchDialog.showValuations(this, player!!, s) }
            else addListButton("Add List…") { SearchDialog.showValuations(this, player!!, s) }
        } else if (inWl) null else addListButton() {
            background({ Api.runSearch(this, sid) }) { r ->
                r.optString("error").takeIf { it.isNotEmpty() && it != "null" }?.let { toast(it) }
                    ?: if (sellMode) toast("In watchlist: solo vendita, verifico la rosa nella Web App")
                    else if (flip) toast("Aggiunto alla watchlist: compra, poi rivende")
                    else if (buyOnly) toast("Aggiunto alla watchlist: solo acquisto") else Unit

            }
        }
        val editBtn = button("Modifica") { SearchDialog.show(this, s) { } }
        val open = sid in openSearchIds && results.length() > 0
        val resBtn = if (results.length() == 0) null else button(if (open) "Nascondi" else "Risultati (${results.length()})") {
            if (sid in openSearchIds) openSearchIds.remove(sid) else openSearchIds.add(sid)
            Poller.last?.let { renderSearches(it) }
        }
        card.addView(row(*listOfNotNull(runBtn, editBtn, resBtn, searchDeleteButton(s)).toTypedArray()))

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

    /** Giocatore salvato in una ricerca: scheda (carta e caratteristiche) o valutazioni (compravendita e da tenere). */
    private fun searchPlayerMenu(anchor: View, player: JSONObject, search: JSONObject) {
        val eaId = player.optLong("ea_id")
        PopupMenu(this, anchor).apply {
            menu.add("🃏 Scheda giocatore").apply { isEnabled = eaId > 0 }.setOnMenuItemClickListener {
                CardDialog.show(this@MainActivity, eaId, player.optString("name")); true
            }
            menu.add("📊 Valutazioni").setOnMenuItemClickListener {
                SearchDialog.showValuations(this@MainActivity, player, search); true
            }
        }.show()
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

    /** Ricerca candidati automatica: ogni quanti minuti e quando parte la prossima. */
    private fun autoScanText(s: JSONObject): String {
        val every = s.optJSONObject("settings")?.optDouble("scan_auto_every_min", 0.0) ?: 0.0
        if (every.isNaN() || every <= 0) return ""
        val started = s.optJSONObject("scan")?.optDouble("started", 0.0) ?: 0.0
        val next = if (started > 0) " (prossima verso le " + java.text.SimpleDateFormat("HH:mm", java.util.Locale.ITALY)
            .format(java.util.Date(((started + every * 60) * 1000).toLong())) + ")" else ""
        return "\n🔁 Automatica ogni ${Math.round(every)} minuti$next"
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
        // stesso schema delle righe della Watchlist (tab Stato): miniatura a sinistra,
        // profitto in verde grassetto, poi compra/vendi, dati di mercato in grigio e orari 🕒
        val trend = if (r.isNull("trend_7d_pct")) "–" else "${r.optDouble("trend_7d_pct")}%"
        val profitLine = "Profitto ~${Api.coins(r.opt("profit"))}"
        val priceLine = "compra ≤ ${Api.coins(r.opt("buy_target"))} · vendi ${Api.coins(r.opt("sell_target"))}"
        val marketLine = "${r.optDouble("roi_pct")}% netto · ${r.optDouble("sales_per_hour")} vendite/h" +
            (if (r.isNull("sales_7d")) "" else " (${Api.coins(r.opt("sales_7d"))} in " +
                (if (r.optInt("sales_7d_h") > 0) "${r.optInt("sales_7d_h")}h)" else "7g)")) + " · 7g $trend"
        val full = "$profitLine\n$priceLine\n$marketLine${timingText(r)}"
        val body = TextView(this).apply {
            text = SpannableString(full).apply {
                setSpan(StyleSpan(Typeface.BOLD), 0, profitLine.length, 0)
                setSpan(ForegroundColorSpan(getColor(R.color.ok)), 0, profitLine.length, 0)
                val mAt = full.indexOf(marketLine)
                setSpan(ForegroundColorSpan(getColor(R.color.muted)), mAt, mAt + marketLine.length, 0)
            }
            setPadding(px(4), px(4), 0, px(4))
        }
        val thumb = ImageView(this).apply {
            setImageResource(R.drawable.logo)  // finché la carta non è scaricata
            scaleType = ImageView.ScaleType.FIT_CENTER
        }
        if (!r.isNull("ea_id")) loadThumb(r.optLong("ea_id"), thumb)
        card.addView(LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            addView(thumb, LinearLayout.LayoutParams(px(54), px(72)).apply { marginEnd = px(6) })
            addView(body, LinearLayout.LayoutParams(0, -2, 1f))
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
            card.addView(row(*listOfNotNull(cardButton, addListButton() {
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

    /** Proposta chiusa: esito (fallita, scaduta, messa in vendita…) e motivo dal server. */
    private fun closedProposalCard(p: JSONObject): View {
        val (t, sub) = Api.describe(p)
        val st = p.optString("status")
        val outcome = if (p.optString("kind") == "sell" && st == "done") {
            if (!p.isNull("sold_price")) "💰 venduta a ${Api.coins(p.opt("sold_price"))}" else "🏷️ in vendita"
        } else STATUS_IT[st] ?: st
        val msg = p.optString("message").takeIf { it.isNotEmpty() && it != "null" }
        val card = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(10), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { bottomMargin = px(8) }
        }
        card.addView(TextView(this).apply { text = t; setTypeface(typeface, Typeface.BOLD) })
        card.addView(TextView(this).apply {
            text = "$sub\n$outcome"
            if (st == "failed" || st == "uncertain") setTextColor(0xFFE5484D.toInt())
        })
        msg?.let { m -> card.addView(TextView(this).apply { text = m; textSize = 13f; alpha = .75f }) }
        card.addView(row(button("Scheda") { CardDialog.show(this, p.optLong("player_id"), p.optString("name")) }))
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

    /** Pagina di una scheda: ritorna il contenitore dei riquadri.
     *  [scroll] false: la pagina riempie lo schermo (la scheda Club ha la sua lista). */
    private fun page(frame: FrameLayout, scroll: Boolean = true): LinearLayout {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), 0, px(12), if (scroll) px(16) else 0)
        }
        val host: View = if (scroll) ScrollView(this).apply {
            addView(content, FrameLayout.LayoutParams(-1, -2))
        } else content
        host.visibility = View.GONE
        frame.addView(host, FrameLayout.LayoutParams(-1, -1))
        pages.add(host)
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
        if (currentTab == TAB_HISTORY) loadLog()
        if (currentTab == TAB_CLUB) loadClub(club == null)
    }

    // ---------------------------------------------------------------- Club
    /** Club: giocatori del club fuori dalla rosa attiva, al miglior prezzo, in due sotto-schede come la Watchlist.
     *  Non vende da qui: 💸 Vendi apre la Ricerca manuale in Solo vendita col giocatore. */
    private fun buildClub(page: LinearLayout) {
        val bar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundResource(R.drawable.bg_subtabbar)
        }
        clubSubButtons = listOf("💰 VENDIBILI", "🔒 NON SCAMB.").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 14f
                letterSpacing = .04f
                setShadowLayer(3f, 0f, 1f, 0x99000000.toInt())
                setPadding(px(4), px(14), px(4), px(14))
                setOnClickListener { showClubSub(i == 1) }
            }.also { bar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        page.addView(bar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(12) })
        val card = section(page, "Club, rosa e non assegnati")
        clubInfo = TextView(this).apply { textSize = 13f }
        card.addView(clubInfo)
        clubRefreshButton = button("↻ Leggi dalla Web App") { refreshClub() }
        card.addView(row(clubRefreshButton))
        clubFilter = EditText(this).apply {
            hint = "Filtra per nome…"
            inputType = InputType.TYPE_CLASS_TEXT
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) {}
                override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {}
                override fun afterTextChanged(s: android.text.Editable?) = renderClub()
            })
        }
        card.addView(clubFilter, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(6) })
        val placeBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        clubPlaceButtons = listOf("👕 CLUB", "⚽ ROSA").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 14f
                setPadding(px(4), px(10), px(4), px(10))
                setOnClickListener { showClubPlace(i) }
            }.also { placeBar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        card.addView(placeBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(4) })
        val sortBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        clubSortButtons = listOf("Prezzo ↓", "Overall", "Nome").mapIndexed { i, t ->
            TextView(this).apply {
                text = t
                gravity = Gravity.CENTER
                maxLines = 1
                textSize = 13f
                setPadding(px(4), px(8), px(4), px(8))
                setOnClickListener {
                    clubSort = i
                    getPreferences(MODE_PRIVATE).edit().putInt("club_sort", i).apply()
                    styleClubTabs(); renderClub()
                }
            }.also { sortBar.addView(it, LinearLayout.LayoutParams(0, -2, 1f)) }
        }
        card.addView(sortBar, LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(4) })
        clubTotal = TextView(this).apply { textSize = 12f; alpha = .7f; setPadding(0, px(4), 0, 0) }
        card.addView(clubTotal)
        // sempre visibile in Vendibili: comparendo alla prima pressione sposterebbe le carte sotto il dito
        clubSelBar = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(12), px(8), px(12), px(10))
            setBackgroundResource(R.drawable.bg_card_deal)
            layoutParams = LinearLayout.LayoutParams(-1, -2).apply { topMargin = px(8) }
        }
        clubSelTitle = TextView(this).apply { textSize = 13f }
        clubSelBar.addView(clubSelTitle)
        clubSellSelButton = addListButton("Add List selezionati") { sellClubSelected() }
        clubSelBar.addView(row(clubSellSelButton,
            button("Seleziona tutti") { clubSelectAll() },
            button("Deseleziona") { clubSelected.clear(); renderClub() }))
        card.addView(clubSelBar)
        val listWrap = FrameLayout(this)
        clubList = RecyclerView(this).apply {
            layoutManager = LinearLayoutManager(this@MainActivity)
            adapter = clubAdapter
            itemAnimator = null
            setHasFixedSize(true)
        }
        clubEmpty = TextView(this).apply {
            text = "Nessun giocatore in questa scheda."
            alpha = .7f
            gravity = Gravity.CENTER
            setPadding(0, px(16), 0, px(8))
            visibility = View.GONE
        }
        listWrap.addView(clubList, FrameLayout.LayoutParams(-1, -1))
        listWrap.addView(clubEmpty, FrameLayout.LayoutParams(-1, -2).apply { gravity = Gravity.CENTER })
        card.addView(listWrap, LinearLayout.LayoutParams(-1, 0, 1f))
        card.addView(TextView(this).apply {
            text = "Add List mette la carta in watchlist in Solo vendita (niente ricerca manuale), col minimo stimato. " +
                "Con la selezione multipla ogni carta va direttamente in watchlist. Rosa: solo i titolari e la panchina, una per una."
            textSize = 12f; alpha = .65f; setPadding(0, px(8), 0, px(8))
        })
        (card.layoutParams as LinearLayout.LayoutParams).apply { height = 0; weight = 1f }
        clubLocked = getPreferences(MODE_PRIVATE).getBoolean("club_locked", false)
        clubSort = getPreferences(MODE_PRIVATE).getInt("club_sort", 0).coerceIn(0, 2)
        clubPlace = getPreferences(MODE_PRIVATE).getInt("club_place", 0).coerceIn(0, 1)
        styleClubTabs()
    }

    private fun showClubPlace(place: Int) {
        clubPlace = place
        clubSelected.clear()
        getPreferences(MODE_PRIVATE).edit().putInt("club_place", place).apply()
        styleClubTabs()
        renderClub()
    }

    private fun showClubSub(locked: Boolean) {
        clubLocked = locked
        clubSelected.clear()  // la selezione vale solo in Vendibili
        getPreferences(MODE_PRIVATE).edit().putBoolean("club_locked", locked).apply()
        styleClubTabs()
        renderClub()
    }

    private fun styleClubTabs() {
        clubSubButtons.forEachIndexed { k, b -> styleSubTab(b, (k == 1) == clubLocked) }
        clubPlaceButtons.forEachIndexed { k, b -> styleSubTab(b, k == clubPlace) }
        clubSortButtons.forEachIndexed { k, b -> styleSubTab(b, k == clubSort) }
    }

    private fun styleSubTab(b: TextView, on: Boolean) {
        b.setTextColor(if (on) getColor(R.color.accent_light) else 0xFFDBE6F3.toInt())
        b.typeface = if (on) CONDENSED_BOLD else Typeface.create("sans-serif-condensed-medium", Typeface.NORMAL)
        if (on) b.setBackgroundResource(R.drawable.bg_subtab_on) else b.background = null
    }

    /** [first]: club mai letto e script collegato → si chiede subito la lettura alla Web App. */
    private fun loadClub(first: Boolean = false) {
        if (Api.server(this).isEmpty() || clubLoading) return
        clubLoading = true
        if (club == null) clubInfo.text = "⏳ Carico…"
        Thread {
            val res = try { Api.club(this) } catch (e: Exception) {
                JSONObject().put("error", e.message ?: e.javaClass.simpleName)
            }
            runOnUiThread {
                clubLoading = false
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (!res.has("cards")) {
                    clubInfo.text = "❌ Club non disponibile: " + res.optString("error").ifEmpty { "aggiorna il server" }
                    return@runOnUiThread
                }
                club = res
                if (first && res.isNull("ts") && !res.optBoolean("pending") && res.optBoolean("script_online")) refreshClub()
                else renderClub()
            }
        }.start()
    }

    private fun refreshClub() {
        clubRefreshButton.isEnabled = false
        background({ Api.clubRefresh(this) }) { r ->
            if (!r.optBoolean("script_online"))
                toast("Script nella Web App non collegato: il club si legge appena si collega")
            loadClub()
        }
    }

    private fun clubCardLocked(o: JSONObject) = !o.optBoolean("tradable") || o.optBoolean("loan")

    private fun renderClub() {
        val c = club ?: return
        val arr = c.optJSONArray("cards") ?: JSONArray()
        val cards = (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }
        clubSubButtons[0].text = "💰 VENDIBILI (${cards.count { !clubCardLocked(it) }})"
        clubSubButtons[1].text = "🔒 NON SCAMB. (${cards.count { clubCardLocked(it) }})"
        val pending = c.optBoolean("pending")
        clubInfo.text = listOfNotNull(
            ("⏳ " + c.optString("wait").ifEmpty { "Lettura del club nella Web App in corso…" }).takeIf { pending },
            c.optString("error").takeIf { it.isNotEmpty() }?.let { "❌ Ultima lettura non riuscita: $it" },
            if (!c.isNull("ts")) "Letto " + java.text.SimpleDateFormat("dd/MM HH:mm", java.util.Locale.ITALY)
                .format(java.util.Date((c.optDouble("ts") * 1000).toLong()))
            else "Club mai letto: premi «Leggi dalla Web App».".takeIf { !pending },
            "⚠ Rosa attiva non letta: sono mostrati tutti i giocatori del club"
                .takeIf { !c.isNull("ts") && !c.optBoolean("squad_ok") },
            "⚠ fut.gg non raggiungibile: prezzi mancanti".takeIf { c.optString("price_error").isNotEmpty() },
        ).joinToString("\n")
        clubRefreshButton.isEnabled = !pending
        val q = clubFilter.text.toString().trim().lowercase()
        val shown = cards.filter {
            clubCardLocked(it) == clubLocked
                && (q.isEmpty() || it.optString("name").lowercase().contains(q))
                && (clubPlace == 1) == it.optBoolean("in_squad")
        }.let { l ->
                when (clubSort) {
                    1 -> l.sortedWith(compareByDescending<JSONObject> { it.optInt("rating") }.thenByDescending { it.optLong("price") })
                    2 -> l.sortedBy { it.optString("name").lowercase() }
                    else -> l.sortedByDescending { it.optLong("price") }
                }
            }
        clubTotal.text = if (shown.isEmpty()) "" else "${shown.size} giocatori · " +
            (if (clubLocked) "valore netto " else "incasso netto ") + Api.coins(shown.sumOf { it.optLong("net") })
        // selezionate ma non piu' vendibili (lette di nuovo, gia' in Solo vendita): si tolgono
        val sellable = cards.filter { clubCanSell(it) }.map { it.optLong("def_id") }.toSet()
        clubSelected.retainAll(sellable)
        clubShown = shown
        clubSelBar.visibility = if (clubPlace == 1 || clubLocked || shown.none { clubCanSell(it) }) View.GONE else View.VISIBLE
        updateClubSelection()
        clubAdapter.submit(shown)
        val empty = shown.isEmpty() && !c.isNull("ts")
        clubEmpty.visibility = if (empty) View.VISIBLE else View.GONE
        clubEmpty.text = if (clubPlace == 1 && !c.optBoolean("squad_ok"))
            "Rosa non letta. Aprila una volta nella Web App, poi «Leggi dalla Web App»."
        else "Nessun giocatore in questa scheda."
    }

    private var clubShown = listOf<JSONObject>()

    private fun clubCanSell(o: JSONObject) =
        !clubCardLocked(o) && !o.optBoolean("selling") && !o.optBoolean("listed")

    private fun updateClubSelection() {
        val n = clubSelected.size
        clubSelTitle.text = if (n == 0) "Tieni premuta una carta per selezionarne più di una."
            else "$n ${if (n == 1) "carta selezionata" else "carte selezionate"} · tocca le altre per aggiungerle"
        clubSellSelButton.isEnabled = n > 0
        clubSellSelButton.text = if (n > 0) "Add List ($n)" else "Add List selezionati"
    }

    // la rosa attiva si vende solo scegliendo la carta una per una
    private fun clubSelectAll() {
        clubShown.filter { clubCanSell(it) && !it.optBoolean("in_squad") }.forEach { clubSelected.add(it.optLong("def_id")) }
        renderClub()
    }

    private fun sellClubSelected() {
        val ids = clubSelected.toList()
        if (ids.isEmpty()) return
        AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "Vendi ${ids.size} carte", ::px))
            .setMessage("Ogni carta entra in watchlist in Solo vendita (niente ricerca manuale), col minimo stimato: " +
                "lo script verifica che sia nel club e trasferibile, poi vende seguendo il rialzo, mai sotto il minimo.")
            .setNegativeButton("Annulla", null)
            .setPositiveButton("Add List") { _, _ ->
                background({ Api.clubSell(this, ids) }) { r ->
                    if (r.optBoolean("ok")) {
                        toast("${r.optInt("count")} carte in watchlist (Solo vendita): l'esito arriva nel registro")
                        clubSelected.clear(); renderClub()
                    } else toast(r.optString("error").ifEmpty { "Vendita non avviata" })
                }
            }
            .show()
    }

    /** Una riga del registro. color = 0 se non è una compravendita con giocatore. */
    private class LogLine(val header: String?, val time: String, val icon: String, val msg: String,
                          val alert: Boolean, val color: Int)

    /** Solo le righe visibili. Un unico testo con una barra per ogni compravendita, cambiando le date,
     *  misurava centinaia di righe insieme e bloccava l'app. */
    private inner class LogAdapter : RecyclerView.Adapter<LogAdapter.Holder>() {
        private var lines = emptyList<LogLine>()
        fun submit(next: List<LogLine>) {
            lines = next
            notifyDataSetChanged()
        }
        override fun getItemCount() = lines.size
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Holder {
            val box = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = RecyclerView.LayoutParams(-1, -2)
                setPadding(0, px(2), 0, px(2))
            }
            val head = TextView(this@MainActivity).apply {
                textSize = 11.5f
                setTextColor(getColor(R.color.muted))
                typeface = Typeface.DEFAULT_BOLD
                setPadding(0, px(8), 0, px(2))
            }
            val row = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            val bar = View(this@MainActivity).apply {
                layoutParams = LinearLayout.LayoutParams(px(3), px(16)).apply { marginEnd = px(6) }
            }
            val text = TextView(this@MainActivity).apply {
                textSize = 13f
                setLineSpacing(0f, 1.15f)
                layoutParams = LinearLayout.LayoutParams(0, -2, 1f)
            }
            row.addView(bar)
            row.addView(text)
            box.addView(head)
            box.addView(row)
            return Holder(box, head, bar, text)
        }
        override fun onBindViewHolder(h: Holder, position: Int) {
            val line = lines[position]
            if (line.header == null) h.head.visibility = View.GONE
            else {
                h.head.visibility = View.VISIBLE
                h.head.text = line.header
            }
            val sb = android.text.SpannableStringBuilder()
            sb.append(line.time).append("  ")
            sb.setSpan(ForegroundColorSpan(if (line.alert) WARN else getColor(R.color.muted)), 0, sb.length, 0)
            if (line.alert) sb.setSpan(StyleSpan(Typeface.BOLD), 0, sb.length, 0)
            sb.append(line.icon).append(" ")
            val at = sb.length
            sb.append(line.msg)
            val msgColor = when {
                line.color != 0 -> line.color
                line.alert -> WARN
                else -> getColor(R.color.fg)
            }
            sb.setSpan(ForegroundColorSpan(msgColor), at, sb.length, 0)
            h.text.text = sb
            if (line.color != 0) {
                h.bar.visibility = View.VISIBLE
                h.bar.setBackgroundColor(line.color)
            } else h.bar.visibility = View.INVISIBLE
        }
        inner class Holder(view: View, val head: TextView, val bar: View, val text: TextView) : RecyclerView.ViewHolder(view)
    }

    /** Lista virtuale: si disegnano solo le righe visibili. Ricostruire tutto il club sul thread
     *  dell'interfaccia (passando a Rosa, o anche solo aprendola) bloccava l'app. */
    private inner class ClubAdapter : RecyclerView.Adapter<ClubAdapter.Holder>() {
        private var items = emptyList<JSONObject>()
        fun submit(list: List<JSONObject>) {
            items = list
            notifyDataSetChanged()
        }
        override fun getItemCount() = items.size
        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int) = Holder(
            LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(px(10), px(8), px(10), px(8))
                layoutParams = RecyclerView.LayoutParams(-1, -2).apply { topMargin = px(6) }
            })
        override fun onBindViewHolder(h: Holder, position: Int) {
            val o = items[position]
            val id = o.optLong("def_id")
            val sellable = clubCanSell(o)
            h.row.setBackgroundResource(R.drawable.bg_card_deal)
            if (sellable && id in clubSelected) {
                val accent = getColor(R.color.accent_light)
                h.row.background = GradientDrawable().apply {
                    setColor(Color.argb(0x33, Color.red(accent), Color.green(accent), Color.blue(accent)))
                    cornerRadius = px(10).toFloat()
                    setStroke(px(2), accent)
                }
            }
            h.thumb.setImageResource(R.drawable.logo)
            loadThumb(id, h.thumb)
            val name = o.optString("name")
            val rating = if (o.isNull("rating")) "" else "  ${o.optInt("rating")}"
            val status = mapOf("estinta" to "estinta sul mercato", "premio" to "premio (SBC/obiettivo)")[o.optString("status")]
            val price = o.optLong("price")
            val head = name + rating
            val where = o.optString("where").takeIf { it.isNotEmpty() && it != "club" }
            val listPrice = o.optLong("list_price").takeIf { it > 0 }
            val place = buildString {
                when {
                    o.optBoolean("listed") -> append("  · 🏷️ in vendita" + (listPrice?.let { " ${Api.coins(it)}" } ?: ""))
                    o.optBoolean("selling") -> append("  · 💸 in vendita")
                }
                when {
                    o.optBoolean("in_squad") -> append("  · ⚽ in rosa")
                    !o.optBoolean("listed") && where != null -> append("  · 📥 $where")
                }
                if (o.optInt("n") > 1) append("  ×${o.optInt("n")}")
            }
            val buy = o.optLong("buy_price")
            val profit = if (o.isNull("profit")) null else o.optLong("profit")
            val buyLine = if (buy > 0) "\nacquisto ${Api.coins(buy)}" else ""
            val profitText = profit?.let { "  · ${if (it >= 0) "+" else "−"}${Api.coins(kotlin.math.abs(it))}" } ?: ""
            val body = head + place + (if (status != null) "  · $status" else "") + "\n" +
                (if (price > 0) "${Api.coins(price)} (${o.optString("price_src")}) · netto ${Api.coins(o.optLong("net"))}"
                else "prezzo non disponibile") + buyLine
            h.label.text = SpannableString(body + profitText).apply {
                setSpan(StyleSpan(Typeface.BOLD), 0, head.length, 0)
                if (profit != null) setSpan(ForegroundColorSpan(getColor(if (profit >= 0) R.color.ok else R.color.bad)),
                    body.length, body.length + profitText.length, 0)
            }
            h.badge.visibility = View.GONE
            h.sell.visibility = View.GONE
            when {
                clubCardLocked(o) -> {
                    h.badge.visibility = View.VISIBLE
                    h.badge.text = if (o.optBoolean("loan")) "🔒 in prestito" else "🔒 non scambiabile"
                    h.badge.alpha = .7f
                    h.badge.setTextColor(0xFFDBE6F3.toInt())
                }
                o.optBoolean("listed") -> {
                    h.badge.visibility = View.VISIBLE
                    h.badge.text = "🏷️ in vendita"
                    h.badge.alpha = 1f
                    h.badge.setTextColor(getColor(R.color.accent_light))
                }
                o.optBoolean("selling") -> {
                    h.badge.visibility = View.VISIBLE
                    h.badge.text = "💸 in vendita"
                    h.badge.alpha = 1f
                    h.badge.setTextColor(getColor(R.color.accent_light))
                }
                else -> h.sell.visibility = View.VISIBLE
            }
            h.sell.setOnClickListener { clubSellSheet(o) }
            h.row.setOnLongClickListener {
                if (clubPlace == 1 || !sellable) return@setOnLongClickListener false
                if (!clubSelected.remove(id)) clubSelected.add(id)
                updateClubSelection()
                val pos = h.bindingAdapterPosition
                if (pos != RecyclerView.NO_POSITION) notifyItemChanged(pos)
                true
            }
            h.row.setOnClickListener {
                val pos = h.bindingAdapterPosition
                if (pos == RecyclerView.NO_POSITION) return@setOnClickListener
                val card = items[pos]
                if (clubPlace != 1 && clubCanSell(card) && clubSelected.isNotEmpty()) {
                    val cid = card.optLong("def_id")
                    if (!clubSelected.remove(cid)) clubSelected.add(cid)
                    updateClubSelection()
                    notifyItemChanged(pos)
                } else clubPlayerMenu(h.row, card)
            }
        }
        inner class Holder(val row: LinearLayout) : RecyclerView.ViewHolder(row) {
            val thumb: ImageView
            val label: TextView
            val badge: TextView
            val sell: Button
            init {
                thumb = ImageView(this@MainActivity).apply {
                    setImageResource(R.drawable.logo)
                    scaleType = ImageView.ScaleType.FIT_CENTER
                }
                label = TextView(this@MainActivity).apply { textSize = 14f }
                badge = TextView(this@MainActivity).apply { textSize = 12f; visibility = View.GONE }
                sell = addListButton("Vendi") {}
                sell.visibility = View.GONE
                row.addView(thumb, LinearLayout.LayoutParams(px(54), px(72)).apply { marginEnd = px(10) })
                row.addView(label, LinearLayout.LayoutParams(0, -2, 1f))
                row.addView(badge)
                row.addView(sell, LinearLayout.LayoutParams(-2, -2).apply { marginStart = px(8) })
            }
        }
    }

    /** Giocatore del club: scheda (carta e caratteristiche) o valutazioni, come nella ricerca manuale.
     *  Per le valutazioni il server cerca prima la carta Futbin (nome e overall dall'ultima lettura). */
    private fun clubPlayerMenu(anchor: View, o: JSONObject) {
        val id = o.optLong("def_id")
        val name = o.optString("name")
        PopupMenu(this, anchor).apply {
            if (clubCanSell(o)) menu.add("💰 Vendi").setOnMenuItemClickListener { clubSellSheet(o); true }
            menu.add("🃏 Scheda giocatore").setOnMenuItemClickListener {
                CardDialog.show(this@MainActivity, id, name); true
            }
            menu.add("📊 Valutazioni").setOnMenuItemClickListener {
                showPlayerValuations(id, name, if (o.isNull("rating")) null else o.opt("rating")); true
            }
        }.show()
    }

    /** Vendi una carta del club (anche della rosa attiva): come le carte comprate da qui, ora al mercato o
     *  a partire da un valore. La carta entra in watchlist in Solo vendita; lo script verifica che sia nel club
     *  e trasferibile, poi la vende. */
    private fun clubSellSheet(o: JSONObject) {
        val name = o.optString("name").ifEmpty { "carta" }
        val price = o.optLong("price")
        val buy = o.optLong("buy_price")
        val info = mutableListOf<Pair<String, String>>()
        if (buy > 0) info += "Comprata" to Api.coins(buy)
        if (price > 0) info += "Mercato ora" to "${Api.coins(price)} (${o.optString("price_src")})"
        if (!o.isNull("profit")) info += "Se vendi ora" to signed(o.optLong("profit"))
        sellSheet("💰 Vendi $name", info,
            if (o.optBoolean("in_squad")) "⚠ È nella rosa attiva: venduta, esce dalla rosa." else null, listOf(
            SheetAction("⚡ Vendi ora", "Al mercato appena lo script la trova nel club, un gradino sotto l'inserzione più bassa",
                Color.rgb(0xEF, 0x44, 0x44)) { clubSell(o, 0, true) },
            SheetAction("🎯 Vendi a partire da un valore", "Minimo scelto da te: da lì segue il rialzo e vende quando finisce",
                getColor(R.color.accent)) { askClubSellFrom(o) },
            SheetAction("🤖 Vendita automatica da valutazione", "Minimo = prezzo stimato dalle vendite della settimana: " +
                "da lì segue il rialzo e vende da sola quando smette di salire",
                Color.rgb(0x16, 0xA3, 0x4A)) { clubSell(o, 0, false) },
            SheetAction("📊 Valutazioni", "Come nella ricerca manuale: prezzi della settimana, rivendita stimata, grafico",
                Color.rgb(0x47, 0x55, 0x69)) {
                showPlayerValuations(o.optLong("def_id"), o.optString("name"), if (o.isNull("rating")) null else o.opt("rating"))
            },
        ))
    }

    /** Valore minimo di vendita per una carta del club (proposto: il mercato di adesso). */
    private fun askClubSellFrom(o: JSONObject) {
        val buy = o.optLong("buy_price")
        val field = numberField("Prezzo minimo").apply {
            o.optLong("price").takeIf { it > 0 }?.let { setText(it.toString()) }
            textSize = 22f
            gravity = Gravity.CENTER
        }
        AppDialog.wireIme(field)
        val hint = TextView(this).apply { textSize = 13f; alpha = .8f; gravity = Gravity.CENTER }
        fun refreshHint() {
            val v = field.text.toString().toLongOrNull() ?: 0
            hint.text = if (v <= 0) "Inserisci il prezzo minimo" else if (buy > 0)
                "Netto tassa EA ${Api.coins(v * 95 / 100)} · profitto ${signed(v * 95 / 100 - buy)}"
            else "Netto tassa EA ${Api.coins(v * 95 / 100)}"
        }
        field.addTextChangedListener(object : android.text.TextWatcher {
            override fun afterTextChanged(s: android.text.Editable?) = refreshHint()
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, d: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, d: Int) {}
        })
        refreshHint()
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(20), px(6), px(20), px(4))
            addView(field)
            addView(hint)
        }
        val dlg = AlertDialog.Builder(this)
            .setCustomTitle(AppDialog.titleView(this, "🎯 ${o.optString("name")} da un valore", ::px))
            .setView(box)
            .setPositiveButton("Vendi", null)
            .setNegativeButton("Indietro", null)
            .show()
        AppDialog.enableIme(dlg)
        dlg.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            val price = field.text.toString().toLongOrNull()
            if (price == null || price < 150) { toast("Inserisci un prezzo (almeno 150)"); return@setOnClickListener }
            clubSell(o, price, false)
            dlg.dismiss()
        }
    }

    /** Dal club: Solo vendita diretta in watchlist, senza creare una ricerca manuale. */
    private fun clubSell(o: JSONObject, price: Long, now: Boolean) {
        val name = o.optString("name").ifEmpty { "carta" }
        background({ Api.clubSellOne(this, o.optLong("def_id"), price, now) }) { r ->
            if (r.optBoolean("ok")) {
                toast(when {
                    now -> "$name: in vendita al mercato appena lo script la trova"
                    price > 0 -> "$name: in vendita da ${Api.coins(r.optLong("sell_price"))}, segue il rialzo"
                    else -> "$name: vendita automatica da ${Api.coins(r.optLong("sell_price"))} (valutazione), segue il rialzo"
                })
                renderClub()
            } else toast(r.optString("error").ifEmpty { "Vendita non avviata" })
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

    private val thumbPool = java.util.concurrent.Executors.newFixedThreadPool(3)

    /** Immagine della carta (la stessa della scheda) nella riga; se manca resta il logo.
     *  Il tag evita di applicare la carta sbagliata quando la riga viene riusata. */
    private fun loadThumb(id: Long, view: ImageView) {
        view.tag = id
        thumbs[id]?.let { view.setImageBitmap(it); return }
        if (thumbs.containsKey(id)) return
        thumbs[id] = null
        thumbPool.execute {
            val bmp = try {
                Api.bytes(this, "/api/card/$id/image").let { BitmapFactory.decodeByteArray(it, 0, it.size) }
            } catch (e: Exception) { null }
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                if (bmp != null) thumbs[id] = bmp else thumbs.remove(id)
                if (view.tag == id && bmp != null) view.setImageBitmap(bmp)
                else if (bmp != null && ::clubList.isInitialized) refreshVisibleThumb(id)
            }
        }
    }

    private fun refreshVisibleThumb(id: Long) {
        val lm = clubList.layoutManager as? LinearLayoutManager ?: return
        val first = lm.findFirstVisibleItemPosition()
        val last = lm.findLastVisibleItemPosition()
        if (first == RecyclerView.NO_POSITION) return
        for (i in first..last) if (i < clubShown.size && clubShown[i].optLong("def_id") == id) clubAdapter.notifyItemChanged(i)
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
    /** Ex "Avvia": occhiali sopra la scritta "Add List", mette in watchlist / in coda. */
    private fun addListButton(t: String = "Add List", onClick: () -> Unit) = button(t, onClick).apply { addListIcon() }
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

    /** Icona ⓘ: apre un popup con il testo di [text], una voce per riga (separatore " · " del server). */
    private fun infoButton(title: String, text: () -> String) = TextView(this).apply {
        this.text = "ⓘ"
        textSize = 22f
        setTextColor(getColor(R.color.accent_light))
        gravity = Gravity.CENTER
        minWidth = px(44); minHeight = px(44)
        contentDescription = title
        setOnClickListener {
            val items = text().split(" · ").map { it.trim() }.filter { it.isNotEmpty() }
            if (items.isEmpty()) return@setOnClickListener
            val list = LinearLayout(this@MainActivity).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(px(18), px(6), px(18), px(6))
                items.forEach { item ->
                    addView(TextView(this@MainActivity).apply {
                        this.text = "• $item"
                        setPadding(0, px(5), 0, px(5))
                    })
                }
            }
            val scroll = AppDialog.CapScroll(this@MainActivity).apply { addView(list) }
            val dialog = AlertDialog.Builder(this@MainActivity)
                .setCustomTitle(AppDialog.titleView(this@MainActivity, title, ::px))
                .setView(scroll)
                .setPositiveButton("Chiudi", null)
                .show()
            AppDialog.fitBelowHeader(this@MainActivity, dialog, scroll)
        }
    }

    /** Testo con l'icona ⓘ a destra, sulla stessa riga. */
    private fun textWithInfo(text: TextView, info: View) = LinearLayout(this).apply {
        orientation = LinearLayout.HORIZONTAL
        gravity = Gravity.CENTER_VERTICAL
        addView(text, LinearLayout.LayoutParams(0, -2, 1f))
        addView(info, LinearLayout.LayoutParams(-2, -2))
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
    /** Scelta da elenco: di default il valore salvato è la posizione (es. giorno, 0 = lunedì). */
    val choices: List<String>? = null,
    /** Se presente, Spinner salva/carica queste stringhe invece dell'indice (es. liquid/movers). */
    val choiceValues: List<String>? = null,
)

private val WEEK_DAYS = listOf("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")

/** Stesso ordine e stessi limiti della dashboard (server/static/index.html, "Parametri di trading"). */
/** Gruppi delle impostazioni di trading, nello stesso ordine dei riquadri della dashboard. */
val TRADE_GROUPS = listOf(
    // a coppie (% e intervallo sulla stessa riga): l'avviso sta sul secondo campo, che chiude la riga
    "Prezzi e timer della fase acquisto" to listOf("site_prices", "snipe_scan_enabled", "site_spread_max_pct",
        "price_check_every_min", "price_near_pct", "price_near_every_min", "webapp_near_pct", "webapp_near_every_min",
        "snipe_near_pct", "buy_search_every_sec"),
    "Web App: limiti e controlli" to listOf("search_delay_sec", "max_searches_per_hour",
        "price_sell_check_every_min", "executing_timeout_sec", "webapp_restart_auto"),
    "Approvazioni e notifiche" to listOf("proposal_ttl_sec", "sell_proposal_ttl_sec", "notify_repeat_hours"),
    "Budget" to listOf("max_coins_per_buy", "max_buy_linked", "daily_spend_limit", "reserve_pct"),
    "Vendita" to listOf("stop_loss_pct"),
    "Ricerca candidati (Futbin)" to listOf("scan_auto_every_min", "scan_top", "scan_extend_max", "scan_scout_mode",
        "scan_roi_band1_max", "scan_roi_band1_pct", "scan_roi_band2_max", "scan_roi_band2_pct",
        "min_trade_profit", "scan_roi_band3_pct",
        "scan_buy_pct", "scan_sell_pct", "scan_max_drop_7d"),
    "Stabilità, target e Bloccata" to listOf("entry_min_history_h", "entry_trend_window_h", "entry_max_drop_pct",
        "price_drift_pct_day", "drift_hold_hours", "wl_calendar", "auto_retarget", "rise_stop_pct",
        "blocked_autoremove", "blocked_remove_pct"),
    "Ciclo settimanale" to listOf("cycle_buy_day", "cycle_buy_hour", "cycle_buy_hours", "cycle_sell_day",
        "cycle_sell_hour", "cycle_sell_hours", "cycle_rise_pct", "cycle_min_profit"),
    "Rimbalzo" to listOf("dip_pct", "dip_min_profit", "dip_min_sph", "dip_max_drop_pct", "dip_lookback_h",
        "dip_near_pct", "dip_slots", "dip_max_open"),
    "Storico e conservazione dati" to listOf("hist_enabled", "hist_every_h", "hist_max_cards", "opplog_days",
        "prices_retention_days", "log_retention_days", "hist_retention_days"),
)

val TRADE_SETTINGS = listOf(
    TradeSetting("stop_loss_pct", "Stop loss (%)", 0.0, 50.0, decimals = true,
        hint = "Carta comprata e non ancora in vendita: se il mercato (Web App) scende sotto il prezzo " +
            "d'acquisto di questa percentuale si vende comunque al BIN reale (0 = spento)."),
    TradeSetting("reserve_pct", "Riserva crediti (%)", 0.0, 100.0),
    TradeSetting("min_trade_profit", "Profitto minimo"),
    TradeSetting("scan_roi_band1_pct", "Rendimento fascia 1 (%)", 0.5, 100.0, decimals = true),
    TradeSetting("scan_roi_band1_max", "Fascia 1 fino a", 1000.0, 15_000_000.0),
    TradeSetting("scan_roi_band2_pct", "Rendimento fascia 2 (%)", 0.5, 100.0, decimals = true),
    TradeSetting("scan_roi_band2_max", "Fascia 2 fino a", 1000.0, 15_000_000.0),
    TradeSetting("scan_roi_band3_pct", "Rendimento fascia 3 (%)", 0.5, 100.0, decimals = true,
        hint = "Una carta è nei parametri con almeno il profitto minimo e il rendimento netto (tassa EA 5% " +
            "inclusa, profitto ÷ acquisto) della fascia del suo prezzo d'acquisto. Fascia 3: oltre la fascia 2."),
    TradeSetting("max_coins_per_buy", "Max singolo acquisto",
        hint = "Nessuna proposta e nessuna carta della ricerca sopra questa cifra (0 = solo il max totale)."),
    TradeSetting("max_buy_linked", "Max singolo acquisto = max totale", isSwitch = true,
        hint = "Il limite per carta diventa crediti − riserva − in corso e la cifra sopra non conta."),
    TradeSetting("daily_spend_limit", "Limite spesa giornaliero"),
    TradeSetting("search_delay_sec", "Pausa tra ricerche (s)", 3.0),
    TradeSetting("max_searches_per_hour", "Max ricerche / ora", 10.0),
    TradeSetting("price_check_every_min", "Lontano (oltre timer 1): siti ogni (min)", 1.0, 1440.0,
        hint = "Fase acquisto, mercato oltre la % del timer 1 sopra il max acquisto: solo siti, a questo ritmo."),
    TradeSetting("price_sell_check_every_min", "Prezzo giocatori in vendita ogni (min)", 1.0, 1440.0,
        hint = "Carte possedute o in vendita: la Web App cerca il BIN reale (vendita, stop loss, trailing). " +
            "Con la scheda chiusa trailing e stop non avanzano. 1 min × molte carte compete col tetto ricerche/ora."),
    TradeSetting("webapp_restart_auto", "Riavvio automatico Web App", isSwitch = true,
        hint = "Acceso: la Web App si ricarica da sola (con login se serve) ogni tanti minuti quanto il più " +
            "lungo dei timer prezzo acquisto/vendita (minimo 15), quando non sta eseguendo un comando."),
    TradeSetting("price_near_pct", "Timer 1: entro (% sopra max)", 0.0, 100.0),
    TradeSetting("price_near_every_min", "Timer 1: siti ogni (min)", 1.0, 1440.0,
        hint = "Entro questa % sopra il max acquisto (fino al timer 2) prezzo dai siti più spesso. Default 50% / 5 min."),
    TradeSetting("webapp_near_pct", "Timer 2: entro (% sopra max)", 0.0, 100.0),
    TradeSetting("webapp_near_every_min", "Timer 2: Web App ogni (min)", 1.0, 1440.0,
        hint = "Entro questa % anche la Web App controlla il BIN reale (2-3 ricerche a controllo): basta una fonte " +
            "al max per il trigger. Default 5% / 3 min."),
    TradeSetting("buy_search_every_sec", "Timer 3: ricerca ogni (s)", 15.0, 3600.0,
        hint = "Trigger scattato (entro la % del timer 3): la Web App cerca le inserzioni al max acquisto ogni tanti " +
            "secondi per giocatore (±25% casuale), dentro il tetto ricerche/ora. Default 0% / 45 s."),
    TradeSetting("scan_auto_every_min", "Ricerca candidati ogni (minuti, 0 = a mano)", 0.0, 4320.0,
        hint = "Minimo 6 minuti, massimo 4320 (3 giorni)"),
    TradeSetting("scan_top", "Ricerca candidati: carte da analizzare", 1.0, 300.0),
    TradeSetting("scan_extend_max", "Ricerca candidati: estensione fino a (x)", 1.0, 10.0,
        hint = "Nessuna carta nuova nei parametri: riparte subito sulle carte successive (2x, 3x…) senza " +
            "rianalizzare le prime, fino a questo multiplo. Il ciclo dopo riparte da 1x. 1 = niente estensione"),
    TradeSetting("scan_scout_mode", "Scout candidati",
        choices = listOf(
            "Popular Futbin",
            "Trending fut.gg (pageviews)",
            "Momentum fut.gg (24h)",
            "Liquide Futbin (prezzo aggiornato)",
            "Picchi Futbin (trend)",
        ),
        choiceValues = listOf("popular", "trending", "momentum", "liquid", "movers"),
        hint = "Da dove prendere le candidate. Popular/Trending = interesse siti (non vendite/ora). " +
            "Momentum = prezzo in movimento. Poi si filtrano con le vendite reali."),
    TradeSetting("scan_buy_pct", "Ricerca: percentile acquisto", 1.0, 50.0),
    TradeSetting("scan_sell_pct", "Ricerca: percentile vendita", 50.0, 99.0),
    TradeSetting("scan_max_drop_7d", "Ricerca: calo max 7 giorni (%)", 0.0, 100.0),
    TradeSetting("entry_min_history_h", "Stabilità: storico minimo (ore)", 1.0, 168.0),
    TradeSetting("entry_trend_window_h", "Stabilità: finestra trend (ore)", 1.0, 168.0),
    TradeSetting("entry_max_drop_pct", "Stabilità: calo massimo (%)", 0.0, 25.0, decimals = true,
        hint = "Classico, ciclo e rimbalzo comprano solo dopo lo storico minimo e con un prezzo stabile o in crescita."),
    TradeSetting("site_spread_max_pct", "Siti: differenza max (%)", 1.0, 100.0,
        hint = "Se i siti differiscono più di così il prezzo resta segnato come incerto."),
    TradeSetting("proposal_ttl_sec", "Validità proposta acquisto (s)", 10.0),
    TradeSetting("sell_proposal_ttl_sec", "Validità proposta vendita (s)", 60.0),
    TradeSetting("price_drift_pct_day", "Calo atteso prezzi (%/giorno)", 0.0, 20.0),
    TradeSetting("drift_hold_hours", "Ore tra acquisto e vendita", 1.0, 168.0),
    TradeSetting("rise_stop_pct", "Stop acquisto se il prezzo sale (%, 0 = mai)", 0.0, 100.0),
    TradeSetting("blocked_remove_pct", "Bloccata: rimuovi se il mercato supera la vendita di (%)", 0.0, 100.0,
        hint = "Con la pulizia automatica accesa le carte in Bloccata col mercato oltre la vendita stimata " +
            "più questo margine escono da sole dalla watchlist. Mai quelle possedute, in vendita o con proposte."),
    TradeSetting("cycle_buy_day", "Ciclo: acquisto dal giorno", 0.0, 6.0, choices = WEEK_DAYS),
    TradeSetting("cycle_buy_hour", "Ciclo: acquisto dalle ore", 0.0, 23.0),
    TradeSetting("cycle_buy_hours", "Ciclo: acquisto per ore", 1.0, 72.0),
    TradeSetting("cycle_sell_day", "Ciclo: vendita dal giorno", 0.0, 6.0, choices = WEEK_DAYS),
    TradeSetting("cycle_sell_hour", "Ciclo: vendita dalle ore", 0.0, 23.0),
    TradeSetting("cycle_sell_hours", "Ciclo: vendita per ore", 1.0, 72.0,
        hint = "Ciclo settimanale: nell'ultima ora della finestra di vendita si vende al prezzo del momento, se in utile."),
    TradeSetting("cycle_rise_pct", "Ciclo: rialzo atteso senza storico (%)", 0.5, 50.0, decimals = true),
    TradeSetting("cycle_min_profit", "Ciclo: profitto minimo netto",
        hint = "Rialzo usato finché lo storico della carta (2 settimane) o del gruppo (5 campioni) non basta."),
    TradeSetting("dip_pct", "Rimbalzo: calo sotto la mediana (%)", 5.0, 25.0, decimals = true,
        hint = "Ribasso sotto la mediana delle vendite. Sotto circa il 7% la tassa del 5% si mangia 1.200 di profitto."),
    TradeSetting("dip_min_profit", "Rimbalzo: profitto minimo", 0.0, 100_000.0,
        hint = "Profitto netto minimo del rimbalzo, tassa EA inclusa. È separato dal profitto minimo della ricerca."),
    TradeSetting("dip_min_sph", "Rimbalzo: vendite/ora minime", 0.0, 500.0, decimals = true),
    TradeSetting("dip_max_drop_pct", "Rimbalzo: calo già in corso, stop (%)", 0.0, 50.0, decimals = true,
        hint = "Se il prezzo è già sceso così tanto nelle ore di riferimento, non si compra."),
    TradeSetting("dip_lookback_h", "Rimbalzo: ore della mediana", 1.0, 168.0),
    TradeSetting("dip_near_pct", "Rimbalzo: cerca entro % sopra il buy", 0.0, 15.0, decimals = true,
        hint = "La Web App cerca solo quando il prezzo è già qui, non mentre la carta sta sulla mediana."),
    TradeSetting("dip_slots", "Rimbalzo: carte in watchlist", 1.0, 30.0),
    TradeSetting("dip_max_open", "Rimbalzo: posizioni aperte", 1.0, 5.0,
        hint = "Acquisti aperti insieme. Con il budget attuale uno è il massimo utile."),
    TradeSetting("hist_every_h", "Storico: ogni carta ogni (ore)", 1.0, 72.0),
    TradeSetting("hist_max_cards", "Storico: carte seguite al massimo", 0.0, 500.0),
    TradeSetting("opplog_days", "Registro occasioni: giorni conservati", 7.0, 3650.0),
    TradeSetting("prices_retention_days", "Prezzi locali: giorni conservati (0 = tutto)", 0.0, 3650.0),
    TradeSetting("log_retention_days", "Registro testuale: giorni conservati (0 = tutto)", 0.0, 3650.0),
    TradeSetting("hist_retention_days", "Storico Futbin: giorni conservati (0 = tutto)", 0.0, 3650.0),
    TradeSetting("executing_timeout_sec", "Comando senza esito: timeout (s)", 120.0, 86400.0,
        hint = "Dopo questo tempo il comando diventa incerto e non blocca più il budget."),
    TradeSetting("notify_repeat_hours", "Non ripetere notifiche stesso giocatore (ore, 0 = mai)", 0.0, 720.0,
        hint = "Avviso o proposta per un giocatore già notificato: per queste ore niente nuova notifica, " +
            "salvo prezzo migliore. Resta comunque nell'elenco proposte e nel registro."),
    TradeSetting("site_prices", "Prezzi watchlist dai siti (Futbin, fut.gg, EasySBC)", isSwitch = true,
        hint = "Acceso: siti per la fase acquisto; sulle carte da vendere il prezzo lo prende la Web App. " +
            "Spento: tutto dalle ricerche EA (più ricerche)."),
    TradeSetting("snipe_scan_enabled", "Ricerca occasioni (timer 3)", isSwitch = true),
    TradeSetting("snipe_near_pct", "Timer 3 trigger: entro (% sopra max)", 0.0, 100.0),
    TradeSetting("wl_calendar", "Calendario Weekend League", isSwitch = true),
    TradeSetting("auto_retarget", "Adegua target al mercato (solo al ribasso)", isSwitch = true),
    TradeSetting("blocked_autoremove", "Bloccata: pulizia automatica (mercato oltre la vendita stimata)", isSwitch = true),
    TradeSetting("hist_enabled", "Storico prezzi orario (Futbin, per il ciclo settimanale)", isSwitch = true),
)