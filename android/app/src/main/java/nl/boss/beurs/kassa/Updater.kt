package nl.boss.beurs.kassa

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.os.Build
import android.util.Log
import org.json.JSONArray
import java.net.HttpURLConnection
import java.net.URL

/**
 * Built-in updater: checks the latest GitHub release of this repository and installs its APK.
 * Android only accepts the update when it is signed with the same key as the installed app,
 * so a foreign APK can never replace the till.
 */
object Updater {
    data class Release(val versionCode: Int, val versionName: String, val apkUrl: String)

    private const val TAG = "KassaUpdater"

    /** Newest till-app release (tag kassa-v1.0.<versionCode>), or null when none / offline. Call off the UI thread. */
    fun latest(): Release? {
        val repo = BuildConfig.UPDATE_REPO
        if (repo.isBlank()) return null
        // the repo also has desktop releases, so look through the list instead of "latest"
        val c = URL("https://api.github.com/repos/$repo/releases?per_page=30").openConnection() as HttpURLConnection
        return try {
            c.connectTimeout = 10_000
            c.readTimeout = 15_000
            c.setRequestProperty("Accept", "application/vnd.github+json")
            if (c.responseCode != 200) return null
            val list = JSONArray(c.inputStream.bufferedReader().use { it.readText() })
            for (r in 0 until list.length()) {
                val j = list.getJSONObject(r)
                val tag = j.optString("tag_name")
                if (!tag.startsWith("kassa-v") || j.optBoolean("draft") || j.optBoolean("prerelease")) continue
                val code = tag.substringAfterLast('.').toIntOrNull() ?: continue
                val assets = j.optJSONArray("assets") ?: continue
                for (i in 0 until assets.length()) {
                    val a = assets.getJSONObject(i)
                    if (a.optString("name").endsWith(".apk")) {
                        return Release(code, tag.removePrefix("kassa-v"), a.getString("browser_download_url"))
                    }
                }
            }
            null
        } catch (e: Exception) {
            Log.w(TAG, "update check failed: $e")
            null
        } finally {
            c.disconnect()
        }
    }

    fun newer(r: Release?): Boolean = r != null && r.versionCode > BuildConfig.VERSION_CODE

    /** Downloads the APK and hands it to Android's package installer. Call off the UI thread. */
    fun install(ctx: Context, r: Release, progress: (Int) -> Unit = {}) {
        val url = URL(r.apkUrl)
        require(url.protocol == "https" && (url.host == "github.com" || url.host.endsWith(".github.com"))) { "unexpected download host" }
        val installer = ctx.packageManager.packageInstaller
        val params = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
        if (Build.VERSION.SDK_INT >= 31) {
            // no confirmation needed once this app installed itself before (Android 12+)
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED)
        }
        val sessionId = installer.createSession(params)
        installer.openSession(sessionId).use { session ->
            val c = url.openConnection() as HttpURLConnection     // follows the redirect to GitHub's download server
            c.connectTimeout = 15_000
            c.readTimeout = 60_000
            try {
                val total = c.contentLengthLong
                c.inputStream.use { input ->
                    session.openWrite("kassa.apk", 0, -1).use { out ->
                        val buf = ByteArray(64 * 1024)
                        var done = 0L
                        var last = -1
                        while (true) {
                            val n = input.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n)
                            done += n
                            val pct = if (total > 0) (done * 100 / total).toInt() else -1
                            if (pct != last) { last = pct; progress(pct) }
                        }
                        session.fsync(out)
                    }
                }
            } finally {
                c.disconnect()
            }
            val intent = Intent(ctx, UpdateReceiver::class.java)
            val flags = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
            val pending = PendingIntent.getBroadcast(ctx, sessionId, intent, flags)
            session.commit(pending.intentSender)
        }
    }
}

/** Result of an install: shows Android's confirmation screen when it asks for one. */
class UpdateReceiver : BroadcastReceiver() {
    override fun onReceive(ctx: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, -999)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                val confirm: Intent? = if (Build.VERSION.SDK_INT >= 33) {
                    intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent::class.java)
                } else {
                    @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_INTENT)
                }
                confirm?.let { it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK); ctx.startActivity(it) }
            }
            PackageInstaller.STATUS_SUCCESS -> Log.i("KassaUpdater", "updated")
            else -> Log.w("KassaUpdater", "update failed: " + intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE))
        }
    }
}
