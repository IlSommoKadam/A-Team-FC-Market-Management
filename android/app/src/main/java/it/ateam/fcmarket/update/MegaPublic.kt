package it.ateam.fcmarket.update

import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.crypto.Cipher
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

/** Scarica file da un link pubblico Mega (file o cartella con chiave), come Vespera Control. */
object MegaPublic {
    private val FILE_URL = Regex(
        "(?:https?://)?(?:www\\.)?mega(?:\\.co)?\\.nz/(?:file/|#!?)([A-Za-z0-9_-]+)(?:[!#]|%23)([A-Za-z0-9_-]+)",
        RegexOption.IGNORE_CASE)
    private val FOLDER_URL = Regex(
        "(?:https?://)?(?:www\\.)?mega(?:\\.co)?\\.nz/(?:folder/|#F!)([A-Za-z0-9_-]+)(?:[!#]|%23)([A-Za-z0-9_-]+)",
        RegexOption.IGNORE_CASE)

    fun isMegaFileUrl(url: String?) = url != null && FILE_URL.containsMatchIn(url.trim())
    fun isPublicFolderUrl(url: String?) = url != null && FOLDER_URL.containsMatchIn(url.trim())
    fun isPublicLink(url: String?) = isMegaFileUrl(url) || isPublicFolderUrl(url)

    fun downloadFolderFile(url: String, fileName: String): ByteArray {
        val match = FOLDER_URL.find(url.trim()) ?: throw IllegalArgumentException("Link degli aggiornamenti non valido")
        val folderId = match.groupValues[1]
        val shareKey = b64(match.groupValues[2])
        if (shareKey.size != 16) throw IllegalArgumentException("Chiave del link non valida")
        val wanted = fileName.trim()
        val nodes = apiFolder(folderId)
        for (i in 0 until nodes.length()) {
            val node = nodes.optJSONObject(i) ?: continue
            if (node.optInt("t") != 0) continue
            val k = fileNodeKey(node.optString("k"), node.optString("a"), shareKey, wanted) ?: continue
            val info = api(folderId, JSONObject().put("a", "g").put("g", 1).put("ssl", 2).put("n", node.optString("h")))
            return decryptDownload(info, aesKey(k), intArrayOf(k[4], k[5], 0, 0))
        }
        throw IllegalStateException("Nel link pubblico non c'è $wanted")
    }

    fun downloadBytes(url: String): ByteArray {
        if (isPublicFolderUrl(url)) throw IllegalArgumentException("Il link è di una cartella: serve il nome del file.")
        val match = FILE_URL.find(url.trim()) ?: throw IllegalArgumentException("Link del file non valido")
        val k = a32(b64(match.groupValues[2]))
        val (key, iv) = when (k.size) {
            8 -> aesKey(k) to intArrayOf(k[4], k[5], 0, 0)
            4 -> k to intArrayOf(0, 0, 0, 0)
            else -> throw IllegalArgumentException("Chiave del file non valida")
        }
        val info = api(null, JSONObject().put("a", "g").put("g", 1).put("ssl", 2).put("p", match.groupValues[1]))
        return decryptDownload(info, key, iv)
    }

    fun downloadJson(url: String): JSONObject =
        JSONObject(String(downloadBytes(url), Charsets.UTF_8).replace("﻿", "").trim())

    private fun decryptDownload(info: JSONObject, key: IntArray, iv: IntArray): ByteArray {
        val link = info.optString("g")
        if (link.isBlank()) throw IllegalStateException("Download non disponibile")
        val plain = cipher("AES/CTR/NoPadding", bytes(key), bytes(iv)).doFinal(httpBytes(link, 120_000))
        val size = info.optLong("s", plain.size.toLong()).coerceIn(0, plain.size.toLong()).toInt()
        return plain.copyOf(size)
    }

    private fun aesKey(k: IntArray) = intArrayOf(k[0] xor k[4], k[1] xor k[5], k[2] xor k[6], k[3] xor k[7])

    /** Una voce può avere più chiavi (`id:chiave/id:chiave`): vale quella che decifra il nome. */
    private fun fileNodeKey(nodeKey: String, attr: String, shareKey: ByteArray, wanted: String): IntArray? {
        for (part in nodeKey.split("/")) {
            val enc = part.substringAfter(':', "")
            if (enc.isBlank()) continue
            val k = try {
                a32(cipher("AES/ECB/NoPadding", shareKey, null).doFinal(b64(enc)))
            } catch (e: Exception) {
                continue
            }
            if (k.size < 8) continue
            if (fileNameOf(attr, bytes(aesKey(k))).equals(wanted, ignoreCase = true)) return k
        }
        return null
    }

    private fun fileNameOf(attr: String, key: ByteArray): String {
        if (attr.isBlank()) return ""
        return try {
            val plain = cipher("AES/CBC/NoPadding", key, ByteArray(16)).doFinal(b64(attr))
            val text = String(plain, Charsets.UTF_8).trimEnd('\u0000')
            if (!text.startsWith("MEGA")) "" else JSONObject(text.substring(4)).optString("n")
        } catch (e: Exception) {
            ""
        }
    }

    private fun apiFolder(folderId: String): JSONArray =
        api(folderId, JSONObject().put("a", "f").put("c", 1).put("r", 1)).optJSONArray("f") ?: JSONArray()

    private fun api(folderId: String?, command: JSONObject): JSONObject {
        val url = "https://g.api.mega.co.nz/cs" + (folderId?.let { "?n=$it" } ?: "")
        val c = URL(url).openConnection() as HttpURLConnection
        c.requestMethod = "POST"
        c.connectTimeout = 20_000
        c.readTimeout = 20_000
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/json")
        c.setRequestProperty("User-Agent", "ATeamFCMarket")
        c.outputStream.use { it.write(JSONArray().put(command).toString().toByteArray()) }
        val code = c.responseCode
        val text = String(read(if (code in 200..299) c.inputStream else c.errorStream), Charsets.UTF_8)
        if (code !in 200..299) throw IllegalStateException("Servizio aggiornamenti $code")
        val first = JSONArray(text).get(0)
        if (first is Number && first.toInt() < 0) throw IllegalStateException("Non disponibile (${first.toInt()})")
        return first as? JSONObject ?: throw IllegalStateException("Risposta non valida")
    }

    private fun httpBytes(url: String, readTimeoutMs: Int): ByteArray {
        if (!url.trim().startsWith("https://", ignoreCase = true)) throw IllegalStateException("Download non sicuro rifiutato")
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 30_000
        c.readTimeout = readTimeoutMs
        c.instanceFollowRedirects = true
        c.setRequestProperty("User-Agent", "ATeamFCMarket")
        val code = c.responseCode
        val data = read(if (code in 200..299) c.inputStream else c.errorStream)
        if (code !in 200..299) throw IllegalStateException("Download $code")
        return data
    }

    private fun read(stream: InputStream?): ByteArray = stream?.use { it.readBytes() } ?: ByteArray(0)

    private fun cipher(transform: String, key: ByteArray, iv: ByteArray?): Cipher =
        Cipher.getInstance(transform).apply {
            if (iv == null) init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"))
            else init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
        }

    private fun b64(value: String): ByteArray = Base64.decode(value, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP)

    private fun a32(raw: ByteArray): IntArray {
        val buf = ByteBuffer.wrap(raw.copyOf((raw.size + 3) / 4 * 4)).order(ByteOrder.BIG_ENDIAN)
        return IntArray(buf.capacity() / 4) { buf.int }
    }

    private fun bytes(words: IntArray): ByteArray {
        val buf = ByteBuffer.allocate(words.size * 4).order(ByteOrder.BIG_ENDIAN)
        words.forEach { buf.putInt(it) }
        return buf.array()
    }

    fun facing(message: String?): String {
        if (message.isNullOrBlank()) return "Controllo non riuscito"
        val cleaned = message.replace(Regex("(?i)\\bmega\\b"), "").replace(Regex("\\s{2,}"), " ").trim()
        return cleaned.ifEmpty { "Controllo non riuscito" }
    }
}
