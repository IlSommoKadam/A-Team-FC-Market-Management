package it.ateam.fcmarket

import android.content.Context
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.text.NumberFormat
import java.util.Locale

/** Chiamate HTTP verso il server Windows (stessa rete o VPN). */
object Api {
    private const val PREFS = "fcmarket"

    fun server(ctx: Context): String =
        ctx.getSharedPreferences(PREFS, 0).getString("server", "")!!.trimEnd('/')

    fun token(ctx: Context): String = ctx.getSharedPreferences(PREFS, 0).getString("token", "")!!

    fun save(ctx: Context, server: String, token: String) {
        ctx.getSharedPreferences(PREFS, 0).edit()
            .putString("server", server.trim().trimEnd('/'))
            .putString("token", token.trim())
            .apply()
    }

    fun request(ctx: Context, method: String, path: String, body: JSONObject? = null, timeoutMs: Int = 15000): JSONObject {
        val base = server(ctx)
        require(base.isNotEmpty()) { "Indirizzo server non impostato" }
        val conn = URL(base + path).openConnection() as HttpURLConnection
        conn.requestMethod = method
        conn.connectTimeout = 8000
        conn.readTimeout = timeoutMs
        conn.setRequestProperty("X-Token", token(ctx))
        conn.setRequestProperty("Content-Type", "application/json")
        if (body != null) {
            conn.doOutput = true
            conn.outputStream.use { it.write(body.toString().toByteArray()) }
        }
        val code = conn.responseCode
        val stream = if (code < 400) conn.inputStream else conn.errorStream
        val text = stream?.bufferedReader()?.use { it.readText() } ?: "{}"
        conn.disconnect()
        if (code == 401) throw IllegalStateException("Token non valido")
        return JSONObject(text)
    }

    /** Byte grezzi (immagine della carta salvata dal server). */
    fun bytes(ctx: Context, path: String): ByteArray {
        val conn = URL(server(ctx) + path).openConnection() as HttpURLConnection
        conn.connectTimeout = 8000
        conn.readTimeout = 30000
        conn.setRequestProperty("X-Token", token(ctx))
        try {
            if (conn.responseCode != 200) throw IllegalStateException("immagine non disponibile (HTTP ${conn.responseCode})")
            return conn.inputStream.use { it.readBytes() }
        } finally {
            conn.disconnect()
        }
    }

    /** Scheda del giocatore: il server la scarica da fut.gg la prima volta (può volerci qualche secondo). */
    fun card(ctx: Context, playerId: Long, refresh: Boolean = false): JSONObject =
        request(ctx, "GET", "/api/card/$playerId" + if (refresh) "?refresh=1" else "", timeoutMs = 60000)

    /** Andamento prezzi e target proposti (proposta, regola o ricerca occasioni) per la scheda.
     *  Se manca lo storico Web App il server lo scarica da Futbin (può richiedere qualche secondo). */
    fun market(ctx: Context, playerId: Long): JSONObject =
        request(ctx, "GET", "/api/card/$playerId/market", timeoutMs = 60000)

    fun approve(ctx: Context, id: Long, sellPrice: Int? = null): JSONObject {
        val body = JSONObject()
        if (sellPrice != null) body.put("sell_price", sellPrice)
        return request(ctx, "POST", "/api/proposals/$id/approve", body)
    }

    fun reject(ctx: Context, id: Long): JSONObject = request(ctx, "POST", "/api/proposals/$id/reject", JSONObject())

    fun setMonitor(ctx: Context, on: Boolean): JSONObject =
        request(ctx, "PUT", "/api/settings", JSONObject().put("monitor_enabled", on))

    fun setSetting(ctx: Context, key: String, on: Boolean): JSONObject =
        request(ctx, "PUT", "/api/settings", JSONObject().put(key, on))

    /** Salva solo le impostazioni passate (le altre restano come sono sul server). */
    fun saveSettings(ctx: Context, values: JSONObject): JSONObject =
        request(ctx, "PUT", "/api/settings", values)

    /** Modifica parziale della regola di un giocatore: i campi assenti restano come sono. */
    fun saveRule(ctx: Context, playerId: Long, fields: JSONObject): JSONObject =
        request(ctx, "PUT", "/api/rules/$playerId", fields)

    /** Toglie dalla watchlist; lo storico prezzi resta sul server. */
    fun removePlayer(ctx: Context, playerId: Long): JSONObject =
        request(ctx, "DELETE", "/api/players/$playerId")

    fun startScan(ctx: Context): JSONObject = request(ctx, "POST", "/api/scan", JSONObject())

    fun cancelScan(ctx: Context): JSONObject = request(ctx, "POST", "/api/scan/cancel", JSONObject())

    /** Fa cercare al server la sua nuova versione su Mega; se c'è, il server si aggiorna da solo. */
    fun checkServerUpdate(ctx: Context): JSONObject = request(ctx, "POST", "/api/update/check", JSONObject())

    fun serverUpdate(ctx: Context): JSONObject = request(ctx, "GET", "/api/update")

    fun follow(ctx: Context, futbinId: Long, searchId: Long? = null): JSONObject =
        request(ctx, "POST",
            if (searchId != null) "/api/searches/$searchId/follow/$futbinId"
            else "/api/scan/follow/$futbinId",
            JSONObject(), timeoutMs = 45000)

    fun scanEaId(ctx: Context, futbinId: Long, searchId: Long? = null): JSONObject =
        request(ctx, "GET",
            if (searchId != null) "/api/searches/$searchId/ea/$futbinId"
            else "/api/scan/ea/$futbinId",
            timeoutMs = 45000)

    fun searchOptions(ctx: Context, refresh: Boolean = false): JSONObject =
        request(ctx, "GET", "/api/searches/options" + if (refresh) "?refresh=1" else "", timeoutMs = 60000)

    fun playerDb(ctx: Context, q: String): JSONObject =
        request(ctx, "GET", "/api/playerdb?q=" + java.net.URLEncoder.encode(q, "UTF-8"))

    /** Autocomplete nome per le ricerche specifiche (Futbin, con fallback playerdb sul server). */
    fun searchSuggest(ctx: Context, q: String): JSONObject =
        request(ctx, "GET", "/api/searches/suggest?q=" + java.net.URLEncoder.encode(q, "UTF-8"),
            timeoutMs = 15000)

    /** Prezzo attuale e ultima settimana (min/max) di una carta Futbin, con scheda (immagine, playstyle),
     *  prezzi di compravendita stimati e filtri da precompilare. */
    fun playerPriceWeek(ctx: Context, futbinId: Long, slug: String, name: String = "", revision: String = ""): JSONObject {
        val enc = { v: String -> java.net.URLEncoder.encode(v, "UTF-8") }
        return request(ctx, "GET", "/api/searches/price/$futbinId?slug=${enc(slug.ifEmpty { "x" })}" +
            "&name=${enc(name)}&revision=${enc(revision)}", timeoutMs = 90000)
    }

    fun saveSearch(ctx: Context, body: JSONObject, searchId: Long? = null): JSONObject =
        if (searchId != null) request(ctx, "PUT", "/api/searches/$searchId", body)
        else request(ctx, "POST", "/api/searches", body)

    fun runSearch(ctx: Context, searchId: Long): JSONObject =
        request(ctx, "POST", "/api/searches/$searchId/run", JSONObject())

    fun cancelSearch(ctx: Context, searchId: Long): JSONObject =
        request(ctx, "POST", "/api/searches/$searchId/cancel", JSONObject())

    fun runAllSearches(ctx: Context): JSONObject =
        request(ctx, "POST", "/api/searches/run-all", JSONObject())

    fun deleteSearch(ctx: Context, searchId: Long): JSONObject =
        request(ctx, "DELETE", "/api/searches/$searchId")

    private val nf =NumberFormat.getIntegerInstance(Locale.ITALY)
    fun coins(v: Any?): String = when (v) {
        is Number -> nf.format(v.toLong())
        else -> "–"
    }

    /** Testo leggibile di una proposta. */
    fun describe(p: JSONObject): Pair<String, String> {
        val name = p.optString("name", "Giocatore ${p.optLong("player_id")}")
        val rating = if (p.isNull("rating")) "" else " ${p.optInt("rating")}"
        val profit = coins(p.opt("expected_profit"))
        return if (p.optString("kind") == "buy") {
            "🛒 Compra $name$rating a ${coins(p.opt("price"))}" to
                "Rivendita ${coins(p.opt("sell_price"))} · profitto ~$profit (tassa inclusa)"
        } else {
            "💰 Vendi $name$rating a ${coins(p.opt("sell_price"))}" to
                "Pagato ${coins(p.opt("price"))} · profitto ~$profit"
        }
    }
}
