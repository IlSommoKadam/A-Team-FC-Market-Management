package it.ateam.fcmarket

import android.app.NotificationManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.widget.Toast

/** Pulsanti "Compra / Vendi / Ignora" delle notifiche. */
class ActionReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        val id = intent.getLongExtra("id", -1)
        val act = intent.getStringExtra("action") ?: return
        val sell = if (intent.hasExtra("sell_price")) intent.getIntExtra("sell_price", 0) else null
        val pending = goAsync()
        Thread {
            val msg = try {
                val r = if (act == "approve") Api.approve(ctx, id, sell) else Api.reject(ctx, id)
                if (r.optBoolean("ok")) (if (act == "approve") "Approvata: in esecuzione nella Web App" else "Ignorata")
                else r.optString("error", "Errore")
            } catch (e: Exception) {
                "Errore: ${e.message}"
            }
            ctx.getSystemService(NotificationManager::class.java).cancel(Notifier.proposalNotificationId(id))
            Handler(Looper.getMainLooper()).post { Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show() }
            pending.finish()
        }.start()
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        // il controllo periodico sopravvive al riavvio da solo; il servizio tempo reale va riavviato
        if (intent.action != Intent.ACTION_BOOT_COMPLETED) return
        try {
            Background.apply(ctx)
        } catch (e: Exception) {
            // al prossimo avvio dell'app si riprova
        }
    }
}
