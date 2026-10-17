package it.ateam.fcmarket.update

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.content.pm.Signature
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.widget.TextView
import android.widget.Toast
import it.ateam.fcmarket.R
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Controllo versione sul link pubblico Mega, all'avvio e dal pulsante "Aggiornamenti" (come Vespera Control).
 * Nella cartella cerca [VERSION_FILE] e l'APK indicato lì.
 * In modalità silent: nessun messaggio se non sa / già aggiornato; popup solo se c'è update.
 */
object AppUpdates {
    const val VERSION_FILE = "fc27market-version.json"  // nome storico: le versioni installate cercano questo
    const val APK_NAME = "ATeamFCMarket.apk"

    private const val PREFS = "fc27market_updates"
    private const val KEY_SKIP = "update_skip_version"
    private const val KEY_LAST = "update_last_check"
    private const val KEY_LAST_AT = "update_last_check_at"
    private const val VISIBLE_CHECK_INTERVAL_MS = 24L * 60 * 60 * 1000

    private val WORK = Executors.newSingleThreadExecutor()
    private val CHECKING = AtomicBoolean(false)
    @Volatile private var promptOpen = false
    /** APK scaricato in attesa che l'utente abiliti "Installa app sconosciute". */
    @Volatile private var pendingApk: File? = null

    class RemoteUpdate(val version: String, val versionCode: Int, apkName: String?, apkMegaUrl: String?) {
        val apkName: String = if (apkName.isNullOrBlank()) APK_NAME else apkName
        val apkMegaUrl: String = apkMegaUrl ?: ""
    }

    fun versionUrl(ctx: Context): String = ctx.getString(R.string.mega_version_url).trim()

    fun lastCheck(ctx: Context): String =
        prefs(ctx).getString(KEY_LAST, "").takeUnless { it.isNullOrBlank() } ?: "Nessun controllo ancora"

    fun localVersion(ctx: Context): Pair<String, Long> {
        val info = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
        @Suppress("DEPRECATION")
        val code = if (Build.VERSION.SDK_INT >= 28) info.longVersionCode else info.versionCode.toLong()
        return (info.versionName ?: "0") to code
    }

    /** Controllo silenzioso quando l'app torna in primo piano: al massimo una volta ogni 24 ore. */
    fun checkWhenVisible(activity: Activity) {
        val last = prefs(activity).getLong(KEY_LAST_AT, 0L)
        val now = System.currentTimeMillis()
        if (last > 0L && now >= last && now - last < VISIBLE_CHECK_INTERVAL_MS) return
        check(activity, true, null)
    }

    fun check(activity: Activity, silent: Boolean, note: TextView?) {
        if (activity.isFinishing) return
        if (!CHECKING.compareAndSet(false, true)) return
        val url = versionUrl(activity)
        WORK.execute {
            var found: RemoteUpdate? = null
            var error: Exception? = null
            try {
                if (!MegaPublic.isPublicLink(url)) throw IllegalStateException("Manca il link degli aggiornamenti.")
                found = fetch(url)
            } catch (e: Exception) {
                error = e
            }
            activity.runOnUiThread { deliver(activity, silent, note, found, error) }
        }
    }

    fun install(activity: Activity, remote: RemoteUpdate, note: TextView?) {
        toast(activity, "Download aggiornamento ${remote.version}…")
        WORK.execute {
            try {
                val target = ApkProvider.file(activity.cacheDir)
                target.parentFile?.mkdirs()
                if (target.exists() && !target.delete()) throw IllegalStateException("Impossibile sostituire il file scaricato")
                val data = downloadApk(activity, remote)
                if (data.size < 1024 || data[0] != 'P'.code.toByte() || data[1] != 'K'.code.toByte()) {
                    throw IllegalStateException("Il file scaricato non è un APK")
                }
                target.writeBytes(data)
                assertSameSigner(activity, target)
                activity.runOnUiThread {
                    try {
                        installApk(activity, target)
                        prefs(activity).edit().remove(KEY_SKIP).apply()
                        remember(activity, note, "Installazione ${remote.version}")
                    } catch (e: Exception) {
                        showInfo(activity, "Aggiornamento", MegaPublic.facing(e.message))
                    }
                }
            } catch (e: Exception) {
                activity.runOnUiThread { showInfo(activity, "Aggiornamento", MegaPublic.facing(e.message)) }
            }
        }
    }

    private fun deliver(activity: Activity, silent: Boolean, note: TextView?, found: RemoteUpdate?, error: Exception?) {
        CHECKING.set(false)
        if (activity.isFinishing || activity.isDestroyed) return
        if (error != null || found == null) {
            // Silent: se non sa, non scrivere niente (come Vespera Control).
            if (silent) return
            val message = MegaPublic.facing(error?.message)
            remember(activity, note, message)
            showInfo(activity, "Aggiornamenti", "Impossibile controllare gli aggiornamenti.\n\n$message")
            return
        }
        val (local, localCode) = localVersion(activity)
        if (!isNewer(found, local, localCode)) {
            remember(activity, note, "Sei aggiornato (${found.version} · rev ${found.versionCode})")
            if (silent) return
            showInfo(activity, "Aggiornamenti", "Nessun aggiornamento.\n\n" +
                "Disponibile: ${found.version} (rev ${found.versionCode})\n" +
                "Installata: $local (rev $localCode)")
            return
        }
        if (silent && found.version == prefs(activity).getString(KEY_SKIP, "")) {
            touchCheckedAt(activity)
            return
        }
        remember(activity, note, "Disponibile ${found.version}")
        ask(activity, found, note, local, localCode)
    }

    private fun ask(activity: Activity, remote: RemoteUpdate, note: TextView?, local: String, localCode: Long) {
        if (promptOpen || activity.isFinishing || activity.isDestroyed) return
        promptOpen = true
        try { AlertDialog.Builder(activity)
            .setTitle("Aggiornamento disponibile")
            .setMessage("È disponibile A-Team FC Market ${remote.version} (rev ${remote.versionCode}).\n" +
                "Ora hai $local (rev $localCode).\n\nVuoi aggiornare l'app?")
            .setPositiveButton("Aggiorna") { _, _ -> install(activity, remote, note) }
            .setNegativeButton("Dopo") { _, _ ->
                prefs(activity).edit().putString(KEY_SKIP, remote.version).apply()
                remember(activity, note, "Aggiornamento ${remote.version} rimandato")
            }
            .setCancelable(false)
            .create()
            .apply {
                setCanceledOnTouchOutside(false)
                setOnDismissListener { promptOpen = false }
                show()
            }
        } catch (e: Exception) {
            promptOpen = false
        }
    }

    private fun fetch(versionUrl: String): RemoteUpdate {
        val payload = if (MegaPublic.isPublicFolderUrl(versionUrl)) {
            val raw = MegaPublic.downloadFolderFile(versionUrl, VERSION_FILE)
            JSONObject(String(raw, Charsets.UTF_8).replace("﻿", "").trim())
        } else {
            MegaPublic.downloadJson(versionUrl)
        }
        val version = payload.optString("version").trim()
        if (version.isEmpty()) throw IllegalStateException("File versione non valido")
        val apk = payload.optString("apk", payload.optString("apkVersioned")).trim()
        val apkUrl = payload.optString("apkMegaUrl", payload.optString("apk_mega_url")).trim()
        return RemoteUpdate(version, payload.optInt("versionCode", 0), apk, apkUrl)
    }

    private fun downloadApk(ctx: Context, remote: RemoteUpdate): ByteArray {
        val folder = versionUrl(ctx)
        var last: Exception? = null
        if (MegaPublic.isPublicFolderUrl(folder)) {
            try {
                return MegaPublic.downloadFolderFile(folder, remote.apkName)
            } catch (e: Exception) {
                last = e
            }
        }
        if (MegaPublic.isMegaFileUrl(remote.apkMegaUrl)) return MegaPublic.downloadBytes(remote.apkMegaUrl)
        throw last ?: IllegalStateException("Manca il link pubblico dell'APK.")
    }

    private fun isNewer(remote: RemoteUpdate, local: String, localCode: Long): Boolean {
        val byName = compare(remote.version, local)
        if (byName != 0) return byName > 0
        return remote.versionCode > localCode
    }

    private fun compare(left: String, right: String): Int {
        val a = left.trim().split(".")
        val b = right.trim().split(".")
        for (i in 0 until maxOf(3, a.size, b.size)) {
            val av = a.getOrNull(i)?.toIntOrNull() ?: 0
            val bv = b.getOrNull(i)?.toIntOrNull() ?: 0
            if (av != bv) return av.compareTo(bv)
        }
        return 0
    }

    /**
     * Apre l'installer di Android sull'APK scaricato.
     * Se manca il permesso "Installa app sconosciute" porta l'utente alle impostazioni
     * e riprende l'installazione al ritorno (vedi [resumePendingInstall]).
     */
    private fun installApk(activity: Activity, apk: File) {
        if (!activity.packageManager.canRequestPackageInstalls()) {
            pendingApk = apk
            AlertDialog.Builder(activity)
                .setTitle("Permesso necessario")
                .setMessage("Per installare l'aggiornamento abilita \"Consenti da questa fonte\" " +
                    "per A-Team FC Market, poi torna nell'app.")
                .setPositiveButton("Apri impostazioni") { _, _ ->
                    try {
                        activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                            Uri.parse("package:${activity.packageName}")))
                    } catch (e: ActivityNotFoundException) {
                        pendingApk = null
                        showInfo(activity, "Aggiornamento", "Abilita l'installazione di app sconosciute per A-Team FC Market.")
                    }
                }
                .setNegativeButton("Annulla") { _, _ -> pendingApk = null }
                .show()
            return
        }
        launchInstaller(activity, apk)
    }

    /** Da chiamare in onResume: se l'utente ha appena dato il permesso, installa. */
    fun resumePendingInstall(activity: Activity) {
        val apk = pendingApk ?: return
        if (!activity.packageManager.canRequestPackageInstalls()) return
        pendingApk = null
        if (!apk.exists()) return
        try {
            launchInstaller(activity, apk)
        } catch (e: Exception) {
            showInfo(activity, "Aggiornamento", MegaPublic.facing(e.message))
        }
    }

    /**
     * Apre l'installer di sistema con l'intent standard (come Vespera Control): Android mostra
     * la sua schermata di conferma e decide l'utente. Niente sessioni PackageInstaller.
     */
    private fun launchInstaller(activity: Activity, apk: File) {
        if (apk != ApkProvider.file(activity.cacheDir)) throw IllegalStateException("APK in posizione inattesa")
        val intent = Intent(Intent.ACTION_VIEW)
            .setDataAndType(ApkProvider.uri(activity.packageName), ApkProvider.MIME)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        activity.startActivity(intent)
    }

    /** Blocca APK con firma o package diversi da quelli dell'app installata. */
    private fun assertSameSigner(ctx: Context, apk: File) {
        val pm = ctx.packageManager
        @Suppress("DEPRECATION")
        val flag = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES
        val self = pm.getPackageInfo(ctx.packageName, flag)
        val incoming = pm.getPackageArchiveInfo(apk.absolutePath, flag)
            ?: throw IllegalStateException("APK scaricato non leggibile")
        if (incoming.packageName != ctx.packageName) {
            throw IllegalStateException("APK con package diverso: ${incoming.packageName}")
        }
        val local = signerDigests(self)
        val remote = signerDigests(incoming)
        if (local.isEmpty() || remote.isEmpty() || local != remote) {
            throw IllegalStateException("Firma APK non valida: aggiornamento rifiutato per sicurezza")
        }
    }

    private fun signerDigests(info: PackageInfo): Set<String> {
        val md = MessageDigest.getInstance("SHA-256")
        return signaturesOf(info).map { sig -> md.digest(sig.toByteArray()).joinToString("") { "%02x".format(it) } }.toSet()
    }

    @Suppress("DEPRECATION")
    private fun signaturesOf(info: PackageInfo): Array<Signature> {
        if (Build.VERSION.SDK_INT >= 28) {
            info.signingInfo?.let { si ->
                si.apkContentsSigners?.takeIf { it.isNotEmpty() }?.let { return it }
                si.signingCertificateHistory?.takeIf { it.isNotEmpty() }?.let { return it }
            }
        }
        return info.signatures ?: emptyArray()
    }

    private fun showInfo(activity: Activity, title: String, message: String) {
        if (activity.isFinishing || activity.isDestroyed) return
        try {
            AlertDialog.Builder(activity).setTitle(title).setMessage(message).setPositiveButton("OK", null).show()
        } catch (e: Exception) {
            // schermata chiusa nel frattempo
        }
    }

    private fun toast(ctx: Context, msg: String) = Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show()

    private fun remember(ctx: Context, note: TextView?, text: String) {
        val line = SimpleDateFormat("dd/MM/yyyy HH:mm", Locale.ITALY).format(Date()) + " · " + text
        prefs(ctx).edit().putString(KEY_LAST, line).putLong(KEY_LAST_AT, System.currentTimeMillis()).apply()
        note?.text = line
    }

    /** Solo timestamp: nessun testo in UI quando il controllo silent non ha nulla da dire. */
    private fun touchCheckedAt(ctx: Context) {
        prefs(ctx).edit().putLong(KEY_LAST_AT, System.currentTimeMillis()).apply()
    }

    private fun prefs(ctx: Context): SharedPreferences =
        ctx.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
}
