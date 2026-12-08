package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.text.InputType
import android.view.View
import android.widget.ArrayAdapter
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Spinner
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import org.json.JSONObject

/** Scheda popup con tutta la regola di trading di un giocatore (come nella dashboard). */
object RuleDialog {
    private val DURATIONS = listOf(3600 to "1 ora", 10800 to "3 ore", 21600 to "6 ore",
        43200 to "12 ore", 86400 to "1 giorno", 259200 to "3 giorni")
    private val AUTO = listOf(-1 to "Come impostazione globale", 1 to "Sì, senza conferma", 0 to "No, chiedi sempre")
    private val SIM = listOf(-1 to "Come impostazione globale (classico o ciclo)", 0 to "No, compra davvero",
        1 to "Sì, solo notifiche (nessun acquisto)")
    private val CYCLE = listOf(-1 to "Come impostazione globale", 1 to "Sì, compra mer–gio e vende sab", 0 to "No")
    // bit 1 = orario Futbin, bit 2 = orario carta (come rules.auto_timing del server)
    private val TIMING = listOf(-1 to "Come impostazione globale", 0 to "Nessuno: a qualsiasi ora",
        1 to "Futbin (fascia mercato)", 2 to "Carta (sue vendite)", 3 to "Futbin o carta")

    fun show(a: Activity, player: JSONObject) {
        val rule = player.optJSONObject("rule")
        if (rule == null) {
            Toast.makeText(a, "Il server non invia la regola: aggiornalo dalla dashboard", Toast.LENGTH_LONG).show()
            return
        }
        val dp = a.resources.displayMetrics.density
        val px = { v: Int -> (v * dp).toInt() }
        val pid = player.optLong("id")
        val content = LinearLayout(a).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(18), px(4), px(18), px(6))
        }
        fun label(t: String) = TextView(a).apply {
            text = t; textSize = 13f; alpha = .75f
            setPadding(0, px(10), 0, 0)
        }
        fun number(key: String, hint: String) = EditText(a).apply {
            inputType = InputType.TYPE_CLASS_NUMBER
            this.hint = hint
            setText(rule.optInt(key).toString())
            AppDialog.wireIme(this)
        }
        fun choice(options: List<Pair<Int, String>>, current: Int) = Spinner(a).apply {
            adapter = ArrayAdapter(a, android.R.layout.simple_spinner_dropdown_item, options.map { it.second })
            val i = options.indexOfFirst { it.first == current }
            setSelection(if (i >= 0) i else 0)
        }

        val enabled = Switch(a).apply {
            text = "Regola attiva (cerca e propone acquisti)"
            isChecked = rule.optInt("enabled") == 1
        }
        // server 1.9.17+: simulazione globale separata per classico e ciclo, la carta puo' seguirla o forzarla
        val simGlobal = Poller.last?.optJSONObject("settings")?.has("sim_classic") == true
        val simulate = Switch(a).apply {
            text = "🧪 Simulazione (solo notifiche, non compra)"
            isChecked = rule.optInt("simulate") == 1
            visibility = if (simGlobal) View.GONE else View.VISIBLE
        }
        val simLabel = label("🧪 Simulazione (solo notifiche, non compra)").apply {
            visibility = if (simGlobal) View.VISIBLE else View.GONE
        }
        val simChoice = choice(SIM, rule.optInt("simulate", -1)).apply { visibility = simLabel.visibility }
        // ciclo settimanale: compra solo nella finestra mer–gio, vende il sabato; i target li fissa il server
        val cycleLabel = label("📅 Ciclo settimanale (compra mer–gio, vende sab)").apply {
            visibility = if (rule.has("cycle")) View.VISIBLE else View.GONE  // server vecchio: non lo conosce
        }
        val cycle = choice(CYCLE, rule.optInt("cycle", -1)).apply { visibility = cycleLabel.visibility }
        val cycleHint = TextView(a).apply {
            text = "Compra solo nella finestra di acquisto del ciclo e vende in quella di vendita. Max acquisto e " +
                "vendita li fissa il ciclo dal mercato e dal rialzo storico; niente calo atteso né stop per rialzo. " +
                "Finestre e rialzo: Impostazioni → Parametri di trading."
            textSize = 12f; alpha = .7f
            visibility = cycle.visibility
        }
        val maxBuy = number("max_buy", "0")
        val sellPrice = number("sell_price", "0 = automatico")
        val minProfit = number("min_profit", "0")
        val maxHolding = number("max_holding", "1")
        val duration = choice(DURATIONS, rule.optInt("list_duration", 3600))
        val autoBuy = choice(AUTO, rule.optInt("auto_buy", -1))
        val autoSell = choice(AUTO, rule.optInt("auto_sell", -1))
        val timing = choice(TIMING, rule.optInt("auto_timing", -1))
        val sellHint = TextView(a).apply { textSize = 12f; alpha = .7f }
        fun updateSellHint() {
            sellHint.text = if ((sellPrice.text.toString().toIntOrNull() ?: 0) == 0)
                "Automatico: ora ${Api.coins(player.opt("target_sell"))}" else ""
            sellHint.visibility = if (sellHint.text.isEmpty()) View.GONE else View.VISIBLE
        }
        sellPrice.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, af: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) = updateSellHint()
        })
        updateSellHint()

        content.addView(enabled)
        content.addView(simulate)
        content.addView(simLabel)
        content.addView(simChoice)
        content.addView(cycleLabel)
        content.addView(cycle)
        content.addView(cycleHint)
        content.addView(label("Prezzo max acquisto (BIN)")); content.addView(maxBuy)
        content.addView(label("Prezzo vendita (0 = automatico)")); content.addView(sellPrice); content.addView(sellHint)
        content.addView(label("Profitto minimo netto")); content.addView(minProfit)
        content.addView(label("Max carte possedute")); content.addView(maxHolding)
        content.addView(label("Durata inserzione")); content.addView(duration)
        content.addView(label("Auto compra")); content.addView(autoBuy)
        content.addView(label("Auto vendi")); content.addView(autoSell)
        content.addView(label("Orario auto")); content.addView(timing)
        content.addView(TextView(a).apply {
            text = "Con un orario l'auto compra/vende da solo solo ±1h dall'ora consigliata; fuori orario arriva " +
                "la proposta da approvare. \"Nessuno\" = auto a qualsiasi ora." +
                MainActivity.timingWindows(player).let { if (it.isEmpty()) "" else "\nOra: $it" }
            textSize = 12f; alpha = .7f
        })

        val scroll = AppDialog.CapScroll(a).apply { addView(content) }
        val dialog = AlertDialog.Builder(a)
            .setCustomTitle(AppDialog.titleView(a, "Regola · ${player.optString("name")}", px))
            .setView(scroll)
            .setPositiveButton("Salva", null)
            .setNegativeButton("Annulla", null)
            .show()
        AppDialog.fitBelowHeader(a, dialog, scroll)
        // "Salva" chiude solo se i valori sono validi e il server ha risposto
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener { btn ->
            val body = JSONObject()
                .put("enabled", if (enabled.isChecked) 1 else 0)
                .put("simulate", if (simGlobal) SIM[simChoice.selectedItemPosition.coerceAtLeast(0)].first
                    else if (simulate.isChecked) 1 else 0)
            if (rule.has("cycle")) {
                val v = CYCLE[cycle.selectedItemPosition.coerceAtLeast(0)].first
                // server senza ciclo globale: -1 diventerebbe "sì", meglio "no"
                val global = Poller.last?.optJSONObject("settings")?.has("cycle_enabled") == true
                body.put("cycle", if (v < 0 && !global) 0 else v)
            }
            body.put("list_duration", DURATIONS[duration.selectedItemPosition.coerceAtLeast(0)].first)
                .put("auto_buy", AUTO[autoBuy.selectedItemPosition.coerceAtLeast(0)].first)
                .put("auto_sell", AUTO[autoSell.selectedItemPosition.coerceAtLeast(0)].first)
                .put("auto_timing", TIMING[timing.selectedItemPosition.coerceAtLeast(0)].first)
            for ((key, field) in listOf("max_buy" to maxBuy, "sell_price" to sellPrice,
                    "min_profit" to minProfit, "max_holding" to maxHolding)) {
                val v = field.text.toString().trim().ifEmpty { "0" }.toIntOrNull()
                if (v == null || v < 0) {
                    field.error = "Valore non valido"; field.requestFocus(); return@setOnClickListener
                }
                body.put(key, v)
            }
            btn.isEnabled = false
            Thread {
                val err = try {
                    Api.saveRule(a, pid, body).optString("error")
                } catch (e: Exception) { e.message ?: e.javaClass.simpleName }
                a.runOnUiThread {
                    btn.isEnabled = true
                    if (err.isNullOrEmpty()) {
                        Toast.makeText(a, "Regola salvata", Toast.LENGTH_SHORT).show()
                        dialog.dismiss()
                    } else Toast.makeText(a, "❌ $err", Toast.LENGTH_LONG).show()
                }
            }.start()
        }
    }
}
