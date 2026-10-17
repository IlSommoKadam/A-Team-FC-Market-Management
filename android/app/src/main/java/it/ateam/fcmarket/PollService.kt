package it.ateam.fcmarket

import android.app.Notification
import android.app.NotificationManager
import android.app.Service
import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import org.json.JSONObject

/**
 * Lavoro in background, scelto in Impostazioni:
 * - normale (predefinito): nessun servizio fisso; [PollJob] controlla ogni ~15 minuti e notifica.
 *   Con l'app aperta il [Poller] tiene la connessione solo finché la schermata è visibile.
 * - tempo reale: [PollService] in primo piano tiene il long-poll sempre aperto (icona fissa, più batteria).
 */
object Background {
    private const val PREFS = "fcmarket"

    fun realtime(ctx: Context) = ctx.getSharedPreferences(PREFS, 0).getBoolean("realtime", false)

    fun setRealtime(ctx: Context, on: Boolean) {
        ctx.getSharedPreferences(PREFS, 0).edit().putBoolean("realtime", on).apply()
        apply(ctx)
    }

    /** Avvia o ferma servizio e controllo periodico secondo le impostazioni. */
    fun apply(ctx: Context) {
        if (Api.server(ctx).isEmpty()) {
            PollService.stop(ctx)
            PollJob.cancel(ctx)
        } else if (realtime(ctx)) {
            PollJob.cancel(ctx)
            PollService.start(ctx)
        } else {
            PollService.stop(ctx)
            PollJob.schedule(ctx)
        }
    }
}

/** Long-poll continuo verso il server: usato dall'app visibile e dal servizio tempo reale. */
class Poller(private val ctx: Context, private val onStatus: ((String) -> Unit)? = null) {

    companion object {
        @Volatile var last: JSONObject? = null
        @Volatile var lastError: String? = null
        /** Chiamato sul thread principale a ogni risposta (o errore). */
        var listener: (() -> Unit)? = null
        private val main = Handler(Looper.getMainLooper())

        fun publish(r: JSONObject?, err: String?) {
            if (r != null) last = r
            lastError = err
            main.post { listener?.invoke() }
        }
    }

    @Volatile private var running = false
    private var worker: Thread? = null

    fun start() {
        if (running) return
        running = true
        worker = Thread(::loop, "poll").also { it.start() }
    }

    fun stop() {
        running = false
        worker?.interrupt()
        worker = null
    }

    private fun loop() {
        var version = 0L
        while (running) {
            try {
                val r = Api.request(ctx, "GET",
                    "/api/mobile/poll?since=$version&wait=25&alert_after=${Notifier.alertAfter(ctx)}", timeoutMs = 40000)
                if (!running) break
                version = r.optLong("version")
                Notifier.handle(ctx, r)
                publish(r, null)
                onStatus?.invoke(statusLine(r))
            } catch (e: InterruptedException) {
                break
            } catch (e: Exception) {
                if (!running) break
                val err = e.message ?: e.javaClass.simpleName
                publish(null, err)
                onStatus?.invoke("Server non raggiungibile: $err")
                try { Thread.sleep(5000) } catch (ie: InterruptedException) { break }
            }
        }
    }

    private fun statusLine(r: JSONObject): String {
        val script = r.optJSONObject("script")
        val paused = script?.optString("paused_reason").orEmpty()
        return buildString {
            append(if (script?.optBoolean("online") == true) "Web App collegata" else "Web App non collegata")
            if (paused.isNotEmpty()) append(" · IN PAUSA: $paused")
            append(" · ${r.optJSONArray("pending")?.length() ?: 0} in attesa")
        }
    }
}

/** Controllo periodico (~15 min, solo con rete): una richiesta breve, poi il sistema lo rimette a dormire. */
class PollJob : JobService() {

    companion object {
        private const val JOB_ID = 27
        private const val PERIOD_MS = 15L * 60 * 1000

        fun schedule(ctx: Context) {
            val js = ctx.getSystemService(JobScheduler::class.java) ?: return
            if (js.getPendingJob(JOB_ID) != null) return
            try {
                js.schedule(JobInfo.Builder(JOB_ID, ComponentName(ctx, PollJob::class.java))
                    .setPeriodic(PERIOD_MS)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPersisted(true)
                    .build())
            } catch (e: Exception) {
                // alcuni produttori limitano i job: senza controllo periodico l'app funziona lo stesso
            }
        }

        fun cancel(ctx: Context) {
            ctx.getSystemService(JobScheduler::class.java)?.cancel(JOB_ID)
        }
    }

    override fun onStartJob(params: JobParameters): Boolean {
        if (Api.server(this).isEmpty()) return false
        Thread {
            try {
                val r = Api.request(this, "GET", "/api/mobile/poll?since=0&wait=0&alert_after=${Notifier.alertAfter(this)}")
                Notifier.handle(this, r)
                Poller.publish(r, null)
            } catch (_: Exception) {
                // server non raggiungibile: si riprova al prossimo giro
            }
            jobFinished(params, false)
        }.start()
        return true
    }

    override fun onStopJob(params: JobParameters) = false
}

/** Modalità tempo reale: servizio in primo piano con long-poll continuo. */
class PollService : Service() {

    companion object {
        const val STATUS_ID = 1
        private const val ACTION_RESTART = "restart"
        /** Vero da quando il servizio è in primo piano fino a onDestroy. */
        @Volatile private var running = false

        fun start(ctx: Context) = launch(ctx, null)

        /** Riapre la connessione (es. dopo aver cambiato indirizzo o token) senza fermare il servizio. */
        fun restart(ctx: Context) = launch(ctx, ACTION_RESTART)

        private fun launch(ctx: Context, action: String?) {
            if (Api.server(ctx).isEmpty()) return
            try {
                ctx.startForegroundService(Intent(ctx, PollService::class.java).setAction(action))
            } catch (e: Exception) {
                // Android 12+: avvio dal background non permesso; intanto resta il controllo periodico
                PollJob.schedule(ctx)
            }
        }

        /**
         * Ferma il servizio solo se è già in primo piano: fermarlo mentre l'avvio è ancora in coda
         * fa chiudere l'app ("startForegroundService() did not then call startForeground()").
         * Se l'avvio è in coda, onStartCommand vede l'impostazione spenta e si ferma da solo.
         */
        fun stop(ctx: Context) {
            if (running) ctx.stopService(Intent(ctx, PollService::class.java))
        }
    }

    private var poller: Poller? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        try {
            Notifier.channels(this)
            val n = statusNotification("Connessione in corso…")
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(STATUS_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
            } else {
                startForeground(STATUS_ID, n)
            }
        } catch (e: Exception) {
            // riavvio automatico dal background non permesso (Android 12+): niente crash, resta il controllo periodico
            PollJob.schedule(this)
            stopSelf()
            return START_NOT_STICKY
        }
        running = true
        if (!Background.realtime(this) || Api.server(this).isEmpty()) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_RESTART) {
            poller?.stop()
            poller = null
        }
        if (poller == null) poller = Poller(this) { updateStatus(it) }.also { it.start() }
        return START_STICKY
    }

    override fun onDestroy() {
        running = false
        poller?.stop()
        poller = null
        super.onDestroy()
    }

    private fun statusNotification(text: String): Notification =
        Notification.Builder(this, Notifier.CH_STATUS)
            .setSmallIcon(R.drawable.ic_notify)
            .setColor(getColor(R.color.accent))
            .setContentTitle("A-Team FC Market")
            .setContentText(text)
            .setOngoing(true)
            .setContentIntent(Notifier.openApp(this, MainActivity.TAB_STATUS))
            .build()

    private fun updateStatus(text: String) {
        if (running) getSystemService(NotificationManager::class.java).notify(STATUS_ID, statusNotification(text))
    }
}
