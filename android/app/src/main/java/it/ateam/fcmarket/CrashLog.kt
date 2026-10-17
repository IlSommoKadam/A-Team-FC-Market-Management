package it.ateam.fcmarket

import android.app.Activity
import android.app.AlertDialog
import android.app.Application
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.widget.Toast
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Avvio dell'app: registra il salvataggio degli errori fatali. */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        CrashLog.install(this)
    }
}

/**
 * Se l'app si chiude per un errore, salva il dettaglio in un file privato e lo mostra
 * alla riapertura, con un pulsante per copiarlo (da incollare a chi sviluppa).
 */
object CrashLog {
    private const val FILE = "last_crash.txt"

    fun install(app: Application) {
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, e ->
            try {
                val (ver, code) = versionOf(app)
                val text = buildString {
                    append(SimpleDateFormat("dd/MM/yyyy HH:mm:ss", Locale.ITALY).format(Date()))
                    append(" · app $ver (rev $code) · Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})")
                    append(" · ${Build.MANUFACTURER} ${Build.MODEL} · thread ${thread.name}\n\n")
                    append(e.stackTraceToString().take(12000))
                }
                File(app.filesDir, FILE).writeText(text)
            } catch (_: Throwable) {
            }
            previous?.uncaughtException(thread, e)
        }
    }

    fun showIfAny(activity: Activity) {
        val f = File(activity.filesDir, FILE)
        if (!f.exists()) return
        val text = try { f.readText() } catch (_: Exception) { "" }
        f.delete()
        if (text.isBlank() || activity.isFinishing || activity.isDestroyed) return
        try {
            AlertDialog.Builder(activity)
                .setTitle("L'app si era chiusa per un errore")
                .setMessage(text.take(1500))
                .setPositiveButton("Copia dettagli") { _, _ ->
                    activity.getSystemService(ClipboardManager::class.java)
                        ?.setPrimaryClip(ClipData.newPlainText("Errore A-Team FC Market", text))
                    Toast.makeText(activity, "Copiato: incollalo a chi sviluppa", Toast.LENGTH_SHORT).show()
                }
                .setNegativeButton("Chiudi", null)
                .show()
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun versionOf(ctx: Context): Pair<String, Long> = try {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        (info.versionName ?: "?") to (if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else info.versionCode.toLong())
    } catch (_: Exception) {
        "?" to 0L
    }
}
