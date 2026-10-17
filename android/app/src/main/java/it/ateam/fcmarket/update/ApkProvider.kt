package it.ateam.fcmarket.update

import android.content.ContentProvider
import android.content.ContentValues
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import java.io.File
import java.io.FileNotFoundException

/**
 * Espone all'installer di sistema solo l'APK di aggiornamento scaricato, in sola lettura
 * (come il FileProvider di Vespera Control, senza dipendere da androidx).
 * Non esportato: l'installer lo legge solo col permesso temporaneo dell'Intent.
 */
class ApkProvider : ContentProvider() {
    companion object {
        const val MIME = "application/vnd.android.package-archive"
        fun authority(pkg: String) = "$pkg.apkprovider"
        fun uri(pkg: String): Uri = Uri.parse("content://${authority(pkg)}/${AppUpdates.APK_NAME}")
        fun file(cacheDir: File) = File(cacheDir, "updates/${AppUpdates.APK_NAME}")
    }

    override fun onCreate() = true

    private fun apk(uri: Uri): File {
        val ctx = context ?: throw FileNotFoundException()
        if (uri.lastPathSegment != AppUpdates.APK_NAME) throw FileNotFoundException(uri.toString())
        return file(ctx.cacheDir).takeIf { it.isFile } ?: throw FileNotFoundException(uri.toString())
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        if (mode != "r") throw SecurityException("Solo lettura")
        return ParcelFileDescriptor.open(apk(uri), ParcelFileDescriptor.MODE_READ_ONLY)
    }

    override fun getType(uri: Uri) = MIME

    override fun query(uri: Uri, projection: Array<out String>?, selection: String?,
                       selectionArgs: Array<out String>?, sortOrder: String?): Cursor {
        val f = apk(uri)
        return MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)).apply {
            addRow(arrayOf<Any>(f.name, f.length()))
        }
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = null
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?) = 0
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?) = 0
}
