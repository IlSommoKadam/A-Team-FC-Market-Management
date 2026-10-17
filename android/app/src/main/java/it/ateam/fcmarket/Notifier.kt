package it.ateam.fcmarket

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import org.json.JSONObject

/**
 * Notifiche di proposte e avvisi, condivise da app aperta, controllo periodico e servizio "tempo reale".
 * Gli id già notificati stanno nelle preferenze, così chi controlla per secondo non ripete la notifica.
 */
object Notifier {
    const val CH_STATUS = "status"
    const val CH_PROPOSALS = "proposals"
    const val CH_ALERTS = "alerts_popup"  // il vecchio canale "alerts" era senza popup
    private const val ALERT_BASE = 1_000_000

    fun channels(ctx: Context) {
        val nm = ctx.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CH_STATUS, "Connessione (tempo reale)", NotificationManager.IMPORTANCE_MIN))
        nm.createNotificationChannel(NotificationChannel(CH_PROPOSALS, "Proposte compra/vendi", NotificationManager.IMPORTANCE_HIGH).apply {
            enableVibration(true)
        })
        nm.deleteNotificationChannel("alerts")
        nm.createNotificationChannel(NotificationChannel(CH_ALERTS, "Avvisi", NotificationManager.IMPORTANCE_HIGH))
    }

    fun proposalNotificationId(id: Long) = id.toInt()

    /** Valore per il parametro alert_after del poll. */
    fun alertAfter(ctx: Context) = maxOf(prefs(ctx).getLong("alert_after", -1), 0)

    /** Notifica le proposte nuove, toglie quelle chiuse altrove, notifica gli avvisi nuovi. */
    @Synchronized
    fun handle(ctx: Context, r: JSONObject) {
        channels(ctx)
        val prefs = prefs(ctx)
        val nm = ctx.getSystemService(NotificationManager::class.java)
        val notified = prefs.getStringSet("notified", emptySet())!!.mapNotNull { it.toLongOrNull() }.toMutableSet()
        val pending = r.optJSONArray("pending")
        val pendingIds = HashSet<Long>()
        for (i in 0 until (pending?.length() ?: 0)) {
            val p = pending!!.getJSONObject(i)
            val id = p.getLong("id")
            pendingIds.add(id)
            // silent: stesso giocatore già notificato di recente dal server, la proposta resta solo nell'elenco
            if (notified.add(id) && p.optInt("silent") == 0) notifyProposal(ctx, p)
        }
        // proposte gestite altrove o scadute: togli la notifica
        for (id in notified.filter { it !in pendingIds }) {
            nm.cancel(proposalNotificationId(id))
            notified.remove(id)
        }
        var alertAfter = prefs.getLong("alert_after", -1)
        val alerts = r.optJSONArray("alerts")
        var maxId = alertAfter
        for (i in (alerts?.length() ?: 0) - 1 downTo 0) {
            val a = alerts!!.getJSONObject(i)
            val id = a.getLong("id")
            // al primo avvio non riproporre gli avvisi vecchi
            val msg = a.optString("msg")
            if (alertAfter >= 0 && id > alertAfter && !isUpdateNotice(msg)) notifyAlert(ctx, id, msg)
            if (id > maxId) maxId = id
        }
        alertAfter = maxOf(maxId, 0)
        prefs.edit()
            .putStringSet("notified", notified.map { it.toString() }.toSet())
            .putLong("alert_after", alertAfter)
            .apply()
    }

    /** Apre l'app sulla scheda indicata. */
    fun openApp(ctx: Context, tab: Int, req: Int = tab): PendingIntent = PendingIntent.getActivity(
        ctx, req, Intent(ctx, MainActivity::class.java)
            .putExtra(MainActivity.EXTRA_TAB, tab)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun action(ctx: Context, id: Long, act: String, label: String, req: Int, sellPrice: Int? = null): Notification.Action {
        val i = Intent(ctx, ActionReceiver::class.java)
            .putExtra("id", id).putExtra("action", act)
        if (sellPrice != null) i.putExtra("sell_price", sellPrice)
        val pi = PendingIntent.getBroadcast(ctx, req, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return Notification.Action.Builder(null, label, pi).build()
    }

    private fun notifyProposal(ctx: Context, p: JSONObject) {
        val id = p.getLong("id")
        val (title, text) = Api.describe(p)
        val ttlMs = ((p.optDouble("expires") - System.currentTimeMillis() / 1000.0) * 1000).toLong()
        if (ttlMs <= 0) return
        val isBuy = p.optString("kind") == "buy"
        val b = Notification.Builder(ctx, CH_PROPOSALS)
            .setSmallIcon(R.drawable.ic_notify)
            .setColor(ctx.getColor(R.color.accent))
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text +
                if (isBuy) "\nValida ${ttlMs / 1000}s" else "\nApri l'app per cambiare il prezzo"))
            .setCategory(Notification.CATEGORY_RECOMMENDATION)
            .setContentIntent(openApp(ctx, MainActivity.TAB_PROPOSALS))
            .setAutoCancel(true)
            .setTimeoutAfter(ttlMs)
            .addAction(action(ctx, id, "approve", if (isBuy) "Compra" else "Vendi", (id * 10 + 1).toInt(),
                if (isBuy) null else p.optInt("sell_price")))
            .addAction(action(ctx, id, "reject", "Ignora", (id * 10 + 2).toInt()))
        ctx.getSystemService(NotificationManager::class.java).notify(proposalNotificationId(id), b.build())
    }

    private fun notifyAlert(ctx: Context, id: Long, msg: String) {
        val n = Notification.Builder(ctx, CH_ALERTS)
            .setSmallIcon(R.drawable.ic_notify)
            .setColor(ctx.getColor(R.color.accent))
            .setContentTitle("A-Team FC Market")
            .setContentText(msg)
            .setStyle(Notification.BigTextStyle().bigText(msg))
            .setContentIntent(openApp(ctx, MainActivity.TAB_STATUS))
            .setAutoCancel(true)
            .build()
        ctx.getSystemService(NotificationManager::class.java).notify(ALERT_BASE + (id % 1000).toInt(), n)
    }

    /** Avvisi su aggiornamenti app/server: niente notifica (restano proposte e avvisi di mercato). */
    private fun isUpdateNotice(msg: String): Boolean {
        val m = msg.lowercase()
        if ("aggiornament" !in m) return false
        return listOf("server", "app", "installat", "disponibile", "non riuscit",
            "rimandat", "download", "rev ", "versione").any { it in m }
    }

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("fcmarket", 0)
}
